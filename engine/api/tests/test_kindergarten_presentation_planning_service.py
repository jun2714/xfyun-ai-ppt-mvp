import asyncio
import pytest
from types import SimpleNamespace
import uuid

from models.kindergarten_lesson_plan import KindergartenLessonPlan
from services import kindergarten_presentation_planning_service as planning_service
from services.kindergarten_lesson_planning_service import (
    build_kindergarten_lesson_messages,
    resolve_kindergarten_slide_count,
)
from api.v1.ppt.endpoints import kindergarten as kindergarten_endpoint


def test_planner_captures_exact_document_context_once_for_later_review(monkeypatch):
    plan = _plan()
    original = planning_service.ValidatedKindergartenPlanningResult(
        plan=plan, outline=plan.to_presentation_outline(),
        quality=planning_service.validate_kindergarten_lesson_plan(plan), attempts=1,
    )
    reads, calls = [], []

    async def source(payload):
        reads.append(payload)
        return "上传资料的实际正文：围绕两种动物的可见外形开展比较。"

    async def generate(**kwargs):
        calls.append(kwargs)
        return original

    async def connected():
        return False

    monkeypatch.setattr(kindergarten_endpoint, "_planning_source_context", source)
    monkeypatch.setattr(kindergarten_endpoint, "generate_validated_kindergarten_presentation_outline", generate)
    monkeypatch.setattr(kindergarten_endpoint, "get_kindergarten_planner_runtime",
                        lambda: SimpleNamespace(total_timeout_seconds=30, model="fixture"))
    payload = kindergarten_endpoint.KindergartenLessonPlanRequest(topic="认识森林动物")
    result = asyncio.run(kindergarten_endpoint._generate_validated_plan(
        payload, SimpleNamespace(is_disconnected=connected),
    ))
    assert len(reads) == len(calls) == 1
    assert result.source_context == calls[0]["source_context"]
    assert result.source_context.startswith("上传资料的实际正文")
    assert original.source_context is None
    assert result.plan == original.plan


def test_reviewable_quality_failure_keeps_the_same_planning_sources(monkeypatch):
    plan = _plan(reveal_answer="A")
    report = planning_service.validate_kindergarten_lesson_plan(plan)

    async def source(payload):
        return "只用本次上传的原始观察记录。"

    async def generate(**kwargs):
        raise planning_service.KindergartenPlanningQualityError(report, 1, plan)

    async def connected():
        return False

    monkeypatch.setattr(kindergarten_endpoint, "_planning_source_context", source)
    monkeypatch.setattr(kindergarten_endpoint, "generate_validated_kindergarten_presentation_outline", generate)
    monkeypatch.setattr(kindergarten_endpoint, "get_kindergarten_planner_runtime",
                        lambda: SimpleNamespace(total_timeout_seconds=30, model="fixture"))
    result = asyncio.run(kindergarten_endpoint._generate_reviewable_plan(
        kindergarten_endpoint.KindergartenLessonPlanRequest(topic="认识森林动物"),
        SimpleNamespace(is_disconnected=connected),
    ))
    assert result.source_context == "只用本次上传的原始观察记录。"
    assert result.attempts == 1
    assert result.plan == plan


def test_ai_background_routing_keeps_review_source_context():
    plan = _plan()
    result = planning_service.ValidatedKindergartenPlanningResult(
        plan=plan, outline=plan.to_presentation_outline(),
        quality=planning_service.validate_kindergarten_lesson_plan(plan), attempts=1,
        source_context="本次教师提供的观察材料。",
    )
    payload = kindergarten_endpoint.KindergartenPresentationCreateRequest(
        topic=plan.meta.topic, visual_mode="ai-background",
    )
    visual, _, _ = kindergarten_endpoint._apply_visual_mode(payload, result)
    assert visual.source_context == result.source_context
    assert visual.plan == result.plan


@pytest.mark.parametrize("visible_wrong", [True, False])
def test_conflicting_answers_stop_real_planning_pipeline_without_paid_retry(monkeypatch, visible_wrong):
    plan = _plan(reveal_answer="A")
    if visible_wrong:
        plan.slides[2].screen_content.title = "原来是小猫！"
    else:
        plan.slides[2].screen_content.title = "一起看看答案"
    original_question = plan.slides[1].model_dump()
    original_reveal = plan.slides[2].model_dump()
    calls = []

    async def provider(**kwargs):
        calls.append(kwargs)
        return plan

    monkeypatch.setattr(planning_service, "generate_kindergarten_lesson_plan", provider)
    with pytest.raises(planning_service.KindergartenPlanningQualityError) as caught:
        asyncio.run(planning_service.generate_validated_kindergarten_presentation_outline(
            topic="认识森林动物", age_group="4-5岁", domain="science",
            duration_minutes=20, n_slides=3, instructions=None, source_context=None))
    assert len(calls) == 1
    assert caught.value.plan.slides[1].model_dump() == original_question
    assert caught.value.plan.slides[2].model_dump() == original_reveal
    assert caught.value.plan.slides[1].game is not None


def test_automatic_prepare_rejects_review_only_result_with_saved_outline_link():
    from fastapi import HTTPException
    plan = _plan(reveal_answer="A")
    report = planning_service.validate_kindergarten_lesson_plan(plan)
    result = planning_service.ValidatedKindergartenPlanningResult(
        plan=plan, outline=plan.to_presentation_outline(), quality=report, attempts=1)
    deck_id = uuid.uuid4()
    with pytest.raises(HTTPException) as caught:
        kindergarten_endpoint._require_automatic_quality(result, deck_id)
    assert caught.value.status_code == 422
    assert caught.value.detail['presentation_id'] == str(deck_id)
    assert caught.value.detail['outline_path'].endswith('/outline')
    assert '第 3 页' in caught.value.detail['message']


def test_auto_slide_count_is_classroom_sized_and_explicit_choice_wins():
    assert resolve_kindergarten_slide_count(None, 15) == 8
    assert resolve_kindergarten_slide_count(None, 20) == 10
    assert resolve_kindergarten_slide_count(None, 35) == 12
    assert resolve_kindergarten_slide_count(None, 50) == 15
    assert resolve_kindergarten_slide_count(7, 20) == 7


def test_lesson_prompt_requires_cross_slide_coherence():
    messages = build_kindergarten_lesson_messages(
        topic="认识春天的小动物",
        age_group="4-5岁",
        domain="science",
        duration_minutes=20,
        n_slides=10,
        instructions=None,
        source_context=None,
    )

    system_prompt = messages[0].content
    user_prompt = messages[1].content
    assert isinstance(system_prompt, str)
    assert isinstance(user_prompt, str)
    assert "全局连贯性硬约束" in system_prompt
    assert "先教后练" in system_prompt
    assert "前面提出的问题必须在后面得到明确回应" in system_prompt
    assert "结尾回顾必须回扣 lesson_goals" in system_prompt
    assert "开场与幼儿参与" in system_prompt
    assert "忠于这些锚点、孩子愿意参与" in user_prompt
    assert "不套固定来信" in user_prompt


def test_classroom_prompt_uses_generic_topic_semantic_anchors():
    messages = build_kindergarten_lesson_messages(
        topic="我长大了",
        age_group="4-5岁",
        domain="comprehensive",
        duration_minutes=20,
        n_slides=6,
        instructions=None,
        source_context=None,
    )

    system_prompt = messages[0].content
    user_prompt = messages[1].content
    assert "用户原始主题是不可替换的语义锚点" in system_prompt
    assert "真实主角/对象、核心变化或认知任务、最终教学目标" in user_prompt
    assert "用户未提出的新角色不得进入 lesson_arc" in user_prompt
    assert "过去的我—看得见的变化" not in user_prompt


def test_training_prompt_stays_teacher_facing_and_problem_driven():
    messages = build_kindergarten_lesson_messages(
        topic="主题环境创设追随班本课程推进",
        age_group="教师教研",
        domain="comprehensive",
        duration_minutes=40,
        n_slides=10,
        instructions="分析环境一学期不变、区域创设指导性过强的问题",
        source_context=None,
        content_mode="training",
    )

    system_prompt = messages[0].content
    user_prompt = messages[1].content
    assert "园本教研" in system_prompt
    assert "不得擅自换成儿童知识主题" in system_prompt
    assert "问题呈现—原因分析" in system_prompt
    assert "不得写成幼儿课堂" in user_prompt
    assert "不得出现儿童口吻" in user_prompt
    assert "主观判断：" in system_prompt
    assert "客观证据：" in system_prompt
    assert "问题表现：" in system_prompt
    assert "解决动作：" in system_prompt


def test_training_normalization_forces_real_cover_slide():
    source = _plan().model_copy(
        update={
            "meta": _plan().meta.model_copy(
                update={"topic": "主题环境创设追随班本课程推进，解决环境长期不变"}
            )
        }
    )

    normalized = planning_service._normalize_training_contracts(source)
    first = normalized.slides[0]
    outline = normalized.to_presentation_outline()

    assert first.slide_type == "cover-scene"
    assert first.screen_content.title == source.meta.topic
    assert first.screen_content.points[0].startswith("培训目的：")
    assert first.screen_content.points[1] == "幼儿园园本教研培训"
    assert first.screen_content.instruction is None
    assert first.interaction.type == "none"
    assert first.layout_capabilities == ["cover", "single-focus"]
    assert outline.slides[0].content_contract.relationship == "single"


def test_training_normalization_structures_evidence_and_problem_solution():
    def slide(no, title, points):
        return {
            "slide_no": no,
            "slide_type": "other",
            "teaching_goal": title,
            "screen_content": {"title": title, "points": points},
            "teacher_note": f"讲解{title}",
            "assets": [],
        }

    source = KindergartenLessonPlan.model_validate(
        {
            "meta": {
                "topic": "主题环境创设追随班本课程推进",
                "age_group": "教师教研",
                "domain": "comprehensive",
                "duration_minutes": 40,
            },
            "lesson_goals": ["形成环境调整方案"],
            "lesson_arc": ["问题", "证据", "行动", "验证"],
            "slides": [
                slide(1, "直接进入内容", ["培训说明"]),
                slide(
                    2,
                    "先看事实",
                    [
                        "客观证据：主题墙连续八周没有变化",
                        "主观判断：教师认为环境已经够丰富",
                        "补充解释",
                    ],
                ),
                slide(3, "环境为什么一学期不变", ["缺少调整触发机制"]),
                slide(4, "三阶段调整环境", ["识别事件", "小步调整", "记录反馈"]),
                slide(5, "用什么指标验证", ["每周记录一次环境变化"]),
                slide(6, "带回班级", ["确定下周行动"]),
            ],
        }
    )

    normalized = planning_service._normalize_training_contracts(source)
    evidence = normalized.slides[1]
    solution = normalized.slides[4]

    assert evidence.slide_type == "compare"
    assert evidence.screen_content.points[0].startswith("主观判断：")
    assert evidence.screen_content.points[1].startswith("客观证据：")
    assert solution.screen_content.title == "问题如何解决并验证"
    assert [point.split("：", 1)[0] for point in solution.screen_content.points] == [
        "问题表现",
        "解决动作",
        "验证指标",
    ]
    assert "problem-solution" in solution.layout_capabilities


def test_training_normalization_never_crops_confirmed_body_copy():
    long_title = "观察记录中的关键问题与教师回应需要保持完整表达"
    long_point = (
        "客观证据：幼儿连续三周在区域活动中主动发起合作，并用完整句描述自己的计划；"
        "教师逐次记录了原话、动作、同伴回应与材料变化。"
    )
    long_note = "这是教师已经确认的观察原文，需要逐字保留。" * 80
    source = KindergartenLessonPlan.model_validate(
        {
            "meta": {
                "topic": "观察记录支持园本教研",
                "age_group": "教师教研",
                "domain": "comprehensive",
                "duration_minutes": 40,
            },
            "lesson_goals": ["用完整观察证据支持教研判断"],
            "lesson_arc": ["封面", "证据", "行动"],
            "slides": [
                {
                    "slide_no": 1,
                    "slide_type": "cover-scene",
                    "teaching_goal": "说明主题",
                    "screen_content": {"title": "观察记录支持园本教研"},
                    "teacher_note": "开场说明",
                    "assets": [],
                },
                {
                    "slide_no": 2,
                    "slide_type": "other",
                    "teaching_goal": "分析证据",
                    "screen_content": {
                        "title": long_title,
                        "points": [long_point],
                    },
                    "teacher_note": long_note,
                    "assets": [],
                },
                {
                    "slide_no": 3,
                    "slide_type": "other",
                    "teaching_goal": "形成行动",
                    "screen_content": {
                        "title": "形成下一步观察行动",
                        "points": ["保留原始记录并持续追踪"],
                    },
                    "teacher_note": "行动说明",
                    "assets": [],
                },
            ],
        }
    )

    normalized = planning_service._normalize_training_contracts(source)

    assert normalized.slides[1].screen_content.title == long_title
    assert normalized.slides[1].screen_content.points == [long_point]
    assert normalized.slides[1].teacher_note == long_note


def test_start_endpoint_persists_project_before_planning(monkeypatch):
    presentation = SimpleNamespace(
        id=uuid.uuid4(),
        title=None,
        theme=None,
    )
    create_calls = []

    async def fake_create_presentation(**kwargs):
        create_calls.append(kwargs)
        return presentation

    class FakeSession:
        def add(self, _value):
            return None

        async def commit(self):
            return None

    monkeypatch.setattr(
        kindergarten_endpoint,
        "create_presentation",
        fake_create_presentation,
    )
    payload = kindergarten_endpoint.KindergartenPresentationCreateRequest(
        topic="小种子长大了",
        duration_minutes=20,
        n_slides=None,
    )

    response = asyncio.run(
        kindergarten_endpoint.start_kindergarten_presentation(
            payload,
            sql_session=FakeSession(),
        )
    )

    assert response.presentation_id == presentation.id
    assert response.n_slides == 10
    assert create_calls[0]["n_slides"] == 10
    assert presentation.theme["kindergarten_generation"]["outline_status"] == "pending"
    assert presentation.theme["kindergarten_generation"]["request"]["n_slides"] == 10


def test_failed_outline_is_marked_for_dashboard_cleanup():
    presentation = SimpleNamespace(
        id=uuid.uuid4(),
        theme={"kindergarten_generation": {"outline_status": "pending"}},
    )

    class FakeSession:
        rolled_back = False
        committed = False

        async def rollback(self):
            self.rolled_back = True

        async def refresh(self, _value):
            return None

        def add(self, _value):
            return None

        async def commit(self):
            self.committed = True

    session = FakeSession()
    asyncio.run(
        kindergarten_endpoint._persist_outline_failure(
            presentation,
            "模型生成失败",
            session,
        )
    )

    generation = presentation.theme["kindergarten_generation"]
    assert session.rolled_back is True
    assert session.committed is True
    assert generation["outline_status"] == "failed"
    assert generation["outline_error"] == "模型生成失败"


def _plan(*, reveal_answer: str = "B") -> KindergartenLessonPlan:
    return KindergartenLessonPlan.model_validate(
        {
            "meta": {
                "topic": "认识森林动物",
                "age_group": "4-5岁",
                "domain": "science",
                "duration_minutes": 20,
            },
            "lesson_goals": ["观察小兔子的外形特征"],
            "lesson_arc": ["进入森林", "猜耳朵", "揭晓答案"],
            "slides": [
                {
                    "slide_no": 1,
                    "slide_type": "cover-scene",
                    "teaching_goal": "进入森林情境",
                    "screen_content": {"title": "森林探索队", "points": []},
                    "interaction": {"type": "move"},
                    "teacher_note": "邀请幼儿一起做出发动作进入森林探索情境。",
                    "assets": [],
                },
                {
                    "slide_no": 2,
                    "slide_type": "guess-partial",
                    "teaching_goal": "根据长耳朵识别小兔子",
                    "screen_content": {
                        "title": "猜猜是谁？",
                        "points": ["谁有长长的耳朵？"],
                    },
                    "interaction": {"type": "guess"},
                    "teacher_note": "先观察耳朵，再让幼儿从两个选项中猜一猜。",
                    "assets": [
                        {
                            "slot": "question-image",
                            "semantic_label": "小兔子的两只长耳朵",
                            "description": "一只白色小兔子的两只长耳朵，不出现文字",
                            "expected_count": 1,
                            "role": "framed-image",
                        }
                    ],
                    "game": {
                        "type": "guess",
                        "activity_id": "forest-rabbit-1",
                        "answer_key": "B",
                        "options": {"A": "小猫", "B": "小兔子"},
                    },
                },
                {
                    "slide_no": 3,
                    "slide_type": "answer-reveal",
                    "teaching_goal": "确认答案并观察完整小兔子",
                    "screen_content": {
                        "title": "原来是小兔子！",
                        "points": ["它有长长的耳朵"],
                    },
                    "interaction": {"type": "imitate"},
                    "teacher_note": "揭晓完整小兔子后，请幼儿用双手模仿长耳朵。",
                    "assets": [
                        {
                            "slot": "answer-image",
                            "semantic_label": "完整白色小兔子",
                            "description": "一只完整白色小兔子，长耳朵清楚，不出现文字",
                            "expected_count": 1,
                            "role": "framed-image",
                        }
                    ],
                    "game": {
                        "type": "guess",
                        "activity_id": "forest-rabbit-1",
                        "answer_key": reveal_answer,
                        "options": {"A": "小猫", "B": "小兔子"},
                    },
                },
            ],
        }
    )


def test_classroom_without_cover_gets_cover_without_losing_opening_content():
    plan = _plan()
    original_content = plan.slides[1].screen_content.title
    source = plan.model_copy(
        update={
            "slides": [
                slide.model_copy(update={"slide_no": index})
                for index, slide in enumerate(plan.slides[1:], start=1)
            ]
        }
    )

    normalized = planning_service._ensure_cover_contract(source, "classroom")

    assert len(normalized.slides) == len(source.slides) + 1
    assert normalized.slides[0].slide_type == "cover-scene"
    assert normalized.slides[0].screen_content.title == "认识森林动物"
    assert normalized.slides[0].screen_content.points == []
    assert "使用类型：幼儿园集体教学" in normalized.slides[0].teacher_note
    assert normalized.slides[1].screen_content.title == original_content
    assert [slide.slide_no for slide in normalized.slides] == [1, 2, 3]


def test_cover_insert_never_discards_closing_to_keep_requested_page_count():
    import pytest
    plan = _plan()
    source = plan.model_copy(
        update={
            "slides": [
                slide.model_copy(update={"slide_no": index, "slide_type": "other"})
                for index, slide in enumerate(plan.slides, start=1)
            ]
        }
    )

    with pytest.raises(ValueError, match="不能自动删除末页正文"):
        planning_service._ensure_cover_contract(
            source, "classroom", target_count=len(source.slides)
        )


def test_existing_reveal_with_wrong_activity_id_is_linked_without_changing_pages():
    plan = _plan()
    reveal = plan.slides[2]
    reveal.game.activity_id = "separate-reveal-id"
    reveal.game.answer_key = "rabbit"
    reveal.game.options = {"cat": "小猫", "rabbit": "小兔子"}
    original = plan.model_dump(mode="json")
    repaired = planning_service._repair_classroom_activity_contracts(plan, max_slides=3)
    assert planning_service.validate_kindergarten_lesson_plan(repaired).passed
    assert len(repaired.slides) == 3
    assert repaired.slides[2].game.activity_id == plan.slides[1].game.activity_id
    assert repaired.slides[2].game.answer_key == "B"
    for before, after in zip(plan.slides, repaired.slides):
        assert before.screen_content == after.screen_content
        assert before.assets == after.assets
        assert before.teacher_note == after.teacher_note
    assert plan.model_dump(mode="json") == original


def test_same_option_letter_does_not_link_a_different_answer():
    plan = _plan()
    plan.slides[2].game.activity_id = "unrelated"
    plan.slides[2].game.options = {"A": "小兔子", "B": "小猫"}
    repaired = planning_service._repair_classroom_activity_contracts(plan, max_slides=3)
    assert repaired.slides[2].game.activity_id == "unrelated"
    assert any(issue.code == "reveal-slide-missing" for issue in planning_service.validate_kindergarten_lesson_plan(repaired).errors)


def test_ambiguous_or_earlier_answer_pages_are_not_reassigned():
    for earlier in (False, True):
        plan = _plan()
        plan.slides[2].game.activity_id = "unrelated"
        if earlier:
            plan.slides[1], plan.slides[2] = plan.slides[2], plan.slides[1]
        else:
            duplicate = plan.slides[2].model_copy(deep=True)
            duplicate.game.activity_id = "another-reveal"
            plan.slides.append(duplicate)
        plan.slides = [slide.model_copy(update={"slide_no": i + 1}) for i, slide in enumerate(plan.slides)]
        repaired = planning_service._repair_classroom_activity_contracts(plan, max_slides=len(plan.slides))
        assert any(issue.code == "reveal-slide-missing" for issue in planning_service.validate_kindergarten_lesson_plan(repaired).errors)
        assert repaired == plan


def test_generated_reveal_uses_answer_text_instead_of_option_id():
    plan = _plan()
    plan.slides = plan.slides[:2]
    repaired = planning_service._repair_classroom_activity_contracts(plan)
    reveal = repaired.slides[2]
    assert reveal.screen_content.points == ["正确答案：小兔子"]
    assert reveal.assets[0].semantic_label == "小兔子"
    assert reveal.game.answer_key == "B"


def test_training_template_mode_does_not_use_child_classroom_pack():
    from api.v1.ppt.endpoints.kindergarten import (
        KindergartenPresentationCreateRequest, _apply_visual_mode,
    )
    plan = _plan()
    result = planning_service.ValidatedKindergartenPlanningResult(
        plan=plan, outline=plan.to_presentation_outline(),
        quality=planning_service.validate_kindergarten_lesson_plan(plan), attempts=1,
    )
    payload = KindergartenPresentationCreateRequest(
        topic="教师观察记录培训", content_mode="training", template="auto",
    )
    _, routing, _ = _apply_visual_mode(payload, result)
    assert routing.template == "training-case"


def test_training_ai_background_still_uses_teacher_pack_not_child_skeleton():
    from api.v1.ppt.endpoints.kindergarten import (
        KindergartenPresentationCreateRequest, _apply_visual_mode,
    )
    plan = _plan()
    result = planning_service.ValidatedKindergartenPlanningResult(
        plan=plan, outline=plan.to_presentation_outline(),
        quality=planning_service.validate_kindergarten_lesson_plan(plan), attempts=1,
    )
    payload = KindergartenPresentationCreateRequest(
        topic="教师观察记录培训",
        content_mode="training",
        template="auto",
        visual_mode="ai-background",
    )
    _, routing, _ = _apply_visual_mode(payload, result)
    assert routing.template != "ai-visual"
    assert routing.template in {"training-case", "training-action", "teacher-training"}


def test_missing_reveal_does_not_expand_requested_deck_or_drop_closing():
    plan = _plan()
    plan.slides = plan.slides[:2]
    closing = plan.slides[-1].model_copy(update={
        "slide_no": 3, "slide_type": "recap", "game": None,
    })
    plan.slides.append(closing)
    repaired = planning_service._repair_classroom_activity_contracts(plan, max_slides=3)
    assert len(repaired.slides) == 3
    assert repaired.slides[-1] == closing
    report = planning_service.validate_kindergarten_lesson_plan(repaired)
    assert any(issue.code == "reveal-slide-missing" for issue in report.errors)


def test_forty_page_plan_without_cover_fails_instead_of_dropping_content():
    import pytest

    plan = _plan()
    source_slide = plan.slides[0].model_copy(
        update={"slide_type": "other"}
    )
    plan = plan.model_copy(
        update={
            "slides": [
                source_slide.model_copy(update={"slide_no": index})
                for index in range(1, 41)
            ]
        }
    )

    with pytest.raises(ValueError, match="无法在不丢失正文"):
        planning_service._ensure_cover_contract(plan, "classroom")


def test_training_sequence_without_game_keeps_sequence_layout_semantics():
    plan = _plan()
    sequence = plan.slides[1].model_copy(
        update={
            "slide_type": "sequence",
            "game": None,
            "layout_capabilities": ["scene", "sequence"],
        }
    )
    plan = plan.model_copy(
        update={"slides": [plan.slides[0], sequence, plan.slides[2]]}
    )

    normalized = planning_service._normalize_training_contracts(plan)

    assert normalized.slides[1].slide_type == "sequence"
    assert "sequence" in normalized.slides[1].layout_capabilities


def _training_steps_plan():
    plan = _plan()
    plan.meta.topic = "如何记录儿童游戏证据"
    plan.lesson_goals = ["区分主观判断与可观察的证据"]
    plan.lesson_arc = ["提出问题", "练习记录", "复盘验证"]
    for index, slide in enumerate(plan.slides):
        slide.slide_type = ["cover-scene", "sequence", "recap"][index]
        slide.screen_content.title = [plan.meta.topic, "三步记录证据", "复盘本周记录"][index]
        slide.screen_content.points = ["记录时间和儿童原话", "描述动作，再讨论支持策略"]
        slide.screen_content.instruction = None
        slide.game = None
        slide.teacher_note = "组织教师讨论真实记录。"
        slide.teaching_goal = "用可观察证据讨论支持策略"
        slide.assets = []
        slide.layout_capabilities = ["scene", "sequence"] if index == 1 else ["scene"]
    return plan


def test_training_steps_are_not_a_child_sorting_game():
    plan = _training_steps_plan()
    assert planning_service.validate_kindergarten_lesson_plan(plan, content_mode="training").passed
    classroom_report = planning_service.validate_kindergarten_lesson_plan(plan)
    assert "game-contract-missing" in {issue.code for issue in classroom_report.errors}


def test_training_still_validates_explicit_sorting_game_answers():
    from models.kindergarten_lesson_plan import LessonGameSpec
    plan = _training_steps_plan()
    plan.slides[1].game = LessonGameSpec(type="sequence", activity_id="record-steps")
    report = planning_service.validate_kindergarten_lesson_plan(plan, content_mode="training")
    assert "sequence-order-missing" in {issue.code for issue in report.errors}


def test_training_steps_and_stale_caption_are_repaired_without_regenerating(monkeypatch):
    from models.kindergarten_lesson_plan import LessonAssetSpec
    plan = _training_steps_plan()
    plan.slides[1].assets = [LessonAssetSpec(
        slot="evidence", semantic_label="教师观察记录",
        description="教师在游戏现场记录儿童原话与动作，不包含文字。",
        audience_text="这是正文整理前的旧句子",
    )]
    calls = []
    async def fake_generate(**kwargs):
        calls.append(kwargs)
        return plan
    monkeypatch.setattr(planning_service, "generate_kindergarten_lesson_plan", fake_generate)
    result = asyncio.run(planning_service.generate_validated_kindergarten_presentation_outline(
        topic=plan.meta.topic, age_group="教师", domain="comprehensive", duration_minutes=20,
        n_slides=3, instructions=None, source_context=None, content_mode="training",
    ))
    assert result.quality.passed
    assert len(calls) == 1
    assert result.plan.slides[1].slide_type == "sequence"
    assert result.plan.slides[1].screen_content.points == plan.slides[1].screen_content.points
    assert result.plan.slides[1].assets[0].audience_text is None
    assert result.plan.slides[1].assets[0].semantic_label == "教师观察记录"
    assert result.outline.slides[1].content_contract.visual_audience == "teacher"


def test_answer_mismatch_is_repaired_without_second_model_call(monkeypatch):
    calls = []

    async def fake_generate(**kwargs):
        calls.append(kwargs)
        return _plan(reveal_answer="A")

    monkeypatch.setattr(
        planning_service,
        "generate_kindergarten_lesson_plan",
        fake_generate,
    )

    result = asyncio.run(
        planning_service.generate_validated_kindergarten_presentation_outline(
            topic="认识森林动物",
            age_group="4-5岁",
            domain="science",
            duration_minutes=20,
            n_slides=3,
            instructions="课堂要有猜一猜",
            source_context=None,
        )
    )

    assert result.attempts == 1
    assert result.quality.passed is True
    assert len(calls) == 1
    question = result.outline.slides[1].content_contract
    reveal = result.outline.slides[2].content_contract
    assert question is not None
    assert reveal is not None
    assert question.activity_id == "forest-rabbit-1"
    assert question.answer_key == "B"
    assert reveal.answer_key == "B"


def test_unlisted_answer_is_not_invented_as_an_extra_option():
    from services.kindergarten_plan_quality_service import validate_kindergarten_lesson_plan

    plan = _plan()
    question = plan.slides[1]
    broken_question = question.model_copy(
        update={
            "game": question.game.model_copy(
                update={"answer_key": "小松鼠"}
            )
        }
    )
    plan = plan.model_copy(
        update={"slides": [plan.slides[0], broken_question]}
    )
    report = validate_kindergarten_lesson_plan(plan)

    assert {
        "answer-not-in-options",
        "reveal-slide-missing",
    }.issubset({issue.code for issue in report.errors})

    repaired = planning_service._repair_machine_contracts(plan, report)
    repaired_report = validate_kindergarten_lesson_plan(repaired)

    assert not repaired_report.passed
    assert len(repaired.slides) == 2
    assert repaired.model_dump() == plan.model_dump()


def test_answer_in_question_cannot_be_hidden_by_removing_game_metadata():
    from services.kindergarten_plan_quality_service import validate_kindergarten_lesson_plan
    plan = _plan()
    plan.slides[1].screen_content.points.append("答案是小兔子")
    report = validate_kindergarten_lesson_plan(plan)
    assert "question-reveals-answer" in {issue.code for issue in report.errors}
    repaired = planning_service._repair_machine_contracts(plan, report)
    assert not validate_kindergarten_lesson_plan(repaired).passed
    assert repaired.slides[1].slide_type == "guess-partial"


def test_unproven_caption_binding_falls_back_to_scene_without_discarding_lesson():
    from services.kindergarten_plan_quality_service import validate_kindergarten_lesson_plan
    from services.classroom_content_mapping import preferred_classroom_layout
    plan = _plan(reveal_answer="A")
    plan.slides[1].assets[0].audience_text = "小兔子的耳朵真长呀"
    original = plan.to_presentation_outline().slides[1].content
    report = validate_kindergarten_lesson_plan(plan)
    repaired = planning_service._repair_machine_contracts(plan, report)
    assert validate_kindergarten_lesson_plan(repaired).passed
    outline = repaired.to_presentation_outline().slides[1]
    assert outline.content == original
    assert outline.content_contract.asset_contracts[0].audience_text is None
    assert preferred_classroom_layout(outline).startswith("classroom_scene_")
    assert repaired.slides[2].game.answer_key == "B"


def test_invalid_game_contract_cannot_be_hidden_by_downgrading_the_question(monkeypatch):
    calls = []
    plan = _plan(reveal_answer="B")
    bad_question = plan.slides[1].model_copy(update={"game": None})
    plan = plan.model_copy(
        update={"slides": [plan.slides[0], bad_question, plan.slides[2]]}
    )

    async def fake_generate(**kwargs):
        calls.append(kwargs)
        return plan

    monkeypatch.setattr(
        planning_service,
        "generate_kindergarten_lesson_plan",
        fake_generate,
    )

    import pytest
    with pytest.raises(planning_service.KindergartenPlanningQualityError):
        asyncio.run(
            planning_service.generate_validated_kindergarten_presentation_outline(
                topic="认识森林动物",
                age_group="4-5岁",
                domain="science",
                duration_minutes=20,
                n_slides=3,
                instructions=None,
                source_context=None,
            )
        )

    assert len(calls) == 1
    assert plan.slides[1].slide_type == "guess-partial"


def test_cover_keeps_full_title_and_long_goals_in_notes_without_crop():
    plan = _plan()
    plan.meta.topic = "游戏化教学，如何支持中班幼儿的语言表达？"
    plan.lesson_goals = ["观察儿童在游戏中的具体动作与语言，" * 10 + "完整记录观察证据。",
                         "区分娱乐性游戏规则与促进语言表达的支持策略。"]
    plan.slides[0].teacher_note = "保留教师开场讲稿。" * 100
    result = planning_service._ensure_cover_contract(plan, "training")
    result = planning_service._normalize_training_contracts(result)
    cover = result.slides[0]
    assert cover.screen_content.title == plan.meta.topic
    assert cover.screen_content.points[0] == "培训目的：围绕主题开展研讨与实践"
    for goal in plan.lesson_goals:
        assert goal in cover.teacher_note
    assert plan.slides[0].teacher_note in cover.teacher_note
    assert cover.teacher_note.count("完整目标：") == 1
    assert len(result.slides) == len(plan.slides)
    assert cover.assets[0].role == "background"
    # Both storage models must accept the expanded notes, not only model_copy.
    KindergartenLessonPlan.model_validate(result.model_dump())
    outline = result.to_presentation_outline()
    assert outline.slides[0].content_contract.teacher_note == cover.teacher_note
    assert outline.slides[0].content_contract.requires_images


def test_cover_keeps_whole_short_goal_and_rejects_overlong_title():
    import pytest
    plan = _plan()
    plan.lesson_goals = ["观察叶片的形状。"]
    result = planning_service._ensure_cover_contract(plan, "classroom")
    assert result.slides[0].screen_content.points == []
    assert "观察叶片的形状。" in result.slides[0].teacher_note
    plan.meta.topic = "长主题" * 30
    plan.slides[0].screen_content.title = "长主题" * 30
    with pytest.raises(ValueError, match="请缩短主题"):
        planning_service._ensure_cover_contract(plan, "classroom")


def test_classroom_cover_keeps_child_title_instead_of_generation_prompt():
    plan = _plan()
    plan.meta.topic = "帮我生成一个以自然探索动植物为主的ppt"
    plan.slides[0].screen_content.title = "森林里来一封信，谁是自然小侦探？"
    result = planning_service._ensure_cover_contract(plan, "classroom")
    assert result.slides[0].screen_content.title == "森林里来一封信，谁是自然小侦探？"
    assert result.slides[0].slide_type == "cover-scene"
    assert not result.slides[0].screen_content.title.lower().endswith("ppt")


def test_classroom_cover_normalization_drops_incompatible_realistic_requirement():
    plan = _plan()
    plan.slides[0].visual_representation = "realistic"
    cover = planning_service._ensure_cover_contract(plan, "classroom").slides[0]
    assert cover.visual_representation == "illustration"
    assert cover.assets[0].role == "background"
    assert cover.screen_content.points == []
    assert cover.teacher_note.count("使用类型：幼儿园集体教学") == 1


def test_visual_projection_moves_explanations_without_breaking_lesson_specific_material():
    plan = _plan()
    scene = plan.slides[1]
    scene.game = None
    scene.slide_type = "image-observation"
    scene.screen_content.title = "看看两块积木"
    scene.screen_content.points = ["三角积木", "光照方向不同会使阴影朝不同方向"]
    scene.screen_content.instruction = "请孩子看看两块积木，再说一说哪里不一样。"
    scene.assets[0].audience_text = "三角积木"
    reveal, original = plan.slides[2], scene.model_dump()

    for domain in ("science", "social", "art", "health", "comprehensive"):
        plan.meta.domain = domain
        result = planning_service._prefer_child_visual_projection(plan)
        projected = result.slides[1]
        assert projected.screen_content.points == ["三角积木"]
        assert projected.screen_content.instruction is None
        assert projected.assets == scene.assets
        assert "光照方向不同会使阴影朝不同方向" in projected.teacher_note
        assert scene.screen_content.instruction in projected.teacher_note
        assert result.slides[2].screen_content.points == reveal.screen_content.points
        assert result.slides[2].game == reveal.game
        assert scene.model_dump() == original

    plan.meta.domain = "language"
    scene.screen_content.text_is_material = True
    assert planning_service._prefer_child_visual_projection(plan).slides[1] == scene

    plan.meta.domain = "math"
    scene.screen_content.text_is_material = False
    scene.screen_content.points = ["1＋2＝3", "把两组实物合在一起以后数一数"]
    scene.assets[0].audience_text = None
    assert planning_service._prefer_child_visual_projection(plan).slides[1].screen_content.points == ["1＋2＝3"]

    scene.assets = []
    assert planning_service._prefer_child_visual_projection(plan).slides[1] == scene


def test_planner_normalizes_missing_asset_id_without_inventing_subject_or_answer():
    from services.kindergarten_lesson_planning_service import _normalize_planner_payload

    raw = {"slides": [{"game": {"answer_key": None}, "assets": [
        {"semantic_label": "绘本场景", "observation_subjects": None},
        {"slot": "asset-1", "semantic_label": "耳廓狐", "qa_required": False,
         "observation_subjects": [{"name": "耳廓狐", "environment": "沙漠", "distinguishing_features": ["大耳朵"]}]},
    ]}]}
    slide = _normalize_planner_payload(raw)["slides"][0]
    assert slide["assets"][0] == {"slot": "asset-1-local", "semantic_label": "绘本场景", "observation_subjects": []}
    assert slide["assets"][1]["slot"] == "asset-1" and slide["assets"][1]["qa_required"]
    assert slide["game"]["answer_key"] is None
