"""Deterministic screen/teacher/visual mapping for the code-owned classroom pack."""
import re
from itertools import permutations

from templates.kindergarten_classroom import CLASSROOM_LAYOUT_PREFIX
from utils.template_text_capacity import locked_text_fits_field
from services.teaching_visual_policy import (
    REALISTIC_DIRECTION, has_conflicting_card_scenes, observation_identity_issue, visual_representation,
)


def _lines(content):
    # Match reviewed Markdown normalization without importing the LLM module.
    lines = []
    for raw in content.splitlines():
        line = re.sub(r"^\s*(?:#{1,6}\s*|[-*+•]\s+|\d+[.)]\s+)", "", raw).strip()
        # Preserve intentional underscore placeholders instead of treating every
        # "__" pair as Markdown emphasis.
        line = line.replace("**", "")
        if line:
            lines.append(line)
    return lines


def screen_roles(outline):
    contract = outline.content_contract
    if not contract or not contract.preserve_visible_copy:
        raise ValueError("幼教课堂版式需要已确认的大纲文案。")
    current = _lines(outline.content)
    if not current:
        raise ValueError("课堂页面没有屏幕内容。")
    snapshot = [contract.screen_title, *contract.screen_points]
    if contract.screen_instruction:
        snapshot.append(contract.screen_instruction)
    if current == snapshot:
        return current[0], list(contract.screen_points), contract.screen_instruction or "", True
    # Teachers may edit Markdown. Never restore stale title/points from metadata.
    # Exact image-caption bindings are usable only if the caption still exists.
    return current[0], current[1:], "", False


def _bound_assets(contract, points):
    assets = []
    for point in points:
        matches = [asset for asset in contract.asset_contracts
                   if asset.audience_text == point and asset.role != "background"]
        if len(matches) != 1:
            return []
        assets.append(matches[0])
    # No duplicate caption or silent omission of another required visual.
    if len(set(points)) != len(points) or len(assets) != len(contract.asset_contracts):
        return []
    return assets


def _matching_card_order(contract, points):
    """Resolve six distinct, explicitly named cards; never infer a match from position."""
    if contract.classroom_role != "matching" or len(points) != 6 or len(set(points)) != 6:
        return []
    pairs = {contract.game_options.get(key, key): contract.game_options.get(value, value)
             for key, value in contract.game_answer_map.items()}
    if len(pairs) != 3 or len(set(pairs.values())) != 3 or set(pairs) & set(pairs.values()):
        return []
    if set(points) != set(pairs) | set(pairs.values()):
        return []
    sources = [point for point in points if point in pairs]
    candidates = [point for point in points if point not in pairs]
    # Never align the two answer columns row-for-row, even if the draft did.
    for order in permutations(candidates):
        if all(pairs[source] != target for source, target in zip(sources, order)):
            return sources + list(order)
    return []


def preferred_classroom_layout(outline, slide_index=0, *, six_card_matching=False):
    if (
        outline.content_contract
        and outline.content_contract.classroom_role == "cover-scene"
    ):
        return "classroom_cover"
    _, points, _, unchanged = screen_roles(outline)
    if (six_card_matching and unchanged and _matching_card_order(outline.content_contract, points)
            and _bound_assets(outline.content_contract, points)):
        return "classroom_cards_matching_6"
    if unchanged and len(points) in (2, 3, 4) and _bound_assets(outline.content_contract, points):
        return f"classroom_cards_{len(points)}"
    side = "left" if slide_index % 2 == 0 else "right"
    return f"classroom_scene_{side}_{len(points)}"


def _image_value(schema, prompt):
    result = {}
    for key in schema.get("properties", {}):
        if key in {"image_prompt", "__image_prompt__"}:
            result[key] = prompt
        elif key in {"image_url", "__image_url__"}:
            result[key] = ""
    return result


def _prompt(assets, title, points, *, training=False, template_style=None, representation="illustration", card=False):
    subjects = "；".join(f"{a.semantic_label}：{a.description or ''}" for a in assets)
    identities = "；".join(
        f"指定对象：{subject.name}；生活/观察环境：{subject.environment}；必须可见的识别特征：{'、'.join(subject.distinguishing_features)}"
        for asset in assets for subject in asset.observation_subjects
    )
    custom_style = template_style.strip() if isinstance(template_style, str) else ""
    if training:
        from services.research_ppt_generation_context import research_ppt_image_options

        style = (
            "专业清晰的教育编辑插画；中国幼儿园真实工作场景，"
            "围绕教师观察、讨论与改进活动；不要拟人角色、童话、商务海报或儿童猜谜。"
            + (custom_style or "浅米白、松石绿、雾蓝配色。")
        )
        if research_ppt_image_options.get().forbid_latin_text:
            style += "禁止英文、拉丁字母、拼音和任何图内标签。"
    elif representation == "realistic":
        style = REALISTIC_DIRECTION
    else:
        style = "统一二维儿童绘本；" + (
            custom_style or "柔和水粉和彩铅，奶油白、薄荷绿、暖珊瑚配色。"
        )
    return (
        f"本页教学主题仅供理解画面，不得把主题绘制成文字：{title}。"
        f"必须看到的教学对象与动作：{subjects or title}。"
        + (f"对象身份约束（不可用其他物种替换）：{identities}。" if identities else "")
        + f"仅用于理解教学关系的文案（不作为图内文字）：{'；'.join(points)}。"
        f"{style}"
        "以本页对象及其真实生活环境决定场景，模板配色不是物种或背景要求。"
        "科学观察中的动物保持真实身体结构和完整轮廓；模仿动作不意味着人兽融合。"
        "未要求人物时无需添加教师或儿童合影。各主体间留出间隔，四周留足安全边距。"
        "主体完整、特征准确、背景简洁；明确要求局部猜谜时只展示约定线索。"
        + ("这是一个独立教学卡片，只画上面指定的对象和动作，不画全班合影、其他卡片内容或共同舞台。" if card else "")
        + ("不要3D、文字、字母、数字、标签或水印。" if representation == "realistic" else
           "不要摄影、3D、文字、字母、数字、标签或水印。")
    )


def _cover_prompt(title, *, assets=(), training=False, template_style=None):
    style = template_style or (
        "浅米白、松石绿、雾蓝的教育编辑插画" if training
        else "奶油白与薄荷绿的柔和水粉绘本插画"
    )
    return (
        f"幼儿园课件封面背景。主题仅供理解场景，绝不能画成文字：{title}。"
        "教学对象与场景依据（不绘制为文字）："
        + "；".join(f"{asset.semantic_label}：{asset.description or ''}" for asset in assets)
        + "。"
        f"{style}。根据主题选择相关幼儿活动、教具和环境，画面温暖、主体准确。"
        "标题中的悬念道具不能替代实际教学对象。只呈现一幅场景，不把全课各页元素拼成合影。"
        + ("教研确需人物时只画一个清楚的工作场景，动作和身体完整。" if training else
           "先考虑只画能代表本课目标的对象和环境。"
           "只有主题确实需要儿童时才加入，优先一名儿童，人物完整，同在一个明确空间，"
           "头、肩、手和窗台、桌边互不交叠；不要让身体穿过窗玻璃或家具。")
        + "16:9 全幅插画，主要人物和教学对象放在左侧及左下方；"
        "右侧约一半为浅色安静背景，将由编辑器覆盖原生标题面板。"
        "只生成无字背景，不要绘制标题、面板、标语、汉字、英文、字母、数字、"
        "伪文字、标签、书封文字、标志或水印。所有标题另由可编辑文字层呈现。"
    )


def build_classroom_content(schema, outline):
    layout_id = str(schema.get("title") or "")
    training = layout_id.startswith("classroom_training_")
    layout_id = layout_id.replace("classroom_training_", "classroom_", 1)
    if not layout_id.startswith(CLASSROOM_LAYOUT_PREFIX):
        raise ValueError("不是课堂专用版式。")
    title, points, cue, unchanged = screen_roles(outline)
    contract = outline.content_contract
    if layout_id == "classroom_cards_matching_6":
        points = _matching_card_order(contract, points)
        if not unchanged or not points:
            raise ValueError("六卡配对需要三组明确的待配对象和候选项。")
    representation = visual_representation(contract) if unchanged and not training else "illustration"
    if unchanged and not training and contract.visual_representation == "realistic":
        issue = observation_identity_issue(contract.asset_contracts)
        if issue:
            raise ValueError(issue)
    cards = layout_id.startswith("classroom_cards_")
    bound = _bound_assets(contract, points) if cards else []
    if cards and not bound:
        raise ValueError("图文卡缺少明确的一对一语义绑定，不能按图片顺序猜测配对。")
    if cards and not unchanged:
        raise ValueError("大纲已修改，请重新匹配课堂版式，不能沿用旧图文卡绑定。")
    pictured_cards = [
        bound[int(component.split("_")[-1])]
        for component, field in schema.get("properties", {}).items()
        if cards and component.startswith("card_") and "visual" in field.get("properties", {})
    ]
    if cards and has_conflicting_card_scenes(pictured_cards):
        raise ValueError("独立图文卡重复使用同一段画面描述，请逐张明确自己的对象与动作，不能把合影重复配给不同短句。")
    if layout_id == "classroom_cover" and len(points) not in ((2,) if training else (0, 2)):
        raise ValueError("课堂封面可只保留标题，或保留原有的两项说明；教研封面保留两项说明。")
    if layout_id != "classroom_cover" and int(layout_id.rsplit("_", 1)[-1]) != len(points):
        raise ValueError("课堂版式的内容单元数与已确认文案不一致。")
    result = {}
    for component, component_schema in schema.get("properties", {}).items():
        fields = component_schema.get("properties", {})
        values = {}
        for key, field in fields.items():
            if component == "heading" and key == "title":
                value = title
            elif component == "invitation" and key == "cue":
                value = cue
            elif component.startswith("point_") and key == "text":
                index = int(component.split("_")[-1])
                value = "" if layout_id == "classroom_cover" and not points else points[index]
            elif component.startswith("card_"):
                index = int(component.split("_")[-1])
                value = (points[index] if key == "text" else
                         _image_value(field, _prompt([bound[index]], points[index], [points[index]], training=training,
                                                     template_style=field.get("x-image-style"), representation=representation, card=True)))
            elif component == "scene" and key == "visual":
                # Edited content supersedes stale asset instructions in scene mode.
                image_prompt = (
                    _cover_prompt(title, assets=contract.asset_contracts if unchanged else [],
                                  training=training, template_style=field.get("x-image-style"))
                    if layout_id == "classroom_cover" else
                    _prompt(contract.asset_contracts if unchanged else [], title, points,
                            training=training, template_style=field.get("x-image-style"), representation=representation)
                )
                value = _image_value(field, image_prompt)
            else:
                raise ValueError(f"未知课堂字段 {component}.{key}")
            if isinstance(value, str) and not locked_text_fits_field(value, field):
                raise ValueError(f"课堂文案在大字号下放不进 {component}.{key}，请在大纲中拆页，不能自动缩写。")
            values[key] = value
        result[component] = values
    metadata = contract.model_dump(mode="json")
    metadata["visual_audience"] = "teacher" if training else "child"
    metadata["visual_representation"] = representation
    if contract.classroom_role in {"guess-shadow", "guess-partial"}:
        concealment = ("只展示主体剪影，不显示内部纹理或完整彩色答案。"
                       if contract.classroom_role == "guess-shadow" else
                       "只显示描述中的局部线索，其他部分必须遮挡，不能展示完整答案主体。")
        for component in result.values():
            visual = component.get("visual") if isinstance(component, dict) else None
            if isinstance(visual, dict) and "image_prompt" in visual:
                visual["image_prompt"] += concealment
    metadata["classroom_mapping_version"] = 1
    metadata["screen_title"] = title
    metadata["screen_points"] = points
    metadata["screen_instruction"] = cue
    if not unchanged:
        metadata["required_asset_semantics"] = []
        metadata["asset_contracts"] = []
    elif layout_id == "classroom_cards_matching_6":
        # Candidate text is intentionally not an image slot on the new layout.
        # Preserve its text and answer mapping without charging or requiring an image.
        metadata["asset_contracts"] = [asset.model_dump(mode="json") for asset in pictured_cards]
        visible_image_semantics = {asset.semantic_label for asset in pictured_cards}
        metadata["required_asset_semantics"] = [
            label for label in contract.required_asset_semantics if label in visible_image_semantics
        ]
    result["__content_contract__"] = metadata
    note = contract.teacher_note or ""
    if contract.interaction_instruction and contract.interaction_instruction not in note:
        note += "\n课堂操作：" + contract.interaction_instruction
    if schema.get("x-teaching-activity") and unchanged:
        from services.teaching_interaction_service import interaction_speaker_notes
        guidance = interaction_speaker_notes(outline)
        if guidance and guidance not in note:
            note += "\n" + guidance
    if layout_id == "classroom_cards_matching_6":
        note += "\n放映时：先请幼儿选一个对象，再由教师读出线索，请幼儿选一张来配对。下载版可用口头或实体卡片配对，再翻到揭晓页核对。"
    result["__speaker_note__"] = note.strip()
    return result
