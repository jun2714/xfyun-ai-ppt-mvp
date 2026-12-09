from __future__ import annotations

from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator, model_validator

from models.presentation_outline_model import (
    ObservationSubject,
    PresentationOutlineModel,
    SlideAssetContract,
    SlideContentContract,
    SlideOutlineModel,
)


KindergartenDomain = Literal[
    "science",
    "language",
    "math",
    "health",
    "social",
    "art",
    "comprehensive",
]

KindergartenSlideType = Literal[
    "cover-scene",
    "story-intro",
    "knowledge-single",
    "image-observation",
    "compare",
    "guess-partial",
    "guess-shadow",
    "answer-reveal",
    "memory-show",
    "memory-missing",
    "matching",
    "classification",
    "sequence",
    "recap",
    "ending-scene",
    "other",
]

KindergartenInteractionType = Literal[
    "none",
    "observe",
    "imitate",
    "choose",
    "guess",
    "match",
    "classify",
    "sequence",
    "discuss",
    "move",
    "recall",
]


class LessonMeta(BaseModel):
    topic: str = Field(min_length=1, max_length=200)
    age_group: str = Field(min_length=1, max_length=40)
    domain: KindergartenDomain = "comprehensive"
    duration_minutes: int = Field(default=20, ge=5, le=90)


class ScreenContent(BaseModel):
    section: Optional[str] = Field(default=None, max_length=80)
    title: str = Field(min_length=1, max_length=80)
    points: List[str] = Field(default_factory=list, max_length=6)
    instruction: Optional[str] = Field(default=None, max_length=120)
    text_is_material: bool = Field(
        default=False,
        description="True only if the visible words, numbers, symbols, or exact text requested by the teacher are the material children need to inspect or use. Not for ordinary explanation.",
    )


class LessonInteraction(BaseModel):
    type: KindergartenInteractionType = "none"
    instruction: Optional[str] = Field(default=None, max_length=180)

    @field_validator(
        "type", mode="before",
        json_schema_input_type=Union[
            KindergartenInteractionType, Literal["observation", "compare", "reveal"],
        ],
    )
    @classmethod
    def normalize_observation_action(cls, value):
        # The slide role still records compare/reveal; its child action is observe.
        if isinstance(value, str) and value in {"observation", "compare", "reveal"}:
            return "observe"
        return value


class LessonAssetSpec(BaseModel):
    slot: str = Field(min_length=1, max_length=80)
    semantic_label: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=800)
    required: bool = True
    expected_count: int = Field(default=1, ge=1, le=12)
    role: Literal["background", "framed-image", "cutout"] = "framed-image"
    qa_required: bool = True
    observation_subjects: List[ObservationSubject] = Field(
        default_factory=list, max_length=6,
        description="For realistic observation images: concrete subject/species, its environment and distinguishing visible features. Reuse the same identity in later cartoon activities. These are requirements, not verified facts.",
    )
    audience_text: Optional[str] = Field(
        default=None, max_length=160,
        description="Exact screen_content.points phrase illustrated by this asset. Never use list position to guess the binding. Omit for a whole-scene image.",
    )


class LessonGameSpec(BaseModel):
    type: Literal[
        "guess",
        "memory",
        "matching",
        "classification",
        "sequence",
        "choice",
    ]
    activity_id: str = Field(min_length=1, max_length=120)
    question: Optional[str] = Field(default=None, max_length=200)
    answer_key: Optional[str] = Field(default=None, max_length=300)
    options: Dict[str, str] = Field(default_factory=dict)
    answer_map: Dict[str, str] = Field(default_factory=dict)
    sequence_order: List[str] = Field(default_factory=list, max_length=12)

    @field_validator(
        "options", "answer_map", mode="before",
        json_schema_input_type=Optional[Dict[str, str]],
    )
    @classmethod
    def normalize_optional_map(cls, value):
        return {} if value is None else value

    @field_validator(
        "sequence_order", mode="before",
        json_schema_input_type=Optional[List[str]],
    )
    @classmethod
    def normalize_optional_order(cls, value):
        return [] if value is None else value


class KindergartenSlidePlan(BaseModel):
    slide_no: int = Field(ge=1, le=100)
    slide_type: KindergartenSlideType
    visual_representation: Literal["auto", "realistic", "illustration"] = Field(
        default="auto", description="realistic: accurate AI naturalistic observation image; illustration: cartoon activity image. Choose per page, not per deck.",
    )
    teaching_goal: str = Field(min_length=1, max_length=300)
    screen_content: ScreenContent
    interaction: LessonInteraction = Field(default_factory=LessonInteraction)
    teacher_note: str = Field(min_length=1, max_length=12000)
    assets: List[LessonAssetSpec] = Field(default_factory=list, max_length=12)
    game: Optional[LessonGameSpec] = None
    layout_capabilities: List[str] = Field(default_factory=list, max_length=8)

    @field_validator(
        "slide_type", mode="before",
        json_schema_input_type=Union[KindergartenSlideType, Literal["observation"]],
    )
    @classmethod
    def normalize_observation_role(cls, value):
        return "image-observation" if value == "observation" else value


class KindergartenLessonPlan(BaseModel):
    meta: LessonMeta
    lesson_goals: List[str] = Field(min_length=1, max_length=6)
    lesson_arc: List[str] = Field(min_length=1, max_length=20)
    slides: List[KindergartenSlidePlan] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def validate_slide_numbers(self):
        expected = list(range(1, len(self.slides) + 1))
        actual = [slide.slide_no for slide in self.slides]
        if actual != expected:
            raise ValueError(
                "slide_no must be sequential and one-based: "
                f"expected {expected}, got {actual}"
            )
        return self

    def to_presentation_outline(self) -> PresentationOutlineModel:
        slides: list[SlideOutlineModel] = []
        for slide in self.slides:
            visible_lines: list[str] = [slide.screen_content.title]
            visible_lines.extend(f"- {point}" for point in slide.screen_content.points)
            if slide.screen_content.instruction:
                visible_lines.append(slide.screen_content.instruction)

            relationship = _relationship_for_slide(slide)
            required_assets = [asset for asset in slide.assets if asset.required]
            required_semantics = [asset.semantic_label for asset in required_assets]
            answer_key = slide.game.answer_key if slide.game else None
            activity_id = slide.game.activity_id if slide.game else None

            slides.append(
                SlideOutlineModel(
                    content="\n".join(visible_lines),
                    content_contract=SlideContentContract(
                        visual_representation=slide.visual_representation,
                        teaching_domain=self.meta.domain,
                        relationship=relationship,
                        item_count=_item_count_for_slide(slide),
                        requires_images=bool(required_semantics),
                        media_role=_media_role_for_assets(slide.assets),
                        visible_characters=len("".join(visible_lines)),
                        preserve_visible_copy=True,
                        screen_title=slide.screen_content.title,
                        screen_points=list(slide.screen_content.points),
                        screen_instruction=slide.screen_content.instruction,
                        interaction_instruction=slide.interaction.instruction,
                        classroom_role=slide.slide_type,
                        teaching_goal=slide.teaching_goal,
                        teacher_note=slide.teacher_note,
                        interaction_type=slide.interaction.type,
                        activity_id=activity_id,
                        answer_key=answer_key,
                        game_options=dict(slide.game.options) if slide.game else {},
                        game_answer_map=dict(slide.game.answer_map) if slide.game else {},
                        game_sequence_order=list(slide.game.sequence_order) if slide.game else [],
                        required_asset_semantics=required_semantics,
                        asset_contracts=[
                            SlideAssetContract(
                                planning_slot=asset.slot,
                                semantic_label=asset.semantic_label,
                                description=asset.description,
                                expected_count=asset.expected_count,
                                role=asset.role,
                                qa_required=asset.qa_required,
                                audience_text=asset.audience_text,
                                observation_subjects=asset.observation_subjects,
                            )
                            for asset in required_assets
                        ],
                        preferred_layout_capabilities=slide.layout_capabilities,
                    ),
                )
            )
        return PresentationOutlineModel(slides=slides)


def _relationship_for_slide(slide: KindergartenSlidePlan):
    if slide.slide_type in {"guess-partial", "guess-shadow", "memory-missing"}:
        return "question"
    if slide.slide_type == "answer-reveal":
        return "reveal"
    if slide.slide_type == "matching":
        return "matching"
    if slide.slide_type == "classification":
        return "classification"
    if slide.slide_type == "sequence":
        return "sequence"
    if slide.slide_type == "compare":
        return "comparison"
    # Cover layouts use a title/subtitle contract rather than a story-body
    # contract. Keeping the cover as "single" lets the AI visual router choose
    # the dedicated title composition instead of a normal content page.
    if slide.slide_type == "cover-scene":
        return "single"
    if slide.slide_type in {"story-intro", "ending-scene"}:
        return "story"
    if slide.slide_type == "memory-show":
        return "multi-item"
    if len(slide.screen_content.points) > 1:
        return "multi-item"
    return "single"


def _item_count_for_slide(slide: KindergartenSlidePlan) -> int:
    game = slide.game
    game_item_count = max(
        len(game.options) if game else 0,
        len(game.answer_map) if game else 0,
        len(game.sequence_order) if game else 0,
    )
    # For memory-show and image-driven pages, the actual visual objects can be
    # the only items on screen. Backgrounds are scene context, not countable
    # teaching items, so do not let one full-bleed background turn a title slide
    # into a one-item content grid.
    visual_item_count = sum(
        asset.expected_count
        for asset in slide.assets
        if asset.required and asset.role != "background"
    )
    return min(
        12,
        max(
            len(slide.screen_content.points),
            game_item_count,
            visual_item_count,
        ),
    )


def _media_role_for_assets(assets: List[LessonAssetSpec]):
    roles = {asset.role for asset in assets if asset.required}
    if not roles:
        return "none"
    if len(roles) > 1:
        return "mixed"
    return next(iter(roles))
