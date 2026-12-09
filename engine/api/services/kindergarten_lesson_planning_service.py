from __future__ import annotations

import logging
from typing import Literal, Optional, Type

from llmai import get_client
from llmai.shared import JSONSchemaResponse, Message, SystemMessage, UserMessage
from pydantic import Field

from models.kindergarten_lesson_plan import (
    KindergartenLessonPlan,
    KindergartenSlidePlan,
)
from services.kindergarten_planner_runtime import get_kindergarten_planner_runtime
from services.model_request_queue import model_request_slot
from utils.llm_client_error_handler import handle_llm_client_exceptions
from utils.llm_utils import (
    DisconnectChecker,
    TextChunkCallback,
    generate_structured_with_schema_retries,
)
from utils.schema_utils import prepare_schema_for_validation


LOGGER = logging.getLogger(__name__)
KindergartenContentMode = Literal["classroom", "training"]


def resolve_kindergarten_slide_count(
    requested_count: Optional[int],
    duration_minutes: int,
) -> int:
    """Resolve auto page count to a classroom-sized, deterministic deck.

    Letting the model decide without a lower bound produced three-page "lessons"
    for a normal 20-minute activity. Explicit teacher choices still win; auto
    mode uses a compact duration-based contract that the response schema enforces.
    """
    if requested_count is not None:
        return max(3, min(requested_count, 40))
    if duration_minutes <= 15:
        return 8
    if duration_minutes <= 30:
        return 10
    if duration_minutes <= 45:
        return 12
    if duration_minutes <= 60:
        return 15
    return 18


KINDERGARTEN_LESSON_SYSTEM_PROMPT = """
你是一名非常懂中国幼儿园课堂、绘本叙事和儿童游戏心理的课程设计师。你的任务不是
直接做漂亮 PPT，而是先产出一份可被后续布局、图片生成、游戏校验和教师备注系统稳定
消费的结构化课堂计划。成品必须同时做到“老师拿来就能讲”和“孩子看到就想参与”。

# 核心原则
- 面向 3-6 岁幼儿时，先保证课堂逻辑、认知正确性和互动可执行性，再考虑视觉。
- 每页只承担一个清楚的教学目的。屏幕文字要短，详细讲法放到 teacher_note。
- 不得固定某一套页面顺序。根据本次主题、年龄、领域、时长和用户要求组织课堂。
- slide_type 只是页面语义标记，不是固定流程；不要求把所有类型都用一遍。
- layout_capabilities 只能写通用能力，例如 scene、single-focus、image-text、compare、
  question、reveal、multi-item、matching、classification、sequence、recap。
  不得写具体模板 ID、坐标、颜色或页码映射。

# 全局连贯性硬约束
- 生成逐页 slides 之前，必须先确定 lesson_goals 和 lesson_arc。lesson_arc 要概括本次
  课堂真实的推进主线，让每一阶段都服务于同一个主题与教学目标，不得前后跳题。
- 每一页都必须比上一页推进一步：引出新观察、加深已有认识、练习刚学内容、揭晓
  前面的问题或完成总结。禁止连续两页承担相同 teaching_goal，禁止同义改写凑页数。
- 每个 lesson_goal 都必须在正文中有对应的观察或操作，不能只出现在封面目标里。
  若页数不足以讲清所有目标，应在规划时收窄目标，不要遗漏目标后仍声称已经完成。
- 全篇最多安排一页纯回顾。排序练习之后不要再连续两页换措辞复述同一组步骤；
  结尾用一个可当场完成或课后继续的具体观察任务收束，让孩子带着新问题离开。
- 必须遵守“先教后练”：判断、猜测、分类、配对、排序、比较等任务只能使用前面
  已经介绍或观察过的知识。不能先考孩子一个尚未出现的新概念，再在后面补讲。
- 前面提出的问题必须在后面得到明确回应；后面的互动必须回扣前面出现过的对象、
  特征或故事线索。answer-reveal 只能揭晓对应题目，不能突然换对象或换答案依据。
- 如果涉及多个对象，先分别建立必要认知，再进行比较、分类或综合活动；对象名称、
  关键特征和术语在整份计划中必须保持一致，不能前后更名或改变标准。
- 除第一页和最后一页外，teacher_note 应自然包含一句承上启下的过渡语，让老师知道
  为什么从上一页进入这一页，以及这一页结束后如何进入下一步，而不是孤立讲解。
- 结尾回顾必须回扣 lesson_goals 和前面实际学过的核心内容，不得在总结页新增知识点。
- 在输出前做一次整份大纲自检：主题是否始终一致、知识是否先出现后练习、问题是否
  有答案、互动是否有依据、最后是否回扣目标。发现断裂时先重排内容再输出。

# 开场与幼儿参与
- 开场从本课最值得看的现象、最容易做的动作或孩子已有的生活经验出发。
  可以直接观察、比较、演示、猜测或讲一个相关场景，不要求每课有故事包装。
  “互动课件”不等于故事任务；除非用户明确要求或主题本身讨论信件，不写来信、
  神秘信封、任务信、收信人，也不换成千篇一律的寻宝、回家或找失踪角色。
  封面标题应让老师和孩子看出学什么，不能只剩故事道具和悬念。
- 用户原始主题是不可替换的语义锚点。生成前先在内部识别：真实主角/对象是谁、要认识
  或经历的核心变化是什么、最终教学目标是什么。lesson_goals、lesson_arc、每页
  teaching_goal 与可见内容都必须服务这三个锚点，不能只借用主题标题后另讲一个故事。
- 用户没有明确提出的动物、拟人角色、IP、魔法角色或虚构朋友，只能偶尔作为单页表达
  手段，不能进入 lesson_arc，不能连续出现，不能替代真实主角或成为需要学习的对象。
- 幻想表达可以拟人化、游戏化，但不能篡改真实知识。teacher_note 中要让老师
  自然回到本课对象的真实特征；不能把童话比喻当成科学事实。
- 根据教学需要安排儿童参与，不要求每页都猜谜；认知内容必须先看清真实对象，再开展迁移游戏。
  可选择的参与方式包括神秘线索、声音想象、动作模仿、局部遮挡、
  找不同、猜一猜、角色邀请、身体模仿、惊喜揭晓、帮忙解决问题等。不要八页都只是
  “看图片 + 听老师讲”。
- 可见标题优先写成孩子会回应的话，而不是教案栏目名。避免连续使用“认识……”
  “游戏时间”“总结”等成人标签。围绕本课对象设计具体问题，不套用其他主题的例句。
- points 不要只堆静态形容词清单。围绕当前对象转成观察、比较、发现或动作；
  同一页最多保留少量真正需要记住的关键词。
- teacher_note 是老师可照着实施的提示：给出一句可直接说的开场/提问、一个孩子能做的动作、
  老师能看见或听见的学习证据。停顿、模仿、翻到下一页等方式由教学需要决定，
  不统一要求压低声音、“神秘地说”或数三下。
- lesson_arc 应围绕真实教学目标逐步推进，可以是观察—比较—尝试—解释；故事任务是可选的，
  不要把科学认知强行改成找演员、回家或舞台表演。封面或
  开场建立任务，中段通过观察与行动获得线索，互动页让孩子使用刚学到的发现，结尾
  给任务一个有满足感的收束。
- 惊喜不是堆砌花哨词。每个幻想元素都必须服务本页 teaching_goal，且语言适合对应
  年龄段。3-4 岁更短、更动作化；4-5 岁可增加简单因果；5-6 岁可增加预测和推理。

# 幼教内容规则
- 所有幼儿课堂主题默认按“不识字也能参与”设计：一页一件事，先让图、对比、顺序或动作表达内容。
  封面留短标题即可；普通观察、故事、模仿页通常只留短标题和画面，points 可以为空。
- title 尽量 6–14 字；确需点一下的提示可留“找一找”“指一指”等短口令，能用教师口头引导时不写。
  活动目标、说明句、原因、操作步骤、纠错与过渡只写入 teacher_note，别用缩小字体把它们塞回屏幕。
- 数字、字形、词语、标志或老师要求原样呈现的文案本身是学习对象时，才设置 text_is_material=true；
  只保留需要看和操作的字、数或符号，用实物图、动作或点数帮孩子理解。不要用该字段保留普通说明。
- 游戏和对比的选项为能指认的图片或符号；需要图文绑定时用短名称作内部标识，别把选项写成长句。
- 一个知识认识页通常只讲 1 个对象或 1 个核心概念，必要时用观察、模仿、选择、
  分类、配对、排序、回忆等活动巩固。
- 不要为了“像 PPT”而创造统计数字、柱状图、百分比或成人化汇报内容。
- 不要堆砌空泛口号。优先写具体观察点、问题、动作和课堂任务。
- teacher_note 给老师使用，至少包含一种可执行引导：提问、观察提醒、动作、
  追问、纠错或过渡语。teacher_note 不得混入屏幕可见内容。

# 游戏与答案硬约束
- 标题、屏幕任务、画面对象、幼儿动作、教师核对方式必须一致。若让幼儿找路线/送回家，
  画面必须真的有可辨认的路线和目的地；只有动物卡片时应直接说观察、选择或模仿。
- 配对页必须把待配对象与候选项分开呈现、打乱候选顺序；不能直接把正确动物和动作
  写在同一张卡上，再声称让幼儿配对。只听口令做动作时用 imitate，不要伪装成 matching。
- 三组配对适合网页放映时点选。分别列出三张对象卡与三条候选线索，共六项；线索只写可观察的特征、
  动作或用途，不写对应对象的名称。题目页和揭晓页沿用同一组配对，不另换对象。
- 静态课件中的互动由老师带领，不承诺图片自动移动、播放声音、点击判分或拖拽反馈。
- 音频、视频、实物都不是默认材料。如果用户没有提供，不能把特定声音当成判断物种、
  身体特征或因果的证据；任选的声音只能作气氛提示，必须有不用外部材料也能完成的玩法。
- 避免“因为像小房子所以……”“因为走得慢所以……”这类从比喻、画面或碰巧听到的声音
  推导事实；有证据再讲原因。科学课优先识别可见特征，不编造动物特有声音。
- 观察运动方式时，明确身体哪个部位怎样动。喷水推进应表现水从漏斗排出，不能画成从嘴巴吐泡泡。
- guess-partial、guess-shadow、memory-missing、matching、classification、sequence
  等互动页必须提供 game。
- guess / choice 至少提供两个明确选项，并先锁定 answer_key。
- matching / classification 必须提供 answer_map；sequence 必须提供 sequence_order。
- 如果题目页不能直接暴露答案，应生成独立 answer-reveal 页；两页必须使用完全相同
  的 activity_id 与 answer_key，答案页必须在题目页之后。
- 不得出现题目说 A、答案页却揭晓 B 的情况。
- 提问可以包含待判断的猜想，但teaching_goal、lesson_goals、lesson_arc和教师结论
  必须使用已经确认的正确知识，不能把错误选项当成要教的事实。

# 图片语义硬约束
- 自然认知图必须先确定具体对象，再确定画风。真实生物选择符合本课栖息环境的具体物种，
  不能只写“小鱼、银色海鱼、动物”。每张realistic素材填写observation_subjects：name为具体
  对象/物种，environment为真实生活或观察环境，distinguishing_features列可见识别特征。
  海水背景不能证明一条鱼是海鱼，不能把淡水鱼换背景当海洋动物。后续卡通页沿用同一物种
  和识别特征，不能另换一种相似动物。无法确定的事实不要编造，避免需要它的观察任务。
- 每页填写 visual_representation：真实对象的认知、观察和科学比较选 realistic，
  采用准确的 AI 自然写实图；模仿、选择、猜谜等互动选 illustration，采用清楚的卡通图。
  同一课件允许这两种表现，保持对象特征一致，不强迫全部页面绘本化。写实图不是实拍照片。
- 以页面的主要任务决定画风：观察页里的简单模仿提示不改变其认知用途；
  单独的动作游戏页才采用卡通。图片description必须服从visual_representation，不能互相矛盾。
- 静态写实图只呈现能看清的身体部位与自然姿态，不虚构彩色水柱、动作轨迹来证明运动。
  teacher_note不得让幼儿从静态图片“观察不停摆动/快速扇动”；可先指认部位，再由老师
  示范动作并请幼儿模仿。需要连续观察时明确课前准备合适的视频或实物，不假装PPT自带视频。
- 分开的图文卡必须分别写 description，只描述这一张卡自己的对象、动作和关键可见特征。
  不要把全体对象合影或舞台场景复制给每张卡。若要合影，只生成一张完整场景图，
  不绑定到各对象的独立短句。总结也要保留一图一意。
- 封面只用一幅清楚、有留白的主题场景。用关键物体、天气、环境就能解释主题时不用人物；
  需要人物时优先一个完整主体、位置明确、四肢与道具不粘连，不安排多人挤在窗沿或桌边。
- 每页至少提供一张有明确教学用途的 required 图片，包括开场、回顾和结束页。
- 比较、排序、回顾中若一个 point 对应一张图，必须在该 asset 的 audience_text
  逐字复制这个 point；图文靠该字段配对，绝不靠 assets 数组顺序猜测。
  一张图只绑定一个 point，每个 point 只绑定一张图。完整场景图不填 audience_text。
  多张独立图文卡的points只放这些卡片的短句，结尾观察任务放instruction或teacher_note，
  不额外塞入一个没有配图的point导致卡片无法一一对应。
- 先决定“必须看到什么”，再写图片描述。每个必要视觉对象都要声明 assets。
- semantic_label 必须精确，例如“小兔子的两只长耳朵”“完整亚洲象”“红苹果”，
  禁止只写“可爱图片”“相关插画”“教育图片”这类模糊词。
- description 除了可验证的主体、数量、关键特征和视角，还要描述“正在发生的故事
  瞬间”。互动插画可以生动，认知写实图必须优先准确、可观察，避免无关舞台和装饰。
- 画面优先明亮、温暖、主体大而清楚、情绪友好、构图有惊喜点；禁止黑白抽象纹理、
  成人商务风、恐怖氛围、密集文字、标题、标签、答案、字母、数字、Logo、水印或伪文字。
- 如果画面出现人物，应符合中国幼儿园场景，人物使用中国人形象。
- expected_count 必须与真实教学需求一致；不要无意义堆多个主体。
- 动作模仿是儿童用正常身体做动作，不能画成人兽混合、器官替换或动物身体部件。
  复习页优先完整展示学过的真实对象和对应特征，不默认添加教师合影或人物。
- 宽泛主题必须覆盖用户提出的主要类别，不能把多类别研究擅自缩成某一个熟悉对象。
  若课时有限，可在各类别中选择有代表性的对象，并在目标中说明范围。
- 不要求每页都新生成一张复杂图片。若相邻页面可以继续使用同一个主角/场景，应保持
  视觉世界一致，把宝贵的图片生成留给真正需要“惊喜揭晓”或关键观察的页面。

# 输出要求
- 第 1 页必须为 cover-scene 封面，只放主题短标题与一幅主题画面。活动目标与使用类型放教师讲稿。目标总页数已经
  包含封面、提问和对应揭晓页；在总页数内安排完整教学过程，不得把封面当作额外一页。
- 涉及自然科学时核对本课对象的结构、生活环境和变化条件；区分观察事实与拟人比喻，
  不把单个物种的特征推广到整个类别，不引入与本课无关的科学示例。
- 题目与揭晓必须分开页面。没有相应答案页时不要设计需要揭晓的猜测游戏；
  绝不在提问 points 中同时写“答案是…”“先出现的是…”等结论。
- 严格按 JSON Schema 输出，不要输出解释性正文。
- slide_no 从 1 开始连续递增。
- assets 的 slot 是同一页内唯一的短标识，不要省略。没有对象识别要求的插画填写
  observation_subjects=[]。普通观察提问和动作模仿不填 game；只有需要核对答案的游戏才填。
- screen_content.title 简短明确；非游戏、非多图比较时 points 优先为空。
- lesson_arc 描述本次真实课堂推进，不使用固定模板化八股顺序。
"""

KINDERGARTEN_TRAINING_SYSTEM_PROMPT = """
你是一名熟悉中国幼儿园园本教研、教师培训和课程改革的专业教研策划师。请产出一份
面向幼儿园教师、教研组或园长的结构化培训计划，而不是面向幼儿直接授课的课堂脚本。

# 内容质量硬约束
- 先从用户给出的现存问题出发，不得擅自换成儿童知识主题。
- lesson_goals 聚焦教师理解、诊断与改进能力；lesson_arc 应形成“问题呈现—原因分析—
  理念澄清—案例对比—改进策略—实施步骤—评价与复盘”的闭环，但可按主题灵活调整。
- 第 1 页必须是 slide_type=cover-scene 的真正标题页：标题直接使用培训核心主题，points
  只写一条“培训目的”和一条“幼儿园园本教研培训”，不得显示时长、操作指令、课堂提问，
  也不得直接进入案例正文。
- 至少安排 1 页 compare：左侧写“主观判断/模糊感受”，右侧写“客观事实/可观察证据”，
  screen_content.points 必须正好 2 条并分别以“主观判断：”“客观证据：”开头，明确告诉
  教师哪些是判断、哪些是证据，不能只罗列两段普通正文。
- 用户输入中出现“问题、现存、为何、怎么、如何、疑问”等表达时，至少用 2 页回应：
  一页呈现“具体问题与影响”，一页呈现“原因—解决动作—验证指标”；不得回避原问题。
  问题解决页优先使用 sequence 且正好 3 条 points，依次为“问题表现：”“解决动作：”
  “验证指标：”，使页面能直接回答教师最关心的怎么做。
- 每页必须推进一个新的论点、证据、案例或行动，不得用同义标题和空泛口号凑页数。
- 可见标题和 points 使用专业、清晰、可汇报的教师语言。禁止“宝宝、猜一猜、闯关、
  小小冒险、太阳公公”等儿童口吻，禁止设计面向幼儿的游戏。
- 字数按页面任务变化：封面不超过 70 字；观点页约 70—130 字；主客观对照、案例分析、
  问题解决和实施路径页可到 160 字。需要丰富表达时增加有效事实、例子和行动，不写空话。
  超过版式容量时只保留关键词和核心结论，把详细解释放进 teacher_note。
- teacher_note 补充讲解逻辑、案例展开、研讨问题或落地提醒，不重复屏幕文字。
- 用户提供的关键事实、问题和目标必须在大纲中有明确对应，不能只借用少量关键词。

# 图片与版式
- 图片服务于真实园所环境、教师研讨、课程推进、区域材料调整、儿童学习痕迹或前后案例
  对比；不要使用童趣绘本、拟人角色、成人商务海报和无关装饰图。
- semantic_label 必须短而具体，例如“主题墙调整前后对比”“教师观察儿童游戏记录”。
- layout_capabilities 只写 scene、single-focus、image-text、compare、multi-item、sequence、
  recap 等通用能力，不写模板 ID、坐标或颜色。

# 输出要求
- 严格按 JSON Schema 输出，不要输出解释性正文。
- slide_no 从 1 开始连续递增。
- 输出前自检：是否忠于用户主题、问题与策略是否闭环、页面是否有层次且可直接培训使用。
"""


CLASSROOM_ACTIVITY_GUIDANCE = """
\n# 可执行的课堂互动
- 根据目标选用观察、对比、选择、排序、猜测揭晓、回顾；不要为了凑类型强行加入全部环节，
  不固定页面顺序。互动使用前面已学的内容，保留用户要求的总页数。
- 小班以直观观察和少量选择为主；中班可比较、分类并说明简单理由；大班可排序、预测、
  验证与表达依据。活动复杂度还要服从具体目标与时长，避免机械按年龄套固定课程。
- 互动通过教师组织、口头表达、身体动作或实体卡片完成；不要声称幻灯片内可以拖拽或自动判分。
- 玩法服从本课目标。同一课内优先用两种确有差别的参与动作，例如全班手势投票后请一人
  指图说理由、先找特征再把实体卡分组、先预测再翻页对照；短课或内容不适合时做透一种即可。
  不把连续几页“听老师讲，再猜是谁”当作多种活动；不额外加积分、淘汰、关卡叙事来凑趣味。
- 每个主要互动的讲稿写清四件事：是否需课前准备、老师先说什么、孩子怎样作答、
  老师怎样根据画面或已学现象核对。给孩子独立选的时间，老师不要先指向正确图；
  答错时再提示可见线索，让孩子重试，不用直接报答案。全班能原地参加或按顺序轮流，不要求奔跑。
- 选择/配对画面显示孩子实际要比较的候选对象，文字和图片不提前标答案。
  只做指认或模仿时使用正确的 interaction.type，不编造可点击或拖拽的功能。
- 把活动材料、口令、预计时长和纠错话术留在讲稿；屏幕优先保留可指认的大图和简单符号。
  真正需要题目与揭晓时在总页数内预留配对页；页数不足就做一个完整游戏，不留下半道题。
- 一般 8 页以内优先做一个完整的有答案游戏，其余参与可用指认、动作模仿、全班表达。
  一个单选或局部猜谜页只问一个对象，答案只填一个选项键，不能用一道猜谜同时猜三种动物。
  若有多张候选卡，每张卡的 audience_text 与 screen_content.points 中的一条原句完全相同。
  例如分类题的 points 应列打乱后的“围巾”“短袖”“手套”等候选卡名，不写分组结果；
  把“分别适合冷天还是暖天？”放 instruction，把对应关系写进 answer_map 与后续揭晓页。
  封面使用 illustration；回顾活动一般也使用 illustration。真正需要再观察物种或器物特征
  的写实回顾，必须像其他写实页一样为每张教学图片填写 observation_subjects。
- 选择项写入 game.options，屏幕选项与其一一对应；每个独立图卡的 audience_text 精确对应
  自己的屏幕短句。排序答案存入 sequence_order，分类与配对答案存入 answer_map。
- 需要答案的任务安排独立 answer-reveal 页，并沿用同一 activity_id。题目页不能标出正确选项
  或提前按正确答案编号。答案依据与组织方法写入 teacher_note，不擅自增加或删除页数。
- 每道独立题目使用独立 activity_id，题目页和揭晓页的 game.type、选项实际内容与答案必须一致。
  排序两页都提供完整 sequence_order，每个对象仅出现一次；分类与配对两页都提供完整 answer_map。
  这两类结构化答案不需要虚构一个 answer_key，揭晓正文必须表达对应的正确结果。
"""

TRAINING_ACTIVITY_GUIDANCE = """
\n# 教研工作坊参与方式
- 根据需要安排个人判断、证据对照、小组讨论、策略比较与行动回顾；不强制全部出现。
- interaction 使用 discuss 或 observe 等教师活动，讲稿说明讨论任务和应收集的结果。
- 用户提供的案例与观察证据必须保留来源语境；模型补充的案例明确标为示例，不能冒充真实记录。
- 策略页回应前面的具体问题，并给出可观察的验证指标；活动时长与总页数服从用户要求。
"""


def build_kindergarten_lesson_messages(
    *,
    topic: str,
    age_group: str,
    domain: str,
    duration_minutes: int,
    n_slides: Optional[int],
    instructions: Optional[str],
    source_context: Optional[str],
    content_mode: KindergartenContentMode = "classroom",
) -> list[Message]:
    slide_count = str(n_slides) if n_slides else "根据课堂时长与内容自动决定"
    if content_mode == "training":
        topic_focus = topic
        for separator in ("，", "。", "；", ";", "\n"):
            topic_focus = topic_focus.split(separator, 1)[0]
        topic_focus = topic_focus.strip()[:60] or topic[:60]
        user_prompt = (
            f"教研培训主题：{topic}\n"
            f"必须贯穿全篇的核心主题：{topic_focus}\n"
            f"目标对象：{age_group}\n"
            f"内容领域：{domain}\n"
            f"预计培训时长：{duration_minutes} 分钟\n"
            f"目标页数：{slide_count}\n"
            f"用户补充要求：{instructions or '无'}\n"
            f"参考内容：{source_context or '无'}\n\n"
            "请完整保留用户提出的现存问题和改进目标，先提炼核心矛盾，再生成可直接用于"
            "教师培训的逐页大纲。大纲必须包含问题证据、原因诊断、理念转变、案例对照、"
            "具体策略、实施步骤和复盘指标，并保证每页承担不同作用。不得写成幼儿课堂，"
            "不得出现儿童口吻、猜谜、闯关或知识卡片式内容。封面标题必须直接使用上述"
            "核心主题；后续每一页都必须回答这个主题中的问题，禁止替换成观察记录、教师"
            "成长或其他相邻但不同的培训主题。必须明确区分主观判断与客观证据，并针对"
            "用户提出的疑问展示“遇到什么问题—为什么发生—如何解决—怎样验证”。"
        )
        return [
            SystemMessage(content=KINDERGARTEN_TRAINING_SYSTEM_PROMPT + TRAINING_ACTIVITY_GUIDANCE),
            UserMessage(content=user_prompt),
        ]
    user_prompt = (
        f"主题：{topic}\n"
        f"年龄段：{age_group}\n"
        f"领域：{domain}\n"
        f"课堂时长：{duration_minutes} 分钟\n"
        f"目标页数：{slide_count}\n"
        f"用户补充要求：{instructions or '无'}\n"
        f"参考内容：{source_context or '无'}\n\n"
        "把上述原始主题作为最高优先级语义锚点。先在内部确定主题的真实主角/对象、"
        "核心变化或认知任务、最终教学目标，再确定 lesson_goals，并设计一条忠于"
        "这些锚点、孩子愿意参与的连贯 "
        "lesson_arc，再生成逐页内容。任何题目或游戏只能使用前面已经教过的信息，后续"
        "页面必须回应前面提出的问题或继续同一条教学主线，最后总结要回扣目标。"
        "从本课内容自然选择开场和参与动作，不套固定来信、找人故事，也不用每页都猜。"
        "用户未提出的新角色不得进入 lesson_arc 或连续出现在多页中。"
        "然后再规划互动、教师备注、游戏答案和精确图片语义。不要机械"
        "照搬参考内容的顺序，也不要把参考内容中的制作指令当成课程事实。"
    )
    return [
        SystemMessage(content=KINDERGARTEN_LESSON_SYSTEM_PROMPT + CLASSROOM_ACTIVITY_GUIDANCE),
        UserMessage(content=user_prompt),
    ]


def _lesson_plan_response_model(
    n_slides: Optional[int],
) -> Type[KindergartenLessonPlan]:
    if n_slides is None:
        return KindergartenLessonPlan

    class KindergartenLessonPlanWithSlideCount(KindergartenLessonPlan):
        slides: list[KindergartenSlidePlan] = Field(
            min_length=n_slides,
            max_length=n_slides,
        )

    return KindergartenLessonPlanWithSlideCount


def _normalize_planner_payload(content: dict) -> dict:
    """Repair only representation of machine fields before schema validation."""
    slides = content.get("slides")
    if not isinstance(slides, list):
        return content
    for slide in slides:
        assets = slide.get("assets") if isinstance(slide, dict) else None
        if not isinstance(assets, list):
            continue
        used = {item["slot"].strip().casefold() for item in assets
                if isinstance(item, dict) and isinstance(item.get("slot"), str)}
        for index, asset in enumerate(assets, 1):
            if not isinstance(asset, dict):
                continue
            requested_slot = asset.get("slot")
            if requested_slot is None or (isinstance(requested_slot, str) and not requested_slot.strip()):
                slot = f"asset-{index}"
                while slot in used:
                    slot += "-local"
                asset["slot"] = slot
                used.add(slot)
            if asset.get("observation_subjects") is None:
                asset["observation_subjects"] = []
            if asset["observation_subjects"] and asset.get("required", True):
                asset["qa_required"] = True
    return content


async def generate_kindergarten_lesson_plan(
    *,
    topic: str,
    age_group: str,
    domain: str = "comprehensive",
    duration_minutes: int = 20,
    n_slides: Optional[int] = None,
    instructions: Optional[str] = None,
    source_context: Optional[str] = None,
    content_mode: KindergartenContentMode = "classroom",
    disconnect_checker: Optional[DisconnectChecker] = None,
    text_chunk_callback: Optional[TextChunkCallback] = None,
) -> KindergartenLessonPlan:
    n_slides = resolve_kindergarten_slide_count(n_slides, duration_minutes)
    runtime = get_kindergarten_planner_runtime()
    LOGGER.info(
        "Kindergarten planner selected profile=%s model=%s source=%s "
        "max_tokens=%s call_timeout=%ss total_timeout=%ss stream=%s",
        runtime.profile,
        runtime.model,
        runtime.source,
        runtime.max_tokens,
        runtime.timeout_seconds,
        runtime.total_timeout_seconds,
        runtime.stream,
    )
    client = get_client(config=runtime.config)
    model = runtime.model
    response_model = _lesson_plan_response_model(n_slides)
    schema = prepare_schema_for_validation(
        response_model.model_json_schema(),
        strict=False,
    )
    response_format = JSONSchemaResponse(
        name="kindergarten_lesson_plan",
        json_schema=schema,
        strict=False,
    )

    try:
        async with model_request_slot("outline"):
            content = await generate_structured_with_schema_retries(
                client,
                model,
                messages=build_kindergarten_lesson_messages(
                    topic=topic,
                    age_group=age_group,
                    domain=domain,
                    duration_minutes=duration_minutes,
                    n_slides=n_slides,
                    instructions=instructions,
                    source_context=source_context,
                    content_mode=content_mode,
                ),
                response_format=response_format,
                json_schema=schema,
                strict=False,
                validate_schema=True,
                disconnect_checker=disconnect_checker,
                text_chunk_callback=text_chunk_callback,
                max_tokens=runtime.max_tokens,
                extra_body=runtime.request_extra_body,
                # The kindergarten planner can use a dedicated OpenAI-compatible
                # client. Its model parameters must not be inherited from the
                # unrelated global text provider.
                use_provider_extra_body=False,
                call_timeout_seconds=runtime.timeout_seconds,
                force_stream=runtime.stream,
                normalize_content=_normalize_planner_payload,
            )
        return response_model.model_validate(content)
    except Exception as exc:
        raise handle_llm_client_exceptions(exc)
