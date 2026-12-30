# -*- coding: utf-8 -*-
"""条款切分：编号识别、子项归属、跨段合并、类型标记、原文偏移。

设计取舍：
- clauses.text 只从解析块逐字拼接，不增删改任何字。
- start_off/end_off 指向「全文条款正文归一化拼接串」，即 "".join(clause.text_norm)，
  因此 doc_norm[start:end] == clause.text_norm 恒成立，可做 100% 回读校验。
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

CJK = re.compile(r"[\u4e00-\u9fff]")
NUM = r"[一二三四五六七八九十百零〇0-9]"
HEAD_TIAO = re.compile(r"^第\s*(" + NUM + r"+)\s*条")
HEAD_DOT = re.compile(r"^(\d+(?:\.\d+){0,3})\s*\S")
HEAD_SUB = re.compile(r"^(（(?:" + NUM + r"+)）|\((?:" + NUM + r"+)\)|（(?:\d+)）|(?:\d+)）|(?:\d+)\))")
HEAD_ANNEX = re.compile(r"^(附件\s*[0-9一二三四五六七八九十]*)")
HEAD_SECTION = re.compile(r"^([一二三四五六七八九十]+)、")
HEAD_CHAPTER = re.compile(r"^第" + NUM + r"+章")
TOC_LINE = re.compile(r"^.{2,42}(?:\.{2,}|…{2,}|·{2,})\s*\d+$")
META_LINE = re.compile(r"^(本文档为示例文本|文件编号\s*[：:]|版本\s*[：:]|生效日期\s*[：:])")

SECTION_HEADING = re.compile(r"^[一二三四五六七八九十]+、\s*\S{1,8}$")
NUMBER_HEADING = re.compile(r"^\d+\s+\S{1,8}$")

KIND_RULES: List[Tuple[str, re.Pattern]] = [
    ("shall", re.compile(r"应当|必须|不得|严禁|禁止")),
    ("threshold", re.compile(r"至少|不少于|不超过|不得超过|最多|最少|≥|≤")),
    ("approval", re.compile(r"(?:由|经)[^，。；、：]{2,20}?(?:批准|审核|签批|放行|关闭|签署)|审批|批准人|签批")),
    ("deadline", re.compile(r"保存.{0,8}(?:年|月|日)|(?:个工作日|小时|分钟|日|天|个月|年|季度|月)内|时限|有效期内|有效期|立即|生效|废止|期满|每年|每季度|每月|班次")),
    ("record", re.compile(r"记录|台账|清单|凭证|签字|报告|合格证|审批表|跟踪表|归档|存档|填写|登记|签署")),
    ("training", re.compile(r"培训|考核|上岗|资质|学时")),
    ("role", re.compile(r"负责|职责|归口|责任|解释|组织|承担")),
    ("penalty", re.compile(r"处罚|追责|扣分")),
]

PUNCT_MAP = str.maketrans({
    "，": ",", "。": ".", "；": ";", "：": ":", "！": "!", "？": "?",
    "（": "(", "）": ")", "【": "[", "】": "]", "《": "<", "》": ">",
    "、": "/", "“": '"', "”": '"', "‘": "'", "’": "'", "　": " ",
})


class ClauseParseError(Exception):
    pass


@dataclass
class ClauseDraft:
    no: str
    heading: str
    text: str
    kinds: List[str] = field(default_factory=list)
    unparsed: int = 0
    start_off: int = 0
    end_off: int = 0
    text_norm: str = ""


def normalize_text(text: str) -> str:
    """去空白 + 全角标点转半角，用于检索与回读校验。"""
    text = text.translate(PUNCT_MAP)
    return re.sub(r"\s+", "", text)


def count_han(text: str) -> int:
    return len(CJK.findall(text or ""))


def mark_kinds(text: str) -> List[str]:
    kinds = [name for name, pattern in KIND_RULES if pattern.search(text)]
    return kinds or ["general"]


def detect_start(line: str, kind: str = "para") -> Optional[Tuple[str, str]]:
    """识别条款起始行，返回 (no, 类型)。不认为是起始返回 None。"""
    s = line.strip()
    if not s:
        return None
    if kind == "heading":
        return None
    if SECTION_HEADING.match(s) or NUMBER_HEADING.match(s) and not HEAD_DOT.match(s):
        return None
    if m := HEAD_TIAO.match(s):
        return f"第{m.group(1)}条", "tiao"
    if m := HEAD_SUB.match(s):
        inner = re.sub(r"^[（(]|[）)]$", "", m.group(1))
        return f"（{inner}）", "sub"
    if m := HEAD_DOT.match(s):
        no = m.group(1)
        rest = s[m.end(1):].strip()
        # "1 目的" 这种短章节名不当条款；"5.3 清场要求" 要当条款
        if "." not in no and rest and len(rest) <= 8 and not re.search(r"[。，；：:]", rest):
            return None
        return no, "dot"
    if m := HEAD_ANNEX.match(s):
        return m.group(1).strip(), "annex"
    if m := HEAD_SECTION.match(s):
        if SECTION_HEADING.match(s):
            return None
        return m.group(1), "section"
    return None


def _heading_of(no: str, text: str) -> str:
    """取条款首行的标题：优先冒号前，其次第一个句读前，都没有就截到 24 字。

    旧版把上限写死 30 字，逗号在 35 字左右时切不到，整句被当成标题。
    """
    s = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    if not s:
        return ""
    if no and s.startswith(no):
        s = s[len(no):].strip()
    s = s.lstrip("：:、 ").strip()
    for i, ch in enumerate(s):
        if ch in "：:，,。.;；":
            if i >= 2:
                return s[:i].strip()
            break
    if len(s) <= 26:
        return s
    return s[:24].rstrip("，,、；;：:") + "…"


def _split_blocks(blocks: List[Dict]) -> List[Dict]:
    entries = []
    for b in blocks:
        for line in str(b.get("text", "")).splitlines():
            line = line.strip()
            if not line:
                continue
            kind = b.get("kind", "para")
            # txt 里的「第一章」「一、」「目录……1」也应按标题排除，不能粘到上一条正文里
            if kind != "heading" and (HEAD_CHAPTER.match(line) or SECTION_HEADING.match(line) or TOC_LINE.match(line)):
                kind = "heading"
            entries.append({"text": line, "kind": kind, "page": b.get("page", 0)})
    return entries


def parse_clauses(blocks: List[Dict]) -> List[ClauseDraft]:
    entries = _split_blocks(blocks)
    if not entries:
        raise ClauseParseError("文件里没有可切分的文字块")

    starts: List[int] = []
    start_info: Dict[int, Tuple[str, str]] = {}
    for i, e in enumerate(entries):
        info = detect_start(e["text"], e["kind"])
        if info:
            starts.append(i)
            start_info[i] = info

    if not starts:
        return _fallback_paragraphs(entries)

    raw_segments: List[Dict] = []
    for pos, s in enumerate(starts):
        end = starts[pos + 1] if pos + 1 < len(starts) else len(entries)
        segment = entries[s:end]
        # 段内出现章节标题（如「3 职责」）时，标题之后的内容属于这个章节本身
        # （典型是职责表），不能塞给下一条款；否则 3.1 的正文会以表格行开头。
        cut = None
        for j in range(len(segment) - 1, 0, -1):
            if segment[j]["kind"] == "heading":
                cut = j
                break
        if cut is not None:
            segment = segment[:cut]
        body = [e for e in segment if e["kind"] != "heading"]
        text = "\n".join(e["text"] for e in body).strip("\n")
        raw_segments.append({"start": s, "end": end, "text": text})

    drafts: List[ClauseDraft] = []
    prev_no = ""
    for idx, seg in enumerate(raw_segments):
        s = seg["start"]
        no, typ = start_info[s]
        text = seg["text"]
        if typ == "sub":
            no = f"{prev_no}{no}" if prev_no else no
        prev_no = no if typ != "sub" else prev_no
        drafts.append(ClauseDraft(no=no, heading=_heading_of(no, text), text=text))

    # 标题残片（<8 个汉字）并入下一条；最后一条并入上一条。
    # 注意：短条款不等于标题残片。带句末标点或带规则类型的，必须独立成条。
    merged: List[ClauseDraft] = []
    carry = ""
    for d in drafts:
        if carry:
            d.text = carry + chr(10) + d.text
            carry = ""
        s_text = d.text.strip()
        is_fragment = (count_han(s_text) < 8
                       and not HEAD_SUB.match(s_text)
                       and not re.search(r"[。；！？]$", s_text)
                       and not any(k != "general" for k in mark_kinds(s_text)))
        if is_fragment:
            carry = d.text
            continue
        merged.append(d)
    if carry:
        if merged:
            merged[-1].text += chr(10) + carry
        else:
            merged.append(ClauseDraft(no="段1", heading=carry[:20], text=carry, unparsed=1))
    drafts = merged

    # 计算 kinds、归一化串与全局偏移
    cursor = 0
    for d in drafts:
        d.text = d.text.strip("\n")
        d.text_norm = normalize_text(d.text)
        d.kinds = mark_kinds(d.text)
        d.start_off = cursor
        cursor += len(d.text_norm)
        d.end_off = cursor
        d.heading = _heading_of(d.no, d.text)
    return drafts


def _fallback_paragraphs(entries: List[Dict]) -> List[ClauseDraft]:
    # 无编号文本按段落兜底：每个非标题段落即一段，显式标 unparsed=1。
    groups: List[str] = [e["text"] for e in entries
                          if e["kind"] != "heading" and e["text"].strip()
                          and not META_LINE.match(e["text"].strip())]
    if not groups:
        raise ClauseParseError("文件里没有可切分的正文")
    drafts = []
    cursor = 0
    for i, text in enumerate(groups, start=1):
        no = f"段{i}"
        d = ClauseDraft(no=no, heading=text[:20], text=text, kinds=mark_kinds(text), unparsed=1)
        d.text_norm = normalize_text(d.text)
        d.start_off = cursor
        cursor += len(d.text_norm)
        d.end_off = cursor
        drafts.append(d)
    return drafts


def document_norm(clauses_norm: List[str]) -> str:
    return "".join(clauses_norm)


def reverse_check(doc_norm: str, start: int, end: int, expected: str) -> bool:
    return doc_norm[start:end] == expected