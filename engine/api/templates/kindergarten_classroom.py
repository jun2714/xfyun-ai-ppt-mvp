"""Code-owned preschool compositions; never derived from business slide packs.

Each editable field has a stable teaching role. The content mapper binds by that
role, not by traversal order or which empty text box happens to fit next.
"""
from templates.ai_visual_default import _component, _text, PLACEHOLDER_IMAGE

CLASSROOM_TEMPLATE_ID = "kindergarten-classroom"
CLASSROOM_LAYOUT_PREFIX = "classroom_"


def _label(name, x, y, width, height, size=32, *, color="#203C35"):
    text = _text(name, width, height, size, 160, color=color, align="left")
    text["position"] = {"x": x, "y": y}
    text["font"]["line_height"] = 1.25
    if name == "cue":
        text["min_length"] = 0
    return text


def _picture(name, x, y, width, height):
    return {
        "type": "image", "position": {"x": x, "y": y},
        "size": {"width": width, "height": height},
        "data": PLACEHOLDER_IMAGE, "fit": "contain", "name": name,
        "decorative": False, "is_icon": False, "asset_role": "framed-image",
        "asset_mode": "composite-image", "required": True,
    }


def _base():
    return [_component("paper", "温暖奶油白的全屏课堂背景画布", [{
        "type": "vector", "shape": "polygon", "closed": True,
        "points": [{"x": 0, "y": 0}, {"x": 1280, "y": 0},
                   {"x": 1280, "y": 720}, {"x": 0, "y": 720}],
        "fill": {"color": "#FFF9EF", "opacity": 1},
    }]), _component("heading", "唯一的课堂标题，不得放入正文或步骤", [
        _label("title", 48, 24, 1184, 132, 48),
    ]), _component("invitation", "儿童操作短句；详细操作只进教师备注", [
        _label("cue", 48, 632, 1184, 72, 32, color="#79512D"),
    ])]


def classroom_layouts():
    # Artwork never carries copy: the native opaque panel and text render last.
    background = _picture("visual", 0, 0, 1280, 720)
    background.update(fit="cover", asset_role="background",
                      asset_mode="direct-background", text_safe_area="right")
    title = _label("title", 592, 104, 592, 264, 64)
    purpose = _label("text", 592, 390, 592, 172, 32, color="#51636F")
    purpose["font"]["bold"] = False
    context_label = _label("text", 592, 586, 592, 56, 32, color="#79512D")
    # Bindable for old reviewed outlines, blank by default for child projection.
    purpose["min_length"] = context_label["min_length"] = 0
    layouts = [{
        "id": "classroom_cover",
        "description": "主题 AI 无字背景；右侧原生白色标题面板，标题与简短导语可编辑。",
        "components": [
            _component("paper", "背景未就绪时的封面底色", [{
                "type": "vector", "shape": "polygon", "closed": True,
                "points": [{"x": 0, "y": 0}, {"x": 1280, "y": 0},
                           {"x": 1280, "y": 720}, {"x": 0, "y": 720}],
                "fill": {"color": "#FFF9EF", "opacity": 1},
            }]),
            _component("scene", "完整主题背景，无文字，主体集中左侧", [background]),
            _component("cover_panel", "遮挡背景以保障文字清晰的原生面板", [{
                "type": "vector", "shape": "polygon", "closed": True,
                "points": [{"x": 544, "y": 48}, {"x": 1232, "y": 48},
                           {"x": 1232, "y": 672}, {"x": 544, "y": 672}],
                "fill": {"color": "#FFFFFF", "opacity": 1},
            }]),
            _component("heading", "原样保留已确认主题的可编辑标题", [title]),
            _component("point_0", "简短目标导语；完整目标保留在教师备注", [purpose]),
            _component("point_1", "封面标明课堂或教研的使用类型", [context_label]),
        ],
    }]
    # No empty repeating cards. Geometry is sized for the actual number of points.
    for count in range(7):
        for side in ("left", "right"):
            components = _base()
            image_x, text_x = (48, 860) if side == "left" else (480, 48)
            image_width = 772 if count else 1184
            if not count:
                image_x = 48
            components.append(_component("scene", "突出本页教学主体的完整绘本场景", [
                _picture("visual", image_x, 174, image_width, 430),
            ]))
            height = 420 / max(count, 1)
            for index in range(count):
                components.append(_component(f"point_{index}", "保持原文与顺序的独立屏幕短句", [
                    _label("text", text_x, 174 + index * height, 372, height - 8),
                ]))
            layouts.append({
                "id": f"classroom_scene_{side}_{count}",
                "description": f"绘本大场景与{count}条独立观察/动作短句，图片占主要空间。",
                "components": components,
            })
    for count in (2, 3, 4):
        components = _base()
        width = (1184 - 28 * (count - 1)) / count
        for index in range(count):
            x = 48 + index * (width + 28)
            components.append(_component(f"card_{index}", "图片与原文成对绑定的教学卡", [
                _picture("visual", x, 170, width, 296),
                _label("text", x, 482, width, 132),
            ]))
        layouts.append({
            "id": f"classroom_cards_{count}",
            "description": f"{count}个明确图文绑定的比较、顺序或回顾单元；无空标题栏。",
            "components": components,
        })
    return layouts


def build_classroom_template():
    from models.sql.template_v2 import TemplateV2
    from templates.v2.models.layouts import SlideLayouts

    layouts = SlideLayouts.model_validate({"layouts": classroom_layouts()}).model_dump(
        mode="json", by_alias=True, exclude_none=True,
    )
    return TemplateV2(
        id=CLASSROOM_TEMPLATE_ID, name="幼教课堂 · 绘本与观察",
        description="适合科学观察、绘本讲述与生活活动；大场景、观察短句及成对图卡，教师讲稿独立保留。",
        layouts=layouts, is_default=True,
        assets={"template_id": CLASSROOM_TEMPLATE_ID, "images": [], "fonts": {},
                "thumbnail": "/static/templates/kindergarten-classroom.svg",
                "template_metadata": {"audiences": ["child"], "allow_charts": False,
                                      "auto_match": True, "quality_status": "candidate"}},
    )
