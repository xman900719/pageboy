"""学校试卷题号规范化与知识点 Top-3 自动关联。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from . import school_paper_llm as llm
from .school_paper_llm import VisionParserUnavailableError, load_vision_config

logger = logging.getLogger(__name__)

_CORE_SUBJECTS = {"math", "chinese", "english", "physics"}

_SUBJECT_CN = {
    "math": "数学",
    "chinese": "语文",
    "english": "英语",
    "physics": "物理",
    "ethics": "道法",
}

_ETHICS_CANDIDATES: tuple[dict[str, str], ...] = (
    {"knowledge_id": "ethics.general", "title": "道法综合主题", "reason": "道德与法治主观分析通用复盘主题"},
    {"knowledge_id": "ethics.law_citizenship", "title": "法治与公民权利义务", "reason": "涉及宪法、未成年人保护、依法治国与社会规则"},
    {"knowledge_id": "ethics.national_values", "title": "家国情怀与核心价值观", "reason": "涉及国情国策、文化自信与个人社会责任"},
)


_SUBJECT_KEYWORD_HINTS: dict[str, dict[str, tuple[str, ...]]] = {
    "math": {
        "math_cand.num.rational": ("有理数", "相反数", "绝对值", "数轴", "科学记数法", "倒数", "近似数", "乘方"),
        "math_cand.num.real": ("实数", "无理数", "平方根", "算术平方根", "立方根", "估算"),
        "math_cand.alg.poly": ("整式", "单项式", "多项式", "同类项", "幂的运算", "乘法公式", "完全平方", "平方差"),
        "math_cand.alg.factor": ("因式分解", "提公因式", "十字相乘"),
        "math_cand.alg.frac": ("分式", "约分", "通分", "分式化简", "无意义", "值为零", "值为0"),
        "math_cand.alg.quadratic_radical": ("二次根式", "√", "最简二次根式", "分母有理化", "化简求值"),
        "math_cand.eq.linear": ("一元一次方程", "去分母", "移项"),
        "math_cand.eq.linear_system": ("二元一次方程", "方程组", "消元", "代入消元", "加减消元"),
        "math_cand.eq.quadratic": ("一元二次方程", "求根", "配方法", "判别式", "韦达", "根的判别", "增长率", "x²"),
        "math_cand.eq.fractional": ("分式方程", "增根", "工程问题", "行程问题"),
        "math_cand.ineq.linear": ("不等式", "不等式组", "解集", "最大整数", "至少", "不超过"),
        "math_cand.func.basic": ("自变量", "取值范围", "函数图象", "函数图像"),
        "math_cand.func.linear": ("一次函数", "正比例函数", "y=kx", "斜率", "截距", "交点坐标"),
        "math_cand.func.inverse": ("反比例", "k/x", "双曲线"),
        "math_cand.func.quadratic": ("二次函数", "抛物线", "顶点", "对称轴", "y=ax", "开口", "最大值", "最小值"),
        "math_cand.geo.lines_angles": ("补角", "余角", "对顶角", "平行线", "同位角", "内错角", "尺规作图"),
        "math_cand.geo.triangle_basic": ("三角形", "内角和", "外角", "三边关系", "中线", "角平分线"),
        "math_cand.geo.isosceles_triangle": ("等腰三角形", "等边三角形", "三线合一", "顶角", "底角"),
        "math_cand.geo.pythagoras": ("勾股", "直角三角形", "斜边", "c²=a²+b²"),
        "math_cand.geo.congruent_triangles": ("全等", "SAS", "ASA", "AAS", "SSS", "HL", "全等三角形"),
        "math_cand.geo.quadrilateral_basic": ("多边形", "平行四边形", "内角和公式", "对角线"),
        "math_cand.geo.special_parallelogram": ("矩形", "菱形", "正方形", "中点四边形"),
        "math_cand.geo.circle_basic": ("垂径定理", "圆心角", "圆周角", "外接圆", "内切圆"),
        "math_cand.geo.circle_tangent": ("切线", "相切", "切线长", "切点"),
        "math_cand.geo.arc_sector": ("弧长", "扇形", "圆锥", "阴影面积", "侧面积"),
        "math_cand.geo.proof_logic": ("逆命题", "反证法", "真命题", "假命题", "几何证明"),
        "math_cand.geo.transform_symmetry": ("轴对称", "中心对称", "平移", "旋转", "折叠", "对称图形"),
        "math_cand.geo.similarity": ("相似", "位似", "比例线段", "黄金分割"),
        "math_cand.geo.trigonometry": ("sin", "cos", "tan", "锐角三角函数", "仰角", "俯角", "坡度", "解直角三角形"),
        "math_cand.geo.projection_views": ("三视图", "主视图", "左视图", "俯视图", "展开图", "正方体"),
        "math_cand.geo.coordinates": ("平面直角坐标系", "坐标系", "象限", "点坐标", "坐标变换"),
        "math_cand.stat.sampling_collection": ("抽样", "普查", "总体", "样本", "扇形图", "条形图", "频数分布"),
        "math_cand.stat.central_dispersion": ("平均数", "中位数", "众数", "方差", "极差", "稳定性"),
        "math_cand.prob.probability": ("概率", "随机事件", "必然事件", "树状图", "列表法", "摸球", "卡片"),
        "math_cand.prac.project_modeling": ("综合与实践", "实际应用", "建模", "方案设计", "最省", "利润"),
        "math_cand.prac.exploration_new_definition": ("新定义", "关联点", "规律探究", "代数综合", "几何综合", "压轴"),
    },
    "chinese": {
        "chinese_cand.base.phonetics": ("注音", "读音", "字音", "多音字", "声调"),
        "chinese_cand.base.character_orthography": ("错别字", "字形", "笔顺", "书写", "正字"),
        "chinese_cand.base.idiom_vocabulary": ("成语", "词语", "近义词", "词义", "熟语"),
        "chinese_cand.base.syntax_revision": ("病句", "语病", "修改", "语序", "衔接", "排序"),
        "chinese_cand.base.punctuation": ("标点", "顿号", "分号", "引号", "破折号"),
        "chinese_cand.base.culture_calligraphy": ("文化常识", "书法", "对联", "节气", "礼仪"),
        "chinese_cand.base.contextual_expression": ("语境", "补写", "拟写", "标语", "情境表达"),
        "chinese_cand.poetry.dictation": ("默写", "古诗文默写", "理解性默写", "填空"),
        "chinese_cand.poetry.appreciation": ("古诗", "诗词", "赏析", "意象", "炼字", "绝句"),
        "chinese_cand.prose.classical_vocab": ("实词", "虚词", "一词多义", "通假字", "古今异义", "加点"),
        "chinese_cand.prose.classical_syntax_trans": ("文言文", "翻译", "断句", "句式", "倒装"),
        "chinese_cand.prose.classical_comprehension": ("文言", "人物形象", "道理", "对比阅读"),
        "chinese_cand.reading.informative_skills": ("说明文", "信息提取", "说明方法", "说明顺序", "举例子", "列数字"),
        "chinese_cand.reading.multimodal_non_continuous": ("非连续性", "材料一", "材料二", "图表", "多则材料"),
        "chinese_cand.reading.narrative_plot_character": ("记叙文", "小说", "散文", "情节", "环境描写", "心理描写"),
        "chinese_cand.reading.narrative_language_theme": ("修辞", "赏析句子", "比喻", "拟人", "主旨", "标题含义"),
        "chinese_cand.reading.argument_claims_evidence": ("议论文", "论点", "中心论点", "论据", "事实论据"),
        "chinese_cand.reading.argument_methods_structure": ("论证方法", "论证思路", "举例论证", "道理论证", "对比论证"),
        "chinese_cand.reading.classic_whole_book": ("名著", "朝花夕拾", "西游记", "红星照耀中国", "水浒传", "骆驼祥子"),
        "chinese_cand.writing.composition_narrative": ("大作文", "记叙文写作", "半命题", "命题作文", "600字"),
        "chinese_cand.writing.critical_micro_writing": ("微写作", "小作文", "推荐语", "评论", "通知"),
    },
    "english": {
        "english_cand.vocab.formation": ("构词", "前缀", "后缀", "派生", "词性转换"),
        "english_cand.vocab.collocation_context": ("完形", "固定搭配", "短语", "语境选词", "词义辨析"),
        "english_cand.noun.number_case": ("名词", "复数", "不可数", "所有格"),
        "english_cand.pronoun.types": ("代词", "人称代词", "物主代词", "反身代词", "不定代词"),
        "english_cand.preposition.usage": ("介词", "in", "on", "at", "with", "for", "by"),
        "english_cand.article.rules": ("冠词", "a/an", "零冠词"),
        "english_cand.adj_adv.comparison": ("形容词", "副词", "比较级", "最高级"),
        "english_cand.numeral.rules": ("数词", "基数词", "序数词", "hundred", "million"),
        "english_cand.tense.present_past": ("一般现在时", "一般过去时", "三单", "did", "was", "were"),
        "english_cand.tense.future_continuous": ("将来时", "进行时", "will", "be going to", "was doing"),
        "english_cand.tense.present_perfect": ("现在完成时", "have done", "has been", "since"),
        "english_cand.voice.passive": ("被动语态", "be done", "was built", "is made"),
        "english_cand.modal.verbs": ("情态动词", "can", "must", "may", "should", "might"),
        "english_cand.non_finite.verbs": ("非谓语", "不定式", "动名词", "doing", "to do"),
        "english_cand.clause.simple_sentences": ("感叹句", "祈使句", "反意疑问句", "there be", "疑问词"),
        "english_cand.syntax.compound_conjunction": ("连词", "and", "but", "or", "并列句"),
        "english_cand.syntax.object_clause": ("宾语从句", "陈述语序", "whether"),
        "english_cand.syntax.adverbial_clause": ("状语从句", "when", "because", "although", "until"),
        "english_cand.syntax.attributive_clause": ("定语从句", "which", "who", "whose", "关系代词"),
        "english_cand.listening_speaking": ("听力", "情景交际", "口语", "听后记录", "转述"),
        "english_cand.reading.facts_inference": ("阅读理解", "细节理解", "推理判断", "词义猜测", "主旨大意"),
        "english_cand.reading.task_based": ("阅读表达", "任务型阅读", "回答问题", "还原句子", "七选五", "五选五"),
        "english_cand.writing.composition": ("书面表达", "文段表达", "作文", "书信", "演讲稿"),
    },
    "physics": {
        "physics_cand.matter.thermal_state": ("物态变化", "熔化", "凝固", "汽化", "液化", "升华", "凝华", "温度计", "沸腾"),
        "physics_cand.matter.density_prop": ("密度", "质量", "天平", "量筒", "ρ=m/V"),
        "physics_cand.matter.micro_structure": ("分子", "扩散", "原子", "热运动", "分子间作用力"),
        "physics_cand.motion.speed": ("机械运动", "参照物", "速度", "v=s/t", "平均速度", "刻度尺"),
        "physics_cand.force.basics": ("力的作用效果", "弹力", "弹簧测力计", "力的示意图"),
        "physics_cand.force.gravity_friction": ("重力", "G=mg", "摩擦力", "静摩擦", "滑动摩擦"),
        "physics_cand.force.newton_balance": ("牛顿第一定律", "惯性", "二力平衡", "受力分析", "合力"),
        "physics_cand.force.pressure_fluid": ("压强", "p=F/S", "液体压强", "p=ρgh", "连通器", "大气压", "流体压强"),
        "physics_cand.force.buoyancy": ("浮力", "阿基米德", "漂浮", "悬浮", "下沉", "F浮"),
        "physics_cand.force.simple_machine": ("杠杆", "滑轮", "滑轮组", "动滑轮", "定滑轮", "机械效率", "杠杆平衡"),
        "physics_cand.sound": ("声现象", "音调", "响度", "音色", "声速", "噪声", "超声波"),
        "physics_cand.light.propagate_reflect": ("光的直线传播", "光的反射", "平面镜成像", "小孔成像", "虚像"),
        "physics_cand.light.refract_dispersion": ("光的折射", "色散", "三棱镜", "红绿蓝"),
        "physics_cand.light.lens_application": ("凸透镜", "凹透镜", "成像规律", "照相机", "投影仪", "放大镜", "近视"),
        "physics_cand.elec.charge_field": ("电荷", "摩擦起电", "导体", "绝缘体", "验电器"),
        "physics_cand.elec.electromagnetism": ("磁场", "磁感线", "安培定则", "电磁铁", "电动机", "发电机", "电磁感应"),
        "physics_cand.energy.transfer_concept": ("能量转化", "能源", "可再生", "不可再生", "核能", "太阳能"),
        "physics_cand.energy.work_power_eff": ("功率", "W=Fs", "P=W/t", "有用功", "总功"),
        "physics_cand.energy.mech_energy_conserv": ("动能", "重力势能", "弹性势能", "机械能", "机械能守恒"),
        "physics_cand.energy.internal_heat": ("内能", "热传递", "做功改变内能", "比热容", "Q=cmΔt", "热值"),
        "physics_cand.energy.heat_engine": ("热机", "四冲程", "内燃机", "热机效率", "做功冲程"),
        "physics_cand.energy.circuit_rules": ("串联", "并联", "电路图", "电流表", "电压表", "电流规律", "电压规律"),
        "physics_cand.energy.ohm_law": ("欧姆定律", "电阻", "滑动变阻器", "I=U/R", "伏安法"),
        "physics_cand.energy.electric_power_joule": ("电功", "电功率", "P=UI", "焦耳定律", "Q=I²Rt", "电能表", "额定功率"),
        "physics_cand.energy.safety_and_conservation": ("家庭电路", "安全用电", "测电笔", "保险丝", "空气开关", "触电"),
        "physics_cand.exp.measuring_skills": ("读数", "示数", "测密度", "伏安法测电阻", "量程", "分度值"),
        "physics_cand.exp.inquiry_methods": ("探究", "控制变量", "转换法", "实验结论", "误差分析", "实验设计"),
        "physics_cand.interdisciplinary.life_engineer": ("科普阅读", "生活物理", "跨学科实践", "航天", "高铁"),
        "physics_cand.interdisciplinary.society_development": ("环境保护", "低碳", "新能源", "社会发展"),
    },
}


_LEGACY_KEYWORD_ANCHORS: dict[str, tuple[str, ...]] = {
    "二次方程": ("一元二次", "求根", "配方法", "判别式", "韦达", "x²"),
    "二次函数": ("抛物线", "顶点", "对称轴", "y=ax", "开口"),
    "反比例函数": ("反比例", "k/x", "双曲线"),
    "全等": ("△", "平分线", "垂直", "证明", "全等", "相似"),
    "三角": ("△", "三角形", "勾股", "斜边", "∠"),
    "几何": ("坐标系", "直线", "线段", "面积", "对称", "旋转", "圆"),
    "概率": ("卡片", "随机", "概率", "统计", "平均"),
    "算术": ("计算", "实数", "绝对值", "根式", "增长率", "不等式"),
    "方程": ("求解", "列方程", "应用题"),
}


def normalize_question_label(raw: str) -> str:
    """将常见题号规范化为统一格式（如 '1' / '1.' -> '第1题'）。"""
    text = re.sub(r"\s+", "", str(raw or "")).strip("．.、:：")
    if not text:
        return "未命名题"
    m_num = re.fullmatch(r"第?(\d{1,3})题?", text)
    if m_num:
        return f"第{int(m_num.group(1))}题"
    m_sub = re.fullmatch(r"第?(\d{1,3})题?([\(（][^\)）]+[\)）])", text)
    if m_sub:
        sub = m_sub.group(2).replace("（", "(").replace("）", ")")
        return f"第{int(m_sub.group(1))}题{sub}"
    return text[:160]


def canonicalize_question_label(raw: str) -> str:
    """将题号规范化为判重与存储统一的 `<学科>·<题号>` 或 `<题号>` 形式（如 '数学·第1题' -> '数学·1'）。"""
    text = re.sub(r"\s+", "", str(raw or "")).strip("．.、:：")
    if not text:
        return "未命名题"
    prefix = ""
    body = text
    if "·" in text:
        subj, rest = text.split("·", 1)
        prefix = f"{subj}·"
        body = rest
    body = body.replace("（", "(").replace("）", ")")

    m_sec = re.search(r"\(第(\d{1,3})题\)$", body)
    if m_sec and ("大题" in body or "表达" in body or "·" in body):
        return f"{prefix}{int(m_sec.group(1))}"[:160]

    m_full = re.fullmatch(r"第?(\d{1,3})题?((?:\([^\)]+\)|[①②③④⑤⑥⑦⑧⑨⑩])*)题?", body)
    if m_full:
        num = int(m_full.group(1))
        tail = m_full.group(2) or ""
        return f"{prefix}{num}{tail}"[:160]
    return f"{prefix}{body}"[:160]


def parent_question_label(canonical: str) -> str | None:
    """若规范化题号为小题（如 '数学·24(1)' 或 '数学·24(3)①'），返回所属大题号 '数学·24'。"""
    if not canonical:
        return None
    prefix = ""
    body = canonical
    if "·" in canonical:
        subj, body = canonical.split("·", 1)
        prefix = f"{subj}·"
    m = re.fullmatch(r"(\d{1,3})(?:\([^\)]+\)|[①②③④⑤⑥⑦⑧⑨⑩])+", body)
    if m:
        return f"{prefix}{int(m.group(1))}"
    return None


def _tokenize_chinese_text(text: str) -> set[str]:
    """提取简单稳定的中英文 bigram 与词片用于本地知识点相似度打分。"""
    cleaned = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", text or "").lower()
    tokens: set[str] = set()
    for part in cleaned.split():
        if len(part) >= 2:
            tokens.add(part)
        if re.search(r"[\u4e00-\u9fff]", part) and len(part) >= 2:
            for idx in range(len(part) - 1):
                tokens.add(part[idx : idx + 2])
    return tokens


def _leaf_catalog_nodes(knowledge_catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """过滤非选修的叶子知识点节点（排除仅作分类容器的父节点）。"""
    valid = [n for n in knowledge_catalog if n.get("code") and not n.get("is_elective")]
    if not valid:
        valid = [n for n in knowledge_catalog if n.get("code")]
    parent_codes = {str(n.get("parent_code") or "").strip() for n in valid if n.get("parent_code")}
    leaves = [n for n in valid if str(n["code"]) not in parent_codes]
    return leaves or valid


def _prior_candidates_for_item(
    subject: str,
    question_label: str,
    question_type: str | None,
    max_points: float | None,
    leaf_nodes: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Tier 3 确定性先验矩阵：按学科 × 题型 × 题号/分值段挑选 Top-3 课标叶子考点。"""
    if subject not in _CORE_SUBJECTS:
        return list(_ETHICS_CANDIDATES)
    if not leaf_nodes:
        return []

    by_code = {str(n["code"]): str(n.get("name") or n["code"]) for n in leaf_nodes if n.get("code")}
    m_num = re.search(r"(\d+)", str(question_label or ""))
    qnum = int(m_num.group(1)) if m_num else 1
    qtype = str(question_type or "").strip()
    pts = float(max_points or 0.0)

    preferred: list[str] = []
    if subject == "math":
        if "选择" in qtype or ("填空" not in qtype and "解答" not in qtype and "计算" not in qtype and qnum <= 8):
            if qnum <= 3:
                preferred = ["math_cand.num.rational", "math_cand.geo.transform_symmetry", "math_cand.alg.poly"]
            elif qnum <= 6:
                preferred = ["math_cand.geo.lines_angles", "math_cand.prob.probability", "math_cand.eq.quadratic"]
            else:
                preferred = ["math_cand.func.linear", "math_cand.geo.circle_basic", "math_cand.func.quadratic"]
        elif "填空" in qtype or (9 <= qnum <= 16 and "解答" not in qtype):
            if qnum <= 12:
                preferred = ["math_cand.alg.frac", "math_cand.alg.factor", "math_cand.ineq.linear"]
            else:
                preferred = ["math_cand.func.inverse", "math_cand.stat.central_dispersion", "math_cand.geo.arc_sector"]
        elif qnum <= 22 or "计算" in qtype or (0 < pts < 6):
            if qnum <= 18:
                preferred = ["math_cand.alg.quadratic_radical", "math_cand.ineq.linear", "math_cand.alg.frac"]
            elif qnum <= 21:
                preferred = ["math_cand.geo.congruent_triangles", "math_cand.eq.linear_system", "math_cand.geo.special_parallelogram"]
            else:
                preferred = ["math_cand.func.linear", "math_cand.func.inverse", "math_cand.stat.sampling_collection"]
        else:
            if qnum <= 24:
                preferred = ["math_cand.geo.circle_tangent", "math_cand.geo.similarity", "math_cand.stat.central_dispersion"]
            else:
                preferred = ["math_cand.func.quadratic", "math_cand.geo.transform_symmetry", "math_cand.prac.exploration_new_definition"]
    elif subject == "chinese":
        if "默写" in qtype or (7 <= qnum <= 8 and "选择" not in qtype):
            preferred = ["chinese_cand.poetry.dictation", "chinese_cand.poetry.appreciation", "chinese_cand.base.culture_calligraphy"]
        elif "名著" in qtype or qnum == 9:
            preferred = ["chinese_cand.reading.classic_whole_book", "chinese_cand.base.contextual_expression", "chinese_cand.poetry.appreciation"]
        elif "古诗" in qtype or (10 <= qnum <= 11):
            preferred = ["chinese_cand.poetry.appreciation", "chinese_cand.prose.classical_vocab", "chinese_cand.poetry.dictation"]
        elif "文言" in qtype or (12 <= qnum <= 15):
            preferred = ["chinese_cand.prose.classical_vocab", "chinese_cand.prose.classical_syntax_trans", "chinese_cand.prose.classical_comprehension"]
        elif "非连" in qtype or "说明" in qtype or (16 <= qnum <= 18):
            preferred = ["chinese_cand.reading.multimodal_non_continuous", "chinese_cand.reading.informative_skills", "chinese_cand.reading.argument_claims_evidence"]
        elif "作文" in qtype or "写作" in qtype or pts >= 20 or qnum >= 23:
            preferred = ["chinese_cand.writing.composition_narrative", "chinese_cand.writing.critical_micro_writing", "chinese_cand.reading.narrative_language_theme"]
        elif "基础" in qtype or qnum <= 6:
            preferred = ["chinese_cand.base.contextual_expression", "chinese_cand.base.character_orthography", "chinese_cand.base.idiom_vocabulary"]
        else:
            preferred = ["chinese_cand.reading.narrative_plot_character", "chinese_cand.reading.narrative_language_theme", "chinese_cand.reading.argument_methods_structure"]
    elif subject == "english":
        if "听力" in qtype:
            preferred = ["english_cand.listening_speaking", "english_cand.reading.facts_inference", "english_cand.vocab.collocation_context"]
        elif "写作" in qtype or "作文" in qtype or pts >= 8 or qnum >= 38:
            preferred = ["english_cand.writing.composition", "english_cand.tense.present_past", "english_cand.vocab.collocation_context"]
        elif "表达" in qtype or "简答" in qtype or (34 <= qnum <= 37):
            preferred = ["english_cand.reading.task_based", "english_cand.reading.facts_inference", "english_cand.tense.present_past"]
        elif "完形" in qtype or (13 <= qnum <= 20):
            preferred = ["english_cand.vocab.collocation_context", "english_cand.vocab.formation", "english_cand.syntax.compound_conjunction"]
        elif "阅读" in qtype or (21 <= qnum <= 33):
            preferred = ["english_cand.reading.facts_inference", "english_cand.vocab.collocation_context", "english_cand.reading.task_based"]
        elif qnum <= 4:
            preferred = ["english_cand.pronoun.types", "english_cand.preposition.usage", "english_cand.adj_adv.comparison"]
        elif qnum <= 8:
            preferred = ["english_cand.tense.present_past", "english_cand.modal.verbs", "english_cand.tense.present_perfect"]
        else:
            preferred = ["english_cand.voice.passive", "english_cand.syntax.object_clause", "english_cand.syntax.adverbial_clause"]
    elif subject == "physics":
        if "多选" in qtype or (13 <= qnum <= 15):
            preferred = ["physics_cand.force.buoyancy", "physics_cand.energy.electric_power_joule", "physics_cand.energy.internal_heat"]
        elif "实验" in qtype or (21 <= qnum <= 26):
            preferred = ["physics_cand.exp.inquiry_methods", "physics_cand.exp.measuring_skills", "physics_cand.energy.ohm_law"]
        elif "科普" in qtype or (27 <= qnum <= 28):
            preferred = ["physics_cand.interdisciplinary.life_engineer", "physics_cand.energy.transfer_concept", "physics_cand.force.pressure_fluid"]
        elif "计算" in qtype or qnum >= 29 or pts >= 4:
            preferred = ["physics_cand.energy.electric_power_joule", "physics_cand.force.pressure_fluid", "physics_cand.energy.work_power_eff"]
        elif "填空" in qtype or (16 <= qnum <= 20):
            preferred = ["physics_cand.exp.measuring_skills", "physics_cand.light.lens_application", "physics_cand.energy.safety_and_conservation"]
        elif qnum <= 4:
            preferred = ["physics_cand.light.propagate_reflect", "physics_cand.matter.thermal_state", "physics_cand.sound"]
        elif qnum <= 8:
            preferred = ["physics_cand.force.newton_balance", "physics_cand.force.pressure_fluid", "physics_cand.energy.mech_energy_conserv"]
        else:
            preferred = ["physics_cand.energy.circuit_rules", "physics_cand.energy.ohm_law", "physics_cand.elec.electromagnetism"]

    basis = f"{qtype or '题号'}第{qnum}题考纲先验"
    out: list[dict[str, str]] = []
    for code in preferred:
        if code in by_code:
            out.append({"knowledge_id": code, "title": by_code[code], "reason": basis})
    return out


def ensure_three_candidates(
    candidates: list[dict[str, str]] | None,
    *,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    question_label: str = "第1题",
    question_type: str | None = None,
    max_points: float | None = None,
    fallback_candidates: list[dict[str, str]] | None = None,
    limit: int = 3,
) -> list[dict[str, str]]:
    """确保每题均返回合法且去重的 3 个候选考点（非核心学科返回 3 个道法主题）。"""
    if subject not in _CORE_SUBJECTS:
        seen_eth: set[str] = set()
        eth_out: list[dict[str, str]] = []
        for entry in [*(candidates or []), *(fallback_candidates or []), *_ETHICS_CANDIDATES]:
            kid = str(entry.get("knowledge_id") or "").strip()
            if not kid or kid == "unmapped" or kid in seen_eth:
                continue
            seen_eth.add(kid)
            eth_out.append(
                {
                    "knowledge_id": kid,
                    "title": str(entry.get("title") or kid),
                    "reason": str(entry.get("reason") or "道法复盘主题"),
                }
            )
            if len(eth_out) >= limit:
                break
        return eth_out

    leaf_nodes = _leaf_catalog_nodes(knowledge_catalog)
    all_names = {str(n["code"]): str(n.get("name") or n["code"]) for n in knowledge_catalog if n.get("code")}
    prior = _prior_candidates_for_item(subject, question_label, question_type, max_points, leaf_nodes)

    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in [*(candidates or []), *(fallback_candidates or []), *prior]:
        kid = str(entry.get("knowledge_id") or "").strip()
        if not kid or kid == "unmapped" or kid not in all_names or kid in seen:
            continue
        seen.add(kid)
        out.append(
            {
                "knowledge_id": kid,
                "title": all_names[kid],
                "reason": str(entry.get("reason") or "同科核心考点候选"),
            }
        )
        if len(out) >= limit:
            return out

    for node in [*leaf_nodes, *knowledge_catalog]:
        code = str(node.get("code") or "").strip()
        if not code or code == "unmapped" or code in seen:
            continue
        seen.add(code)
        out.append(
            {
                "knowledge_id": code,
                "title": str(node.get("name") or code),
                "reason": "同科叶子考点补齐候选",
            }
        )
        if len(out) >= limit:
            break
    return out


def _score_knowledge_candidates(
    snippet: str,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    *,
    limit: int = 3,
    question_label: str = "第1题",
    question_type: str | None = None,
    max_points: float | None = None,
) -> tuple[list[dict[str, str]], float]:
    """内部打分函数：返回 (候选列表, 最高命中分)，优先叶子节点。"""
    if subject not in _CORE_SUBJECTS:
        return list(_ETHICS_CANDIDATES)[:limit], 2.0
    if not knowledge_catalog:
        return [], 0.0

    leaf_nodes = _leaf_catalog_nodes(knowledge_catalog)
    lowered_snippet = (snippet or "").lower()
    snippet_tokens = _tokenize_chinese_text(snippet)
    subject_hints = _SUBJECT_KEYWORD_HINTS.get(subject, {})
    scored: list[tuple[float, dict[str, Any], list[str]]] = []

    for node in leaf_nodes:
        code = str(node.get("code") or "")
        name = str(node.get("name") or code)
        desc = str(node.get("description") or "")
        if not code:
            continue
        score = 0.0
        reasons: list[str] = []

        if code.lower() in lowered_snippet or name.lower() in lowered_snippet:
            score += 6.0
            reasons.append(f"直接命中“{name}”")


        for hint_code, keywords in subject_hints.items():
            if code == hint_code or code.startswith(f"{hint_code}."):
                hits = [kw for kw in keywords if kw.lower() in lowered_snippet]
                if hits:
                    score += min(6.0, len(hits) * 2.0)
                    reasons.append(f"关键词命中({hits[0]})")


        for anchor, hints in _LEGACY_KEYWORD_ANCHORS.items():
            if anchor in f"{name} {desc}":
                hit_count = sum(1 for h in hints if h.lower() in lowered_snippet)
                if hit_count:
                    score += hit_count * 1.4
                    reasons.append(f"特征词命中({anchor})")

        node_tokens = _tokenize_chinese_text(f"{name} {desc}")
        overlap = snippet_tokens & node_tokens
        if overlap:
            score += min(3.6, len(overlap) * 0.6)
            if not reasons:
                reasons.append("题干文本相似度匹配")

        scored.append((score, node, reasons))

    scored.sort(key=lambda item: (-item[0], str(item[1].get("code") or "")))
    top_score = scored[0][0] if scored else 0.0
    matched = [
        {
            "knowledge_id": str(node["code"]),
            "title": str(node.get("name") or node["code"]),
            "reason": "、".join(dict.fromkeys(reasons)) if reasons else "同科核心考点候选",
        }
        for sc, node, reasons in scored[:limit]
        if sc > 0
    ]
    padded = ensure_three_candidates(
        matched,
        subject=subject,
        knowledge_catalog=knowledge_catalog,
        question_label=question_label,
        question_type=question_type,
        max_points=max_points,
        limit=limit,
    )
    return padded, top_score


def match_knowledge_candidates(
    snippet: str,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    *,
    limit: int = 3,
    question_label: str = "第1题",
    question_type: str | None = None,
    max_points: float | None = None,
) -> list[dict[str, str]]:
    """基于关键词与发布态知识点目录匹配 Top-N 候选编码（保证补足 3 项，纯本地规则）。"""
    candidates, _ = _score_knowledge_candidates(
        snippet,
        subject,
        knowledge_catalog,
        limit=limit,
        question_label=question_label,
        question_type=question_type,
        max_points=max_points,
    )
    return candidates


def _extract_question_type_from_reason(reason: str | None) -> str | None:
    m = re.search(r"题型\s*[=＝:]\s*([^\s；;，,]+)", str(reason or ""))
    if not m:
        return None
    val = m.group(1).strip()
    return None if val in {"", "未知", "None"} else val


def auto_associate_school_items(
    *,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    items: list[dict[str, Any]],
    use_ai: bool = True,
) -> list[dict[str, Any]]:
    """三层渐进式校考知识点自动关联管线：Tier 1 本地关键词 -> Tier 2 DeepSeek 语义 -> Tier 3 考纲先验。

    返回与输入 `items` 等长的关联结果列表，每项固定包含：
    `knowledge_id`, `draft_knowledge_candidates` (len=3, 仅道法固定 3 主题), `draft_confidence`, `method`, `basis_note`。
    """
    if not items:
        return []

    leaf_nodes = _leaf_catalog_nodes(knowledge_catalog)
    valid_codes = {str(n["code"]): str(n.get("name") or n["code"]) for n in knowledge_catalog if n.get("code")}
    results: list[dict[str, Any] | None] = [None] * len(items)
    tier2_indices: list[int] = []

    for idx, row in enumerate(items):
        label = normalize_question_label(str(row.get("question_label") or f"第{idx + 1}题"))
        qtype = str(row.get("question_type") or "").strip() or _extract_question_type_from_reason(row.get("draft_reason"))
        max_pts = row.get("max_points")
        stem = str(row.get("stem_text") or "").strip()

        if subject not in _CORE_SUBJECTS:
            cands = ensure_three_candidates(
                None,
                subject=subject,
                knowledge_catalog=knowledge_catalog,
                question_label=label,
                question_type=qtype,
                max_points=max_pts,
            )
            results[idx] = {
                "knowledge_id": cands[0]["knowledge_id"] if cands else "ethics.general",
                "draft_knowledge_candidates": cands,
                "draft_confidence": "type_inferred",
                "method": "type_inferred",
                "basis_note": "道法主题智能先验",
            }
            continue

        cands, top_score = _score_knowledge_candidates(
            stem,
            subject,
            knowledge_catalog,
            limit=3,
            question_label=label,
            question_type=qtype,
            max_points=max_pts,
        )
        if stem and top_score >= 2.0 and cands:
            results[idx] = {
                "knowledge_id": cands[0]["knowledge_id"],
                "draft_knowledge_candidates": cands,
                "draft_confidence": "auto_matched",
                "method": "auto_matched",
                "basis_note": cands[0]["reason"],
            }
        elif stem and len(stem) >= 6 and use_ai:
            tier2_indices.append(idx)
        else:
            prior_cands = ensure_three_candidates(
                None,
                subject=subject,
                knowledge_catalog=knowledge_catalog,
                question_label=label,
                question_type=qtype,
                max_points=max_pts,
                fallback_candidates=cands,
            )
            results[idx] = {
                "knowledge_id": prior_cands[0]["knowledge_id"] if prior_cands else "unmapped",
                "draft_knowledge_candidates": prior_cands,
                "draft_confidence": "type_inferred",
                "method": "type_inferred",
                "basis_note": prior_cands[0]["reason"] if prior_cands else "题型考纲先验",
            }


    if tier2_indices and subject in _CORE_SUBJECTS and leaf_nodes:
        cfg = load_vision_config(require_key=False)
        if cfg is not None:
            subject_cn = _SUBJECT_CN.get(subject, subject)
            catalog_lines = "\n".join(f"- {n['code']} : {n.get('name', n['code'])}" for n in leaf_nodes[:120])
            ai_by_key: dict[str, dict[str, Any]] = {}
            batch_size = 18
            try:
                for start in range(0, len(tier2_indices), batch_size):
                    chunk_idxs = tier2_indices[start : start + batch_size]
                    payload_rows = [
                        {
                            "idx": i,
                            "question_label": normalize_question_label(str(items[i].get("question_label") or f"第{i + 1}题")),
                            "question_type": str(items[i].get("question_type") or "") or _extract_question_type_from_reason(items[i].get("draft_reason")) or "",
                            "stem_text": str(items[i].get("stem_text") or "")[:400],
                        }
                        for i in chunk_idxs
                    ]
                    prompt = (
                        f"请为以下【{subject_cn}】校考试题匹配 Top-3 最贴合的课标考点。\n"
                        "只输出严格 JSON 对象 {\"items\": [{\"idx\": 数字, \"candidates\": [{\"knowledge_id\": \"编码\", \"reason\": \"20字内依据\"}]}]}。\n"
                        "要求：knowledge_id 必须严格选自下方列表，按相关性从高到低给出 3 个。\n"
                        f"合法叶子考点列表：\n{catalog_lines}\n\n待匹配题目：\n{json.dumps(payload_rows, ensure_ascii=False)}"
                    )
                    data = llm._post_deepseek_json(
                        cfg,
                        model=cfg.text_model,
                        messages=[
                            {"role": "system", "content": "你是初中课标考点智能标注助手，只输出严格 JSON 对象。"},
                            {"role": "user", "content": prompt},
                        ],
                        max_tokens=4096,
                    )
                    for ai_row in data.get("items") or []:
                        if isinstance(ai_row, dict) and ai_row.get("idx") is not None:
                            ai_by_key[str(ai_row["idx"])] = ai_row
            except VisionParserUnavailableError:
                ai_by_key = {}

            for i in tier2_indices:
                row = items[i]
                label = normalize_question_label(str(row.get("question_label") or f"第{i + 1}题"))
                qtype = str(row.get("question_type") or "").strip() or _extract_question_type_from_reason(row.get("draft_reason"))
                ai_row = ai_by_key.get(str(i))
                parsed_ai: list[dict[str, str]] = []
                if ai_row and isinstance(ai_row.get("candidates"), list):
                    for cand in ai_row["candidates"]:
                        if not isinstance(cand, dict):
                            continue
                        kid = str(cand.get("knowledge_id") or "").strip()
                        if kid in valid_codes:
                            parsed_ai.append(
                                {
                                    "knowledge_id": kid,
                                    "title": valid_codes[kid],
                                    "reason": str(cand.get("reason") or "AI 语义精准匹配")[:80],
                                }
                            )
                local_cands, _ = _score_knowledge_candidates(
                    str(row.get("stem_text") or ""),
                    subject,
                    knowledge_catalog,
                    limit=3,
                    question_label=label,
                    question_type=qtype,
                    max_points=row.get("max_points"),
                )
                if parsed_ai:
                    final_cands = ensure_three_candidates(
                        parsed_ai,
                        subject=subject,
                        knowledge_catalog=knowledge_catalog,
                        question_label=label,
                        question_type=qtype,
                        max_points=row.get("max_points"),
                        fallback_candidates=local_cands,
                    )
                    results[i] = {
                        "knowledge_id": final_cands[0]["knowledge_id"],
                        "draft_knowledge_candidates": final_cands,
                        "draft_confidence": "ai_matched",
                        "method": "ai_matched",
                        "basis_note": f"AI语义:{final_cands[0]['reason']}",
                    }

    for i, res in enumerate(results):
        if res is not None:
            continue
        row = items[i]
        label = normalize_question_label(str(row.get("question_label") or f"第{i + 1}题"))
        qtype = str(row.get("question_type") or "").strip() or _extract_question_type_from_reason(row.get("draft_reason"))
        prior_cands = ensure_three_candidates(
            None,
            subject=subject,
            knowledge_catalog=knowledge_catalog,
            question_label=label,
            question_type=qtype,
            max_points=row.get("max_points"),
        )
        results[i] = {
            "knowledge_id": prior_cands[0]["knowledge_id"] if prior_cands else ("ethics.general" if subject not in _CORE_SUBJECTS else "unmapped"),
            "draft_knowledge_candidates": prior_cands,
            "draft_confidence": "type_inferred",
            "method": "type_inferred",
            "basis_note": prior_cands[0]["reason"] if prior_cands else "题型考纲先验",
        }

    return [r for r in results if r is not None]

