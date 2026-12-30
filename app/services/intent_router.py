# -*- coding: utf-8 -*-
"""语义意图路由：多示例相似度 + 同义词/句式 + 置信度。

不是大模型，但不再依赖少数固定关键词：
- 每个意图有 5–7 条人类常见说法；
- 归一化后做 difflib 相似度，配合关键词/句式加权；
- 低置信度的“动作类”请求先澄清，不硬执行写操作。
"""
import difflib
import re
from typing import Dict, List, Tuple

PUNCT = re.compile(r"[\s，。！？、；：,.!?;:（）()\[\]【】《》“”‘’\"'`~～·…—\-]+")


def norm(text: str) -> str:
    return PUNCT.sub("", (text or "").lower())


INTENTS: Dict[str, Dict] = {
    "reset_demo": {
        "keywords": ["重置", "恢复演示", "初始状态", "清空演示", "重新来", "恢复数据"],
        "patterns": [r"恢复.{0,10}(演示|初始|数据)", r"重置.{0,8}(数据|系统|演示)", r"回到.{0,6}(初始|刚装好)"],
        "examples": ["把演示数据重置一下", "恢复演示数据", "把系统恢复到初始状态", "清空演示数据重新来一遍", "回到刚装好的样子"],
    },
    "generate_bank": {
        "keywords": ["出题", "补题", "加题", "练习题", "生成题", "题库"],
        "patterns": [r"(生成|出|补|加|弄|来).{0,14}(题|题库)", r"(题|题库).{0,8}(补|加|生成)"],
        "examples": ["帮我生成20道偏差处理题", "给我出十道题", "帮我补几道清场题", "根据偏差规程出点练习题", "生成题库", "加二十道题", "弄几道判断题"],
    },
    "create_exam": {
        "keywords": ["组卷", "建卷", "试卷", "考卷", "考试卷", "建一场考试", "出一套"],
        "patterns": [r"(组|建|生成|出).{0,10}(卷|试卷|考卷|测验|考试)", r"(考试|测验).{0,8}(生成|建|组)"],
        "examples": ["帮我组一套卷子", "用这些题建一场考试", "生成一份考试卷", "组个卷", "出一套试卷", "创建考试"],
    },
    "apply_review": {
        "keywords": ["失效题", "待复核", "复核题", "标红", "标记失效", "标成待复核", "标记需要复核"],
        "patterns": [r"(标记|标|圈|找).{0,16}(失效|复核|待复核|题)", r"题.{0,10}(标|复核|圈|找)", r"(改版|变更).{0,8}(题|复核)"],
        "examples": ["把变更条款上的题标成待复核", "哪些题要标红", "标记失效题", "把旧题圈出来复核", "v3.3改版后题要复核", "把需要复核的题找出来"],
    },
    "quality": {
        "keywords": ["质量", "抽检", "打分", "靠谱", "质量报告"],
        "patterns": [r"(题库|题目|题).{0,8}(质量|靠谱|打分)", r"质量.{0,8}(抽检|报告|怎么样)"],
        "examples": ["当前题库质量怎么样", "做一次质量抽检", "题目靠不靠谱", "题库打多少分", "检查题的质量", "给我一份质量报告"],
    },
    "diagnose": {
        "keywords": ["切分", "诊断", "切得", "回读", "漏切", "未归入"],
        "patterns": [r"(切|条款).{0,8}(对不对|准不准|漏|诊断)", r"回读.{0,8}(校验|结果)"],
        "examples": ["这份文件切得对不对", "帮我看切分诊断", "条款有没有漏切", "回读校验怎么样", "诊断这份文件", "切得准不准"],
    },
    "diff": {
        "keywords": ["版本", "差异", "改版", "变更", "新版", "老版", "对比"],
        "patterns": [r"v?3\.[23]", r"(新版|老版|旧版).{0,10}(差|区别|变)", r"版本.{0,8}(差异|对比)"],
        "examples": ["v3.2到v3.3改了什么", "新旧版本差在哪", "这次改版变了哪些条款", "对比两个版本", "新版和老版有什么区别", "版本差异是什么"],
    },
    "pending": {
        "keywords": ["重考", "补考", "受影响", "没考", "影响名单", "重考名单"],
        "patterns": [r"(谁|哪些人).{0,8}(重考|补考|没考)", r"受影响.{0,8}(员工|人|名单)"],
        "examples": ["还有谁需要重考", "哪些人没补考", "受影响员工名单", "重考名单", "旧版通过新版没考的人", "谁需要补考"],
    },
    "records": {
        "keywords": ["台账", "通过率", "学情", "薄弱", "热力图", "平均分", "培训情况"],
        "patterns": [r"(培训|考核).{0,8}(情况|统计|结果)", r"(薄弱|错得最多).{0,8}条款"],
        "examples": ["最近培训情况怎么样", "通过率多少", "哪些条款最薄弱", "看一下学情台账", "岗位热力图", "平均分是多少"],
    },
    "docs": {
        "keywords": ["哪些文件", "文件列表", "文件有哪些", "知识库", "几份文件", "多少份文件"],
        "patterns": [r"(文件|SOP).{0,8}(列表|有哪些|几份)", r"列一下.{0,6}(文件|知识库)"],
        "examples": ["有哪些文件", "文件列表", "现在入库了几份文件", "都有哪些SOP", "列一下知识库", "系统里有几份文件"],
    },
    "overview": {
        "keywords": ["状态", "概览", "总览", "多少题", "多少条", "什么情况", "要处理"],
        "patterns": [r"(当前|系统|今天).{0,8}(状态|情况|概览)", r"多少(题|条|人次)"],
        "examples": ["当前状态怎么样", "系统概览", "多少题多少条", "今天有什么要处理", "现在什么情况", "给我看一下总览"],
    },
    "help": {
        "keywords": ["能做什么", "会什么", "怎么用", "功能", "帮助", "介绍", "你好", "您好"],
        "patterns": [r"你(能|会|可以).{0,6}(做|干)", r"怎么(用|使用)"],
        "examples": ["你能做什么", "你会什么", "怎么用", "有哪些功能", "帮我介绍下", "你好"],
    },
}

ACTION_WORDS = re.compile(r"帮我|给我|帮忙|处理|弄|搞|把|改|做|生成|组|标记|建|加|删|清|重置")
QUESTION_WORDS = re.compile(r"多久|多少|什么|谁|哪|怎么|为什么|是否|吗|呢|？|\?")


def _score_intent(text: str, spec: Dict) -> float:
    score = 0.0
    for kw in spec.get("keywords", []):
        if norm(kw) and norm(kw) in text:
            score += 2.6
    for pat in spec.get("patterns", []):
        if re.search(pat, text, re.I):
            score += 4.0
    for example in spec.get("examples", []):
        ratio = difflib.SequenceMatcher(None, norm(example), text).ratio()
        if ratio >= 0.55:
            score = max(score, ratio * 4.2)
    return score


def route(message: str) -> Dict:
    text = norm(message)
    if not text:
        return {"intent": "help", "confidence": 1.0, "ambiguous": False, "scores": {}}
    scores = {name: _score_intent(text, spec) for name, spec in INTENTS.items()}
    best_intent = max(scores, key=scores.get)
    best = scores[best_intent]
    confidence = round(min(1.0, best / 7.0), 2)
    if best < 1.8:
        # 没有明确业务意图：带动作但没问句时先澄清；否则按知识问答兜底
        if ACTION_WORDS.search(text) and not QUESTION_WORDS.search(text):
            return {"intent": "clarify", "confidence": confidence, "ambiguous": True, "scores": scores}
        return {"intent": "qa", "confidence": round(max(0.25, confidence), 2), "ambiguous": False, "scores": scores}
    if best_intent == "records" and QUESTION_WORDS.search(text) and not re.search(r"通过率|薄弱|热力|平均分|培训情况|培训结果", text):
        return {"intent": "qa", "confidence": round(max(0.3, confidence), 2), "ambiguous": False, "scores": scores}
    if best < 2.8 and ACTION_WORDS.search(text) and not QUESTION_WORDS.search(text) and best_intent in ("generate_bank", "create_exam", "apply_review", "reset_demo"):
        return {"intent": "clarify", "confidence": confidence, "ambiguous": True, "scores": scores,
                "candidate": best_intent}
    return {"intent": best_intent, "confidence": confidence, "ambiguous": False, "scores": scores}


def extract_limit(message: str, default: int = 20) -> int:
    m = re.search(r"(\d+|[一二两三四五六七八九十]+)\s*(道|题|个)", message or "")
    if not m:
        return default
    raw = m.group(1)
    if raw.isdigit():
        value = int(raw)
    else:
        cn = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
        if raw == "十":
            value = 10
        elif len(raw) == 2 and raw[0] == "十":
            value = 10 + cn.get(raw[1], 0)
        elif len(raw) == 2 and raw[1] == "十":
            value = cn.get(raw[0], 1) * 10
        else:
            value = cn.get(raw, default)
    return max(1, min(100, value))