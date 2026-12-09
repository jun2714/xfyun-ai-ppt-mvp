from dataclasses import dataclass
from typing import Any

from models.image_policy import ImagePolicy
from models.layout_metadata import LayoutMetadata
from models.presentation_layout import PresentationLayoutModel
from models.presentation_outline_model import PresentationOutlineModel, SlideContentContract
from models.presentation_structure_model import PresentationStructureModel


IMAGE_PROMPT_KEYS = {"image_prompt", "__image_prompt__"}


class LayoutCompatibilityError(ValueError):
    """Raised when the confirmed outline cannot use the available layouts safely."""

    def __init__(
        self,
        message: str,
        *,
        slide_number: int | None = None,
        contract: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.slide_number = slide_number
        self.contract = contract


def schema_contains_image_slot(value: Any) -> bool:
    if isinstance(value, dict):
        if any(key in value for key in IMAGE_PROMPT_KEYS):
            return True
        return any(schema_contains_image_slot(child) for child in value.values())
    if isinstance(value, list):
        return any(schema_contains_image_slot(child) for child in value)
    return False


def schema_contains_chart_slot(value: Any) -> bool:
    """Detect editable chart content in a generated template schema."""
    if isinstance(value, dict):
        if value.get("x-element-type") == "chart":
            return True
        if "chart_type" in value or "chartType" in value:
            return True
        return any(schema_contains_chart_slot(child) for child in value.values())
    if isinstance(value, list):
        return any(schema_contains_chart_slot(child) for child in value)
    return False


@dataclass(frozen=True)
class LayoutCandidates:
    layout: PresentationLayoutModel
    original_indices: list[int]


def get_layout_candidates(
    layout: PresentationLayoutModel,
    image_policy: ImagePolicy,
) -> LayoutCandidates:
    original_indices = list(range(len(layout.slides)))

    if image_policy is ImagePolicy.DISABLED:
        original_indices = [
            index
            for index in original_indices
            if not schema_contains_image_slot(layout.slides[index].json_schema)
        ]

    if not layout.allow_charts:
        original_indices = [
            index
            for index in original_indices
            if not schema_contains_chart_slot(layout.slides[index].json_schema)
        ]

    if not original_indices:
        detail = (
            "The selected template has no non-chart layout compatible with the current image policy"
            if not layout.allow_charts
            else "The selected template has no layout compatible with imagePolicy=disabled"
        )
        raise LayoutCompatibilityError(detail)

    candidate_slides = [layout.slides[index] for index in original_indices]
    return LayoutCandidates(
        layout=PresentationLayoutModel(
            name=layout.name,
            # An ordered template is only still ordered when filtering retained every
            # layout. Otherwise its original sequence can no longer be applied safely.
            ordered=layout.ordered and len(candidate_slides) == len(layout.slides),
            icon_type=layout.icon_type,
            icon_weight=layout.icon_weight,
            allow_charts=layout.allow_charts,
            slides=candidate_slides,
        ),
        original_indices=original_indices,
    )


def _normalized_capabilities(values: list[str]) -> set[str]:
    return {
        value.strip().casefold().replace("_", "-")
        for value in values
        if isinstance(value, str) and value.strip()
    }


def _is_teaching_contract(contract: SlideContentContract) -> bool:
    return bool(
        contract.preserve_visible_copy
        or contract.teaching_goal
        or contract.teacher_note
        or contract.activity_id
        or contract.required_asset_semantics
        or contract.preferred_layout_capabilities
    )


def _structural_layout_matches_contract(
    contract: SlideContentContract,
    layout_schema: dict[str, Any],
) -> bool:
    # This check intentionally enforces only facts that can be proven from the
    # generated JSON schema. Relationship, item capacity and exact media role need
    # audited LayoutMetadata; guessing them here would create false hard failures.
    if contract.requires_images and not schema_contains_image_slot(layout_schema):
        return False
    return True


def _media_matches(contract: SlideContentContract, metadata: LayoutMetadata) -> bool:
    media = metadata.media
    if not contract.requires_images:
        return True
    if media.total_slots < 1:
        return False
    if contract.media_role == "background":
        return media.background_slots >= 1
    if contract.media_role == "framed-image":
        return media.framed_image_slots >= 1
    if contract.media_role == "cutout":
        return media.cutout_slots >= 1
    if contract.media_role == "mixed":
        available_roles = sum(
            count > 0
            for count in (
                media.background_slots,
                media.framed_image_slots,
                media.cutout_slots,
            )
        )
        return available_roles >= 2
    return media.total_slots >= 1


def _metadata_matches_contract(
    contract: SlideContentContract,
    metadata: LayoutMetadata,
) -> bool:
    shape = metadata.content_shape
    relationship = (shape.relationship or "").strip().casefold().replace("_", "-")
    if (
        relationship
        and contract.relationship != "unknown"
        and relationship != contract.relationship
    ):
        return False

    if contract.item_count < shape.min_items or contract.item_count > shape.max_items:
        return False
    if not _media_matches(contract, metadata):
        return False
    if contract.visible_characters > metadata.readability.maximum_visible_characters:
        return False

    preferred = _normalized_capabilities(contract.preferred_layout_capabilities)
    available = _normalized_capabilities(metadata.capabilities)
    # Capabilities are soft alternatives inside a hard-audited layout family. A
    # planner may request [question, image-text]; matching either one is useful,
    # while the relationship/media/capacity checks above remain mandatory.
    if preferred and available and not preferred.intersection(available):
        return False
    return True


def get_allowed_layout_indices_for_outline(
    presentation_outline: PresentationOutlineModel,
    presentation_layout: PresentationLayoutModel,
) -> list[list[int]] | None:
    """Build per-slide hard choices from safe structural facts and audits.

    Generic legacy decks keep their old LLM-only layout choice when no audited
    metadata or teaching contract is present. Kindergarten contracts activate a
    minimal structural guard immediately: a slide whose lesson contract requires
    imagery cannot be assigned a schema with no editable image slot. When audited
    metadata exists, stronger relationship/media/capacity/readability checks are
    applied on top of that structural guard.
    """
    from templates.education_variants import semantic_template_audience
    audience = semantic_template_audience(presentation_layout.name)
    if audience:
        from services.classroom_content_mapping import (
            preferred_classroom_layout, build_classroom_content,
        )
        choices = []
        six_card_matching = any(layout.id == "classroom_cards_matching_6" for layout in presentation_layout.slides)
        for index, slide in enumerate(presentation_outline.slides):
            try:
                preferred = preferred_classroom_layout(slide, index, six_card_matching=six_card_matching)
                if audience == "teacher":
                    preferred = preferred.replace("classroom_", "classroom_training_", 1)
                # Keep the semantic family and exact point/image count. A card
                # cannot become a whole scene just to squeeze in its captions.
                family = preferred.rsplit("_", 1)[0]
                if "_scene_" in preferred:
                    family = preferred.split("_scene_")[0] + "_scene_"
                elif "_cards_" in preferred:
                    family = preferred.split("_cards_")[0] + "_cards_"
                candidates = [i for i, layout in enumerate(presentation_layout.slides)
                              if layout.id == preferred or (
                                  not preferred.endswith("_cover")
                                  and layout.id.startswith(family)
                                  and layout.id.rsplit("_", 1)[-1] == preferred.rsplit("_", 1)[-1])]
                target = preferred
                if audience == "teacher" and "_scene_" in preferred:
                    prefix, count = preferred.split("_scene_", 1)
                    point_count = count.rsplit("_", 1)[-1]
                    available = {
                        presentation_layout.slides[candidate].id
                        for candidate in candidates
                    }
                    rotation_ids = [
                        f"{prefix}_scene_left_{point_count}",
                        f"{prefix}_scene_top_{point_count}",
                        f"{prefix}_scene_right_{point_count}",
                        f"{prefix}_scene_roomy_{point_count}",
                    ]
                    rotation_ids = [layout_id for layout_id in rotation_ids
                                    if layout_id in available]
                    if rotation_ids:
                        target = rotation_ids[index % len(rotation_ids)]
                from templates.education_catalog import INTERACTIVE_PACK_IDS
                if presentation_layout.name in INTERACTIVE_PACK_IDS and not preferred.endswith("_cover"):
                    from services.teaching_interaction_service import teaching_page_role
                    role = teaching_page_role(slide)
                    kind = "cards" if "_cards_" in preferred else "scene"
                    prefix = "classroom_training" if audience == "teacher" else "classroom"
                    role = role or ("discuss" if audience == "teacher" else "observe")
                    target = f"{prefix}_{kind}_{role}_{preferred.rsplit('_', 1)[-1]}"
                    # Try a roomy equivalent before using a differently labelled
                    # activity. Never change the image/point count or screen copy.
                    roomy = f"{prefix}_{kind}_roomy_{preferred.rsplit('_', 1)[-1]}"
                    candidates = [i for i in candidates if presentation_layout.slides[i].id in {target, roomy}]
                candidates.sort(key=lambda i: (
                    presentation_layout.slides[i].id != target,
                    presentation_layout.slides[i].id != preferred,
                    "_roomy_" in presentation_layout.slides[i].id, i))
                selected = None
                last_error = "没有保留相同图文数量的兼容版式"
                for candidate in candidates:
                    try:
                        build_classroom_content(presentation_layout.slides[candidate].json_schema, slide)
                    except ValueError as error:
                        last_error = str(error)
                        continue
                    selected = candidate
                    break
                if selected is None:
                    raise ValueError(last_error)
                choices.append([selected])
            except (ValueError, StopIteration) as error:
                raise LayoutCompatibilityError(
                    f"第 {index + 1} 页在当前模板的大字号版式中放不下，请换用更宽松的模板或在大纲中拆页：{error}",
                    slide_number=index + 1,
                ) from error
        return choices

    audited_indices = [
        index
        for index, layout in enumerate(presentation_layout.slides)
        if layout.metadata is not None
        and layout.metadata.quality_status.strip().casefold() == "passed"
    ]
    has_teaching_contract = any(
        slide.content_contract is not None
        and _is_teaching_contract(slide.content_contract)
        for slide in presentation_outline.slides
    )
    if not audited_indices and not has_teaching_contract:
        return None

    all_indices = list(range(len(presentation_layout.slides)))
    allowed_by_slide: list[list[int]] = []
    for slide_number, outline_slide in enumerate(presentation_outline.slides, start=1):
        contract = outline_slide.content_contract
        if contract is None:
            allowed_by_slide.append(all_indices)
            continue

        structural = [
            index
            for index in all_indices
            if _structural_layout_matches_contract(
                contract,
                presentation_layout.slides[index].json_schema,
            )
        ]
        if not structural:
            raise LayoutCompatibilityError(
                f"Slide {slide_number} requires visual assets but the selected template has no compatible image layout",
                slide_number=slide_number,
                contract=contract.model_dump(mode="json"),
            )

        if contract.preserve_visible_copy:
            # Local import avoids coupling model/schema initialization to the
            # generation module. This helper makes no model or network request.
            from utils.llm_calls.generate_slide_content import reviewed_outline_fits_schema

            structural = [
                index for index in structural
                if reviewed_outline_fits_schema(
                    presentation_layout.slides[index].json_schema, outline_slide.content
                )
            ]
            if not structural:
                raise LayoutCompatibilityError(
                    f"Slide {slide_number} reviewed text does not fit any compatible layout; choose a roomier template",
                    slide_number=slide_number,
                    contract=contract.model_dump(mode="json"),
                )

        if audited_indices:
            compatible = [
                index
                for index in structural
                if index in audited_indices
                and _metadata_matches_contract(
                    contract,
                    presentation_layout.slides[index].metadata,
                )
            ]
            if not compatible:
                raise LayoutCompatibilityError(
                    f"Slide {slide_number} has no audited layout compatible with its content contract",
                    slide_number=slide_number,
                    contract=contract.model_dump(mode="json"),
                )
            allowed_by_slide.append(compatible)
            continue

        allowed_by_slide.append(structural)

    return allowed_by_slide


def remap_and_validate_structure(
    structure: PresentationStructureModel,
    candidates: LayoutCandidates,
    expected_slide_count: int,
) -> PresentationStructureModel:
    if len(structure.slides) != expected_slide_count:
        raise LayoutCompatibilityError(
            "Layout selection count does not match the confirmed outline count"
        )

    candidate_count = len(candidates.original_indices)
    invalid = next(
        (
            index
            for index in structure.slides
            if index < 0 or index >= candidate_count
        ),
        None,
    )
    if invalid is not None:
        raise LayoutCompatibilityError(
            f"Layout selection returned invalid candidate index {invalid}"
        )

    return PresentationStructureModel(
        slides=[candidates.original_indices[index] for index in structure.slides]
    )
