# -*- coding: utf-8 -*-
"""文件解析层：docx / pdf / txt → 统一 blocks + 元数据 + sha256。

红线：只做解析，不改写原文；解析失败必须抛 DocParseError，由 HTTP 层转 422。
"""
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

from ..config import MAX_FILE_BYTES, MAX_FILE_MB


class DocParseError(Exception):
    """文件不可解析，携带中文原因。"""

    def __init__(self, message: str, code: int = 422):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class ParsedDoc:
    blocks: List[Dict] = field(default_factory=list)
    text: str = ""
    sha256: str = ""
    code: str = ""
    title: str = ""
    version: str = ""
    effective_date: str = ""
    file_type: str = ""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _block(ord_: int, kind: str, text: str, page: int = 0, level: int = 0) -> Dict:
    return {"ord": ord_, "kind": kind, "text": text, "page": page, "level": level}


def parse_docx(data: bytes) -> List[Dict]:
    import io

    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise DocParseError(f"docx 文件无法打开：{exc}") from exc

    blocks: List[Dict] = []
    ord_ = 0
    for child in document.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            p = Paragraph(child, document)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name or "") if p.style is not None else ""
            is_heading = style.lower().startswith("heading") or style.startswith("标题")
            blocks.append(_block(ord_, "heading" if is_heading else "para", text, level=1 if is_heading else 0))
            ord_ += 1
        elif tag == "tbl":
            table = Table(child, document)
            rows = []
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    val = (cell.text or "").strip()
                    if val and (not cells or cells[-1] != val):
                        cells.append(val)
                if cells:
                    rows.append("；".join(cells))
            if rows:
                blocks.append(_block(ord_, "table", "\n".join(rows)))
                ord_ += 1
    return blocks


def parse_txt(data: bytes) -> List[Dict]:
    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise DocParseError("txt 文件编码无法识别（支持 UTF-8 / GB18030）")
    blocks = []
    ord_ = 0
    for line in text.splitlines():
        line = line.strip()
        if line:
            is_heading = bool(re.match(r"^[一二三四五六七八九十]+、\s*\S{1,8}$", line))
            blocks.append(_block(ord_, "heading" if is_heading else "para", line))
            ord_ += 1
    return blocks


def parse_pdf(data: bytes) -> List[Dict]:
    import pymupdf as fitz

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise DocParseError(f"pdf 文件无法打开：{exc}") from exc

    if getattr(doc, "needs_pass", False):
        raise DocParseError("pdf 已加密，无法读取文本")
    if doc.page_count == 0:
        raise DocParseError("pdf 是空文件")

    pages: List[List[str]] = []
    for page in doc:
        lines = [ln.strip() for ln in (page.get_text("text") or "").splitlines() if ln.strip()]
        pages.append(lines)

    short_count: Dict[str, int] = {}
    for lines in pages:
        for ln in set(lines):
            if 2 <= len(ln) <= 30:
                short_count[ln] = short_count.get(ln, 0) + 1
    threshold = max(2, int(len(pages) * 0.7))
    headers = {ln for ln, cnt in short_count.items() if cnt >= threshold and len(pages) >= 2}

    blocks = []
    ord_ = 0
    for page_no, lines in enumerate(pages, start=1):
        for ln in lines:
            if ln in headers:
                continue
            blocks.append(_block(ord_, "para", ln, page=page_no))
            ord_ += 1
    if not blocks:
        raise DocParseError("pdf 没有文字层，可能是扫描件；本系统不做 OCR，请提供可复制文字的版本")
    return blocks


META_CODE = re.compile(r"文件编号\s*[：:]\s*([A-Za-z0-9\-_]+)")
META_VERSION = re.compile(r"版本\s*[：:]\s*[Vv]?([0-9]+(?:\.[0-9]+)*)")
META_DATE = re.compile(r"生效日期\s*[：:]\s*([0-9]{4}[-年][0-9]{1,2}[-月][0-9]{1,2}日?)")
SECTION_LINE = re.compile(r"^[一二三四五六七八九十]+、\s*\S{1,8}$")


def _filename_meta(filename: str) -> Dict[str, str]:
    stem = Path(filename).stem
    result = {"code": "", "title": "", "version": ""}
    m = re.match(r"^(?P<code>[A-Za-z]{2,}-[A-Za-z0-9\-]+?)_(?P<title>[^_]+)_(?P<ver>[Vv]?[0-9.]+)$", stem)
    if m:
        result["code"] = m.group("code")
        result["title"] = m.group("title")
        result["version"] = m.group("ver").lstrip("Vv")
        return result
    parts = stem.split("_")
    if parts:
        code_m = re.match(r"^([A-Za-z]{2,}-[A-Za-z0-9\-]+|[A-Za-z]+-[0-9]{4})$", parts[0])
        if code_m:
            result["code"] = code_m.group(1)
    if len(parts) >= 2:
        result["title"] = parts[1]
    return result


def _extract_meta(blocks: List[Dict], filename: str) -> Dict[str, str]:
    head_text = "\n".join(b["text"] for b in blocks[:12])
    fname = _filename_meta(filename)
    code = fname["code"]
    version = fname["version"]
    title = fname["title"]
    effective_date = ""
    if m := META_CODE.search(head_text):
        code = m.group(1)
    if m := META_VERSION.search(head_text):
        version = m.group(1)
    if m := META_DATE.search(head_text):
        effective_date = m.group(1).replace("年", "-").replace("月", "-").replace("日", "")
    if not title:
        for b in blocks[:8]:
            t = b["text"].strip()
            if not t or "示例文本" in t or "文件编号" in t or t.startswith("本文档"):
                continue
            if SECTION_LINE.match(t) or re.match(r"^\d+(\.\d+)*\s+\S{1,8}$", t):
                continue
            if 2 <= len(t) <= 50:
                title = t
                break
    if not title:
        title = Path(filename).stem
    return {"code": code, "title": title, "version": version, "effective_date": effective_date}


def parse_bytes(data: bytes, filename: str) -> ParsedDoc:
    if not data:
        raise DocParseError("文件是空的")
    if len(data) > MAX_FILE_BYTES:
        raise DocParseError(f"文件超过 {MAX_FILE_MB}MB 上限")
    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        blocks = parse_docx(data)
        ftype = "docx"
    elif suffix == ".pdf":
        blocks = parse_pdf(data)
        ftype = "pdf"
    elif suffix in (".txt", ".md"):
        blocks = parse_txt(data)
        ftype = "txt"
    elif suffix == ".doc":
        raise DocParseError("暂不支持旧版 .doc，请另存为 .docx 后上传")
    else:
        raise DocParseError(f"不支持的文件类型 {suffix or '（无扩展名）'}，仅支持 docx / pdf / txt")

    text = "\n".join(b["text"] for b in blocks).strip()
    if not text:
        raise DocParseError("文件没有可解析的文字（可能是扫描件或无文字层）")
    meta = _extract_meta(blocks, filename)
    return ParsedDoc(blocks=blocks, text=text, sha256=_sha256(data), file_type=ftype, **meta)


def parse_file(path: str, filename: str | None = None) -> ParsedDoc:
    p = Path(path)
    if not p.exists():
        raise DocParseError(f"文件不存在：{path}", code=404)
    return parse_bytes(p.read_bytes(), filename or p.name)