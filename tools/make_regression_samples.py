# -*- coding: utf-8 -*-
"""生成「更接近真实排版」的回归样例。

这些文件全部是合成示例，首行注明「非真实企业文件」；用途是覆盖真实 SOP 常见结构：
带空格条款号、多级编号、数字子项、章标题、目录、表格、跨页页眉页脚、无编号段落。
"""
from pathlib import Path

import docx
import pymupdf as fitz

OUT = Path(__file__).resolve().parent.parent / "samples" / "regression"
DISCLAIMER = "本文档为示例文本，非真实企业文件，仅用于演示。"


def _docx(path: Path, paragraphs, table=None, table_after=None):
    document = docx.Document()
    document.add_paragraph(DISCLAIMER)
    for i, text in enumerate(paragraphs):
        document.add_paragraph(text)
        if table and table_after == i:
            t = document.add_table(rows=len(table), cols=len(table[0]))
            for r, row in enumerate(table):
                for c, val in enumerate(row):
                    t.cell(r, c).text = val
    if table and table_after is None:
        t = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    document.save(path)


def make_all() -> list[Path]:
    OUT.mkdir(parents=True, exist_ok=True)
    files = []

    # 1) 多级编号 + 带空格「第 5 条」+ 中文/数字子项
    p = OUT / "REG-101_多级编号_示例.docx"
    _docx(p, [
        "多级编号示例规程",
        "文件编号：REG-101        版本：V1.0        生效日期：2026-01-01",
        "第一章 总则",
        "第 1 条 目的：本规程用于测试带空格的条款编号。",
        "第 2 条 范围：适用于所有生产车间与辅助区域。",
        "5.1 一级条款：应当建立偏差台账。",
        "5.1.1 二级条款：偏差记录至少保存 5 年。",
        "5.2 三级编号：偏差分为重大、主要与次要偏差。",
        "（1）操作人员应当填写《偏差报告单》。",
        "2）QA 应当在 2 个工作日内完成复核。",
        "附件 1 相关记录清单：偏差报告单、偏差台账、关闭审批表。",
    ])
    files.append(p)

    # 2) 无编号段落：走兜底
    p = OUT / "REG-102_无编号段落_示例.txt"
    p.write_text("\n".join([
        DISCLAIMER,
        "文件编号：REG-102  版本：V1.0",
        "本段没有任何编号，但包含应当保留的完整正文，长度足够形成条款。",
        "第二段同样没有编号，用来验证按段落兜底与 unparsed 标记。",
        "第三段包含记录与保存 3 年的要求，仍应被完整保留。",
    ]), encoding="utf-8")
    files.append(p)

    # 3) 章节标题 + 职责表：表格必须归到 3.1，而不是被丢掉
    p = OUT / "REG-103_职责表_示例.docx"
    _docx(p, [
        "职责表示例规程",
        "文件编号：REG-103        版本：V1.0        生效日期：2026-01-01",
        "2.1 范围：适用于清场与偏差处理。",
        "3 职责",
        "3.1 职责说明：各部门按下表执行。",
        "4.1 记录应当保存 3 年。",
    ], table_after=4, table=[
        ["部门", "职责"],
        ["操作人员", "应当填写清场记录并签字"],
        ["QA", "应当复核清场结果并签发合格证"],
    ])
    files.append(p)

    # 4) 跨页 PDF + 重复页眉页脚
    p = OUT / "REG-104_跨页页眉_示例.pdf"
    doc = fitz.open()
    for i, line in enumerate([
        "4.1 第一页条款：清场应当包括物料清理与设备清洁。",
        "4.2 第二页条款：清场记录应当保存 3 年。",
        "4.3 第三页条款：QA 应当在 4 小时内完成检查。",
    ], start=1):
        page = doc.new_page()
        page.insert_text((72, 50), "示例页眉 REG-104", fontsize=10, fontname="china-s")
        page.insert_text((72, 50 + 20), "内部资料", fontsize=10, fontname="china-s")
        page.insert_text((72, 100), line, fontsize=12, fontname="china-s")
        page.insert_text((72, 780), "内部资料", fontsize=10, fontname="china-s")
    doc.save(str(p))
    doc.close()
    files.append(p)

    # 5) 混合编号：第X条 + 5.x + 数字子项
    p = OUT / "REG-105_混合编号_示例.docx"
    _docx(p, [
        "混合编号示例规程",
        "文件编号：REG-105        版本：V1.0        生效日期：2026-01-01",
        "第一条 文件管理：文件应当受控发放。",
        "第二条 记录管理：记录不得使用铅笔填写。",
        "5.1 偏差处理：偏差发生部门应当立即隔离。",
        "(1) 清场记录由车间主任复核。",
        "(2) QA 应当签字确认。",
        "5.2 培训：新员工上岗前应当完成培训。",
        "附件1 相关记录：培训记录、清场记录。",
    ])
    files.append(p)

    # 6) 目录 + 章标题：目录行不能粘进条款
    p = OUT / "REG-106_目录与元数据_示例.txt"
    p.write_text("\n".join([
        DISCLAIMER,
        "文件编号：REG-106  版本：V1.0  生效日期：2026-01-01",
        "目录",
        "第一章 总则 ........ 1",
        "1.1 目的 ........ 2",
        "第二章 程序 ........ 3",
        "第一章 总则",
        "第 1 条 目的：规范文件管理。",
        "第 2 条 范围：适用于质量部与生产部。",
        "5.1 程序：文件应当经审核后发放。",
    ]), encoding="utf-8")
    files.append(p)
    return files


if __name__ == "__main__":
    for f in make_all():
        print(f)