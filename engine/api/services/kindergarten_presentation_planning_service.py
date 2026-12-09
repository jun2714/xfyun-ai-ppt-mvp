from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

from models.kindergarten_lesson_plan import (
    KindergartenLessonPlan,
    LessonAssetSpec,
)
from models.presentation_outline_model import PresentationOutlineModel
from services.kindergarten_lesson_planning_service import (
    generate_kindergarten_lesson_plan,
)
from services.kindergarten_plan_quality_service import (
    CLASSROOM_CONTENT_ERRORS,
    KindergartenPlanQualityReport,
    validate_kindergarten_lesson_plan,
)
from utils.llm_utils import DisconnectChecker, TextChunkCallback


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ValidatedKindergartenPlanningResult:
    plan: KindergartenLessonPlan
    outline: PresentationOutlineModel
    quality: KindergartenPlanQualityReport
    attempts: int
    # Exact bounded context sent to the planner, including uploaded documents.
    # Persist it with the plan so a later reviewer does not invent its sources.
    source_context: Optional[str] = None


class KindergartenPlanningQualityError(ValueError):
    """Raised when a lesson plan still violates hard teaching contracts."""

    def __init__(
        self,
        report: KindergartenPlanQualityReport,
        attempts: int,
        plan: Optional[KindergartenLessonPlan] = None,
    ):
        self.report = report
        self.attempts = attempts
        self.plan = plan
        self.source_context: Optional[str] = None
        codes = ", ".join(issue.code for issue in report.errors) or "unknown"
        super().__init__(
            f"幼教课堂规划质检失败（模型调用 {attempts} 次）：{codes}"
        )


def _safe_label(slide) -> str:
    title = (slide.screen_content.title or "").strip()
    goal = (slide.teaching_goal or "").strip()
    return (title or goal or "课堂核心对象")[:160]


def _repair_asset_semantics(slide):
    label = _safe_label(slide)
    repaired_assets = []
    for index, asset in enumerate(slide.assets):
        semantic = (asset.semantic_label or "").strip()
        if len(semantic) < 2 or semantic in {
            "图片",
            "插画",
            "相关图片",
            "教育图片",
            "可爱图片",
        }:
            semantic = label
        description = (asset.description or "").strip()
        if len(description) < 4:
            description = (
                f"清楚呈现{semantic}，主体完整、数量明确、特征可辨认，"
                "适合幼儿园课堂观察，不出现文字、Logo或水印。"
            )
        repaired_assets.append(
            asset.model_copy(
                update={
                    "slot": asset.slot or f"visual-{index + 1}",
                    "semantic_label": semantic[:160],
                    "description": description[:800],
                }
            )
        )
    return slide.model_copy(update={"assets": repaired_assets})


def _add_required_asset(slide):
    if any(asset.required for asset in slide.assets):
        return slide
    label = _safe_label(slide)
    asset = LessonAssetSpec(
        slot="main-image",
        semantic_label=label,
        description=(
            f"清楚呈现{label}，主体完整、数量明确、关键特征可辨认，"
            "适合幼儿园课堂观察，不出现文字、数字、Logo或水印。"
        ),
        expected_count=1,
        role="framed-image",
        qa_required=True,
    )
    return slide.model_copy(update={"assets": [*slide.assets, asset]})


def _question_for_activity(slides, activity_id: str | None):
    if not activity_id:
        return None
    for slide in slides:
        if slide.slide_type not in {"guess-partial", "guess-shadow", "memory-missing"}:
            continue
        if slide.game and slide.game.activity_id == activity_id:
            return slide
    return None


def _repair_reveal_answer(slides, index: int):
    slide = slides[index]
    if not slide.game:
        return slide
    question = _question_for_activity(slides, slide.game.activity_id)
    if not question or not question.game or not question.game.answer_key:
        return slide
    # Correct a stale hidden key only when visible copy already supports the
    # question's answer. Never turn contradictory teaching content into a pass.
    answer = question.game.options.get(question.game.answer_key, question.game.answer_key)
    visible = "\n".join([slide.screen_content.title, *slide.screen_content.points])
    if not answer or answer not in visible or slide.game.options != question.game.options:
        return slide
    return slide.model_copy(
        update={
            "game": slide.game.model_copy(
                update={"answer_key": question.game.answer_key}
            )
        }
    )


def _link_unambiguous_reveal_pages(slides):
    """Repair only a mismatched activity ID between existing answer-equivalent pages.

    Option IDs alone (such as A/B) are not evidence of an answer match. Require
    actual answer text and a unique match in both directions; otherwise keep the
    quality error for the teacher. This never inserts, rewrites or drops a page.
    """
    def answer_text(slide):
        game = slide.game
        if not game or not game.answer_key:
            return None
        answer = game.options.get(game.answer_key)
        if answer is None and game.answer_key in game.options.values():
            answer = game.answer_key
        return answer.strip() if isinstance(answer, str) and answer.strip() else None

    question_ids = {
        slide.game.activity_id for slide in slides
        if slide.slide_type in {"guess-partial", "guess-shadow"} and slide.game
    }
    reveal_ids = {
        slide.game.activity_id for slide in slides
        if slide.slide_type == "answer-reveal" and slide.game
    }
    questions = [
        (index, slide) for index, slide in enumerate(slides)
        if slide.slide_type in {"guess-partial", "guess-shadow"}
        and slide.game and slide.game.activity_id not in reveal_ids
    ]
    orphans = [
        (index, slide) for index, slide in enumerate(slides)
        if slide.slide_type == "answer-reveal"
        and slide.game and slide.game.activity_id not in question_ids
    ]
    matches = [
        (q_index, r_index) for q_index, question in questions for r_index, reveal in orphans
        if r_index > q_index and answer_text(question)
        and answer_text(question) == answer_text(reveal)
    ]
    linked = list(slides)
    for q_index, r_index in matches:
        if sum(q == q_index for q, _ in matches) != 1 or sum(r == r_index for _, r in matches) != 1:
            continue
        question, reveal = slides[q_index], slides[r_index]
        linked[r_index] = reveal.model_copy(update={
            "game": reveal.game.model_copy(update={
                "activity_id": question.game.activity_id,
                "answer_key": question.game.answer_key,
                "options": dict(question.game.options),
            }),
        })
    return linked


def _repair_classroom_activity_contracts(
    plan: KindergartenLessonPlan,
    *, max_slides: Optional[int] = None,
) -> KindergartenLessonPlan:
    """Complete deterministic choice/reveal contracts without changing the answer."""
    slides = list(plan.slides)
    slides = _link_unambiguous_reveal_pages(slides)
    reveal_activity_ids = {
        slide.game.activity_id
        for slide in slides
        if slide.slide_type == "answer-reveal" and slide.game
    }
    completed = []
    remaining_slots = None if max_slides is None else max(0, max_slides - len(slides))
    for slide in slides:
        completed.append(slide)
        if (
            slide.slide_type not in {"guess-partial", "guess-shadow"}
            or not slide.game
            or not slide.game.answer_key
            or (slide.game.options and slide.game.answer_key not in slide.game.options
                and slide.game.answer_key not in slide.game.options.values())
            or slide.game.activity_id in reveal_activity_ids
        ):
            continue
        if remaining_slots == 0:
            # Keep the missing-reveal quality error visible. Do not add a paid
            # page beyond the requested count or drop the teacher's closing page.
            continue
        answer = (slide.game.options or {}).get(
            slide.game.answer_key, slide.game.answer_key,
        )
        completed.append(
            slide.model_copy(
                update={
                    "slide_type": "answer-reveal",
                    "teaching_goal": f"揭晓并确认答案：{answer}"[:300],
                    "screen_content": slide.screen_content.model_copy(
                        update={
                            "title": "答案揭晓",
                            "points": [f"正确答案：{answer}"[:80]],
                            "instruction": None,
                        }
                    ),
                    "interaction": slide.interaction.model_copy(
                        update={
                            "type": "observe",
                            "instruction": "请幼儿观察完整画面并说出判断依据。",
                        }
                    ),
                    "teacher_note": (
                        f"揭晓正确答案“{answer}”，回扣上一页线索，"
                        "邀请幼儿说明自己判断时观察到了什么。"
                    ),
                    "assets": [
                        LessonAssetSpec(
                            slot="answer-image",
                            semantic_label=answer[:160],
                            description=(
                                f"完整、清晰展示正确答案“{answer}”，主体明确，"
                                "适合幼儿观察，不出现文字、字母、数字或水印。"
                            )[:800],
                            role="framed-image",
                        )
                    ],
                    "layout_capabilities": ["reveal", "single-focus", "scene"],
                }
            )
        )
        reveal_activity_ids.add(slide.game.activity_id)
        if remaining_slots is not None:
            remaining_slots -= 1

    renumbered = [
        slide.model_copy(update={"slide_no": index})
        for index, slide in enumerate(completed, start=1)
    ]
    return plan.model_copy(update={"slides": renumbered})


def _downgrade_contract_slide(slide):
    """Keep teacher-visible copy while removing an invalid machine-only contract.

    A malformed optional game/image contract should not throw away a complete paid
    outline. Downgrading the semantic type lets layout generation continue with the
    visible teaching content; the teacher can still edit that page before generation.
    """
    return slide.model_copy(
        update={
            "slide_type": "other",
            "game": None,
            "assets": [],
            "layout_capabilities": [
                capability
                for capability in slide.layout_capabilities
                if capability not in {
                    "question",
                    "reveal",
                    "matching",
                    "classification",
                    "sequence",
                }
            ],
        }
    )


_PROMPT_INSTRUCTION_RE = re.compile(
    r"(帮我|请帮我|麻烦).{0,12}(生成|做|制作)|"
    r"^(请)?(生成|做|制作)一[个份张]|"
    r"(生成|制作|做一).{0,24}(ppt|PPT|课件|演示文稿)",
    re.IGNORECASE,
)


def _looks_like_prompt_instruction(text: str) -> bool:
    value = (text or "").strip()
    return bool(value and _PROMPT_INSTRUCTION_RE.search(value))


def _visible_cover_title(
    plan: KindergartenLessonPlan,
    original_first,
    content_mode: str,
) -> str:
    """Classroom covers stay child-facing; training covers keep the exact topic."""
    topic_focus = plan.meta.topic.strip()
    generated = (original_first.screen_content.title or "").strip()
    if content_mode == "training":
        return topic_focus
    existing_cover = original_first.slide_type == "cover-scene"
    if existing_cover and generated and not _looks_like_prompt_instruction(generated):
        return generated
    if _looks_like_prompt_instruction(topic_focus):
        return generated if existing_cover and generated else "今天的探索开始啦"
    return topic_focus


def _teacher_note_with_projection_copy(note: str, copy, *, usage: str = "") -> str:
    """Keep exact source sentences, not a guessed summary or a second model call."""
    lines = list(dict.fromkeys(
        value.strip() for value in copy
        if isinstance(value, str) and value.strip() and value.strip() not in note
    ))
    details = ["给老师的口头引导：\n" + "\n".join(f"- {line}" for line in lines)] if lines else []
    if usage and usage not in note:
        details.append(usage)
    return "\n\n".join(part for part in [note.strip(), *details] if part)


def _prefer_child_visual_projection(plan: KindergartenLessonPlan) -> KindergartenLessonPlan:
    """Separate child projection and narration before the first draft is saved.

    Never rewrite answer labels or exact picture bindings, and never hide
    text when the visible word/number itself is the material being taught.
    """
    slides = []
    for slide in plan.slides:
        screen = slide.screen_content
        if (slide.slide_type == "cover-scene" or screen.text_is_material
                or not any(asset.required and asset.role != "background" for asset in slide.assets)):
            slides.append(slide)
            continue
        bindings = {asset.audience_text for asset in slide.assets if asset.audience_text}
        points = [
            point for point in screen.points
            if slide.game or point in bindings
            # Retain stand-alone math symbols even when a model forgot the flag.
            or re.fullmatch(r"[\d\s+＋−\-=＝×÷<>＜＞《》.．数，、〇○●①②③④⑤⑥⑦⑧⑨⑩]+", point)
        ]
        instruction = screen.instruction
        if instruction and len(instruction.strip()) > 10:
            instruction = None
        moved = [point for point in screen.points if point not in points]
        if instruction != screen.instruction:
            moved.append(screen.instruction)
        if not moved:
            slides.append(slide)
            continue
        note = _teacher_note_with_projection_copy(slide.teacher_note, moved)
        if len(note) > 12000:
            # Fail open on readability, never discard pedagogical text.
            slides.append(slide)
            continue
        slides.append(slide.model_copy(update={
            "screen_content": screen.model_copy(update={"points": points, "instruction": instruction}),
            "teacher_note": note,
        }))
    return plan.model_copy(update={"slides": slides})


def _ensure_cover_contract(
    plan: KindergartenLessonPlan,
    content_mode: str,
    *,
    target_count: Optional[int] = None,
) -> KindergartenLessonPlan:
    """Guarantee a real first-page cover without discarding opening content."""
    # The title is native text. Never crop it at punctuation or mid-sentence.
    original_first = plan.slides[0]
    cover_title = _visible_cover_title(plan, original_first, content_mode).strip()
    if len(cover_title) > 80:
        raise ValueError("封面主题超过 80 字，请缩短主题并将详细要求放入补充说明。")
    training = content_mode == "training"
    first_goal = next((goal.strip() for goal in plan.lesson_goals if goal.strip()), "")
    # A long goal belongs in the notes, not a cropped fragment on the cover.
    preview = first_goal if len(first_goal) <= 30 else ""
    cover_points = ["培训目的：" + (preview or "围绕主题开展研讨与实践"),
                    "幼儿园园本教研培训"] if training else []
    # A playful title may not name the subject. Carry grounded lesson goals and
    # body asset labels into the cover instead of inventing scenery from it.
    cover_description = (
        f"围绕{cover_title}的无字封面背景，主题对象完整位于左侧，右侧留白。"
        f"课程主题：{plan.meta.topic}。"
    )
    cover_context = [
        f"本课观察对象：{asset.semantic_label}"
        for slide in plan.slides if slide.slide_type != "cover-scene"
        for asset in slide.assets if asset.required
    ]
    if not training:
        # These are references to choose from, not a requirement to draw every
        # character, clue and game prop from the deck on the same cover.
        cover_context = list(dict.fromkeys(cover_context))[:3]
    cover_context.extend(f"本课目标：{goal}" for goal in plan.lesson_goals)
    for part in dict.fromkeys(cover_context):
        if len(cover_description) + len(part) + 1 <= 800:
            cover_description += "\n" + part
    note = original_first.teacher_note if original_first.slide_type == "cover-scene" else ""
    goals_note = "完整目标：\n" + "\n".join(f"- {goal}" for goal in plan.lesson_goals)
    if goals_note not in note:
        note = (note.rstrip() + "\n\n" + goals_note).strip()
    if not training:
        note = _teacher_note_with_projection_copy(
            note,
            [*original_first.screen_content.points, original_first.screen_content.instruction]
            if original_first.slide_type == "cover-scene" else [],
            usage="使用类型：幼儿园集体教学",
        )
    if len(note) > 12000:
        raise ValueError("封面目标和备注超过 12000 字，请将详细材料拆分到正文页。")
    cover = original_first.model_copy(
        update={
            "slide_no": 1,
            "slide_type": "cover-scene",
            "visual_representation": "illustration",
            "teaching_goal": (
                "说明培训主题、目的与使用类型"
                if content_mode == "training"
                else "用主题画面引出活动，完整目标留在教师讲稿"
            ),
            "screen_content": original_first.screen_content.model_copy(
                update={
                    "section": None,
                    "title": cover_title,
                    "points": cover_points,
                    "instruction": None,
                }
            ),
            "interaction": original_first.interaction.model_copy(
                update={"type": "none", "instruction": None}
            ),
            "teacher_note": note,
            "assets": [LessonAssetSpec(
                slot="cover-background", semantic_label=cover_title[:160],
                description=cover_description,
                role="background", required=True, expected_count=1, qa_required=True,
            )],
            "game": None,
            "layout_capabilities": ["cover", "single-focus"],
        }
    )

    if original_first.slide_type == "cover-scene":
        slides = [cover, *plan.slides[1:]]
    elif len(plan.slides) >= 40:
        raise ValueError(
            "大纲已达到 40 页上限且缺少封面，无法在不丢失正文的情况下补充标题页。"
        )
    else:
        slides = [cover, *plan.slides]
        if target_count is not None and target_count > 0 and len(slides) > target_count:
            raise ValueError(
                f"大纲缺少封面，补充后将超过约定的 {target_count} 页；"
                "请在大纲中预留封面页，不能自动删除末页正文。"
            )
    renumbered = [
        slide.model_copy(update={"slide_no": index})
        for index, slide in enumerate(slides, start=1)
    ]
    return plan.model_copy(update={"slides": renumbered})


def _normalize_training_contracts(
    plan: KindergartenLessonPlan,
) -> KindergartenLessonPlan:
    """Remove child-game metadata and keep projected training copy layout-safe."""
    child_game_types = {
        "guess-partial",
        "guess-shadow",
        "memory-show",
        "memory-missing",
        "matching",
        "classification",
        "sequence",
        "answer-reveal",
    }
    slides = []
    for index, slide in enumerate(plan.slides):
        if index == 0:
            # Reuse the same cover contract so normalization cannot crop it again.
            cover_plan = plan.model_copy(update={"slides": [slide.model_copy(
                update={"slide_type": "cover-scene"}), *plan.slides[1:]]})
            slides.append(_ensure_cover_contract(cover_plan, "training").slides[0])
            continue
        # Preserve sentences in full; capacity routing can select a roomier
        # layout or ask for a reviewed split, never silently crop copy.
        updates = {}
        is_plain_training_sequence = (
            slide.slide_type == "sequence" and slide.game is None
        )
        if is_plain_training_sequence or (
            slide.slide_type not in child_game_types and slide.game is None
        ):
            slides.append(slide.model_copy(update=updates))
            continue
        slides.append(
            slide.model_copy(
                update={
                    **updates,
                    "slide_type": "other",
                    "game": None,
                    "layout_capabilities": [
                        capability
                        for capability in slide.layout_capabilities
                        if capability
                        not in {
                            "question",
                            "reveal",
                            "matching",
                            "classification",
                            "sequence",
                        }
                    ],
                }
            )
        )
    # Turn an evidence page into an explicit two-column subjective/objective
    # comparison even when the model returns an extra explanatory bullet.
    for index, slide in enumerate(slides[1:], start=1):
        subjective = next(
            (
                point
                for point in slide.screen_content.points
                if point.startswith("主观判断：")
            ),
            None,
        )
        objective = next(
            (
                point
                for point in slide.screen_content.points
                if point.startswith("客观证据：")
            ),
            None,
        )
        if not subjective or not objective:
            continue
        omitted = [
            point
            for point in slide.screen_content.points
            if point not in {subjective, objective}
        ]
        note = slide.teacher_note
        if omitted:
            note = (
                f"{note.rstrip()}\n\n补充说明："
                + "；".join(omitted)
            )
        slides[index] = slide.model_copy(
            update={
                "slide_type": "compare",
                "screen_content": slide.screen_content.model_copy(
                    update={"points": [subjective, objective]}
                ),
                "teacher_note": note,
                "layout_capabilities": ["scene", "compare", "observation"],
            }
        )
        break

    # Synthesize one explicit answer page from the generated problem, action and
    # evaluation pages. This makes the deck directly answer "遇到后怎么解决".
    problem = next(
        (
            slide
            for slide in slides[1:]
            if any(term in slide.screen_content.title for term in ("为何", "为什么", "问题"))
        ),
        None,
    )
    action = next(
        (
            slide
            for slide in slides[1:]
            if any(
                term in slide.screen_content.title
                for term in ("调整", "策略", "阶段", "循环", "行动")
            )
        ),
        None,
    )
    metric_index = next(
        (
            index
            for index, slide in enumerate(slides[1:-1], start=1)
            if any(term in slide.screen_content.title for term in ("验证", "指标", "检验"))
        ),
        None,
    )
    if problem is not None and action is not None and metric_index is not None:
        target = slides[metric_index]
        original_copy = "\n".join(target.screen_content.points)
        metric = (
            target.screen_content.points[0]
            if target.screen_content.points
            else target.screen_content.title
        )
        slides[metric_index] = target.model_copy(
            update={
                "slide_type": "other",
                "screen_content": target.screen_content.model_copy(
                    update={
                        "title": "问题如何解决并验证",
                        "points": [
                            f"问题表现：{problem.screen_content.title}",
                            f"解决动作：{action.screen_content.title}",
                            f"验证指标：{metric}",
                        ],
                    }
                ),
                "teacher_note": (
                    f"{target.teacher_note.rstrip()}\n\n原验证要点：{original_copy}"
                ),
                "layout_capabilities": ["scene", "problem-solution", "sequence"],
            }
        )

    if any(len(slide.teacher_note) > 12000 for slide in slides):
        raise ValueError("教研备注超过 12000 字，请拆分材料，不能自动截断原文。")
    return plan.model_copy(update={"slides": slides})


def _repair_machine_contracts(
    plan: KindergartenLessonPlan,
    report: KindergartenPlanQualityReport,
    *, max_slides: Optional[int] = None,
    content_mode: str = "classroom",
) -> KindergartenLessonPlan:
    """Repair recoverable hidden contracts without a second paid model call."""
    repaired = _repair_classroom_activity_contracts(plan, max_slides=max_slides)
    report = validate_kindergarten_lesson_plan(repaired, content_mode=content_mode)
    if report.passed:
        return repaired
    if any(issue.code in CLASSROOM_CONTENT_ERRORS for issue in report.errors):
        # Never hide a pedagogical failure by removing its semantic contract.
        return repaired
    slides = list(repaired.slides)

    # First preserve useful semantics where a deterministic correction is obvious.
    for issue in report.errors:
        if issue.slide_no is None or not (1 <= issue.slide_no <= len(slides)):
            continue
        index = issue.slide_no - 1
        if issue.code == "reveal-answer-mismatch":
            slides[index] = _repair_reveal_answer(slides, index)
        elif issue.code == "required-asset-missing":
            slides[index] = _add_required_asset(slides[index])
        elif issue.code == "asset-semantic-too-vague":
            slides[index] = _repair_asset_semantics(slides[index])
        elif issue.code == "asset-caption-mismatch":
            # A provider may supply a paraphrase/title instead of an exact point.
            # Keep the lesson and visual subject, but remove that unproven pairing.
            # Classroom routing then uses a whole scene, never an arbitrary card.
            slide = slides[index]
            slides[index] = slide.model_copy(update={"assets": [
                asset.model_copy(update={"audience_text": None})
                if asset.audience_text not in slide.screen_content.points else asset
                for asset in slide.assets
            ]})

    repaired = repaired.model_copy(update={"slides": slides})

    # Revalidate. Any remaining hard error is a machine-contract problem that
    # cannot be repaired safely from deterministic data alone. Preserve the
    # visible page text and remove only the invalid optional interaction metadata.
    # Two bounded passes handle pair dependencies such as reveal-before-question
    # becoming reveal-slide-missing on the corresponding question page.
    for _ in range(2):
        remaining = validate_kindergarten_lesson_plan(repaired, content_mode=content_mode)
        if remaining.passed:
            return repaired
        if any(issue.code in CLASSROOM_CONTENT_ERRORS or issue.code == "reveal-answer-mismatch"
               for issue in remaining.errors):
            return repaired
        bad_slide_numbers = {
            issue.slide_no
            for issue in remaining.errors
            if issue.slide_no is not None
        }
        if not bad_slide_numbers:
            return repaired
        slides = [
            _downgrade_contract_slide(slide)
            if slide.slide_no in bad_slide_numbers
            else slide
            for slide in repaired.slides
        ]
        repaired = repaired.model_copy(update={"slides": slides})

    return repaired


def _outline_for_audience(plan: KindergartenLessonPlan, content_mode: str):
    outline = plan.to_presentation_outline()
    for slide in outline.slides:
        if slide.content_contract is not None:
            slide.content_contract.visual_audience = "teacher" if content_mode == "training" else "child"
    return outline


async def generate_validated_kindergarten_presentation_outline(
    *,
    topic: str,
    age_group: str,
    domain: str,
    duration_minutes: int,
    n_slides: Optional[int],
    instructions: Optional[str],
    source_context: Optional[str],
    content_mode: str = "classroom",
    disconnect_checker: Optional[DisconnectChecker] = None,
    text_chunk_callback: Optional[TextChunkCallback] = None,
    max_attempts: int = 1,
) -> ValidatedKindergartenPlanningResult:
    """Generate once, then repair recoverable quality-gate metadata locally.

    Previously a first draft could stream all pages to the browser, fail a hidden
    game/image contract, and silently trigger a second full LLM generation with no
    streaming callback. That made the UI appear frozen on the final page for several
    more minutes and could still end by discarding the whole outline. The visible
    classroom plan is now generated only once; recoverable machine contracts are
    repaired deterministically and revalidated before downstream slide generation.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    plan = await generate_kindergarten_lesson_plan(
        topic=topic,
        age_group=age_group,
        domain=domain,
        duration_minutes=duration_minutes,
        n_slides=n_slides,
        instructions=instructions,
        source_context=source_context,
        content_mode=content_mode,
        disconnect_checker=disconnect_checker,
        text_chunk_callback=text_chunk_callback,
    )
    # The user-provided topic is authoritative, not the model's paraphrase.
    plan = plan.model_copy(update={"meta": plan.meta.model_copy(update={"topic": topic.strip()})})
    plan = _ensure_cover_contract(
        plan,
        content_mode,
        target_count=n_slides if n_slides is not None else len(plan.slides),
    )
    if content_mode == "training":
        plan = _normalize_training_contracts(plan)
    else:
        plan = _prefer_child_visual_projection(plan)
    report = validate_kindergarten_lesson_plan(plan, content_mode=content_mode)
    if report.passed:
        return ValidatedKindergartenPlanningResult(
            plan=plan,
            outline=_outline_for_audience(plan, content_mode),
            quality=report,
            attempts=1,
        )

    LOGGER.warning(
        "Kindergarten outline needs deterministic contract repair: %s",
        ", ".join(issue.code for issue in report.errors),
    )
    repaired_plan = _repair_machine_contracts(
        plan, report, max_slides=n_slides or len(plan.slides), content_mode=content_mode,
    )
    repaired_report = validate_kindergarten_lesson_plan(repaired_plan, content_mode=content_mode)
    if repaired_report.passed:
        return ValidatedKindergartenPlanningResult(
            plan=repaired_plan,
            outline=_outline_for_audience(repaired_plan, content_mode),
            quality=repaired_report,
            attempts=1,
        )

    LOGGER.warning(
        "Kindergarten outline rejected after local repair: %s",
        ", ".join(issue.code for issue in repaired_report.errors),
    )
    raise KindergartenPlanningQualityError(repaired_report, 1, repaired_plan)
