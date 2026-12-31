"""输出可编辑的 DOCX 文稿。正文、数据表与 PDF 共用来源。"""
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Mm, Pt, RGBColor
import re

from .elements import REFS, pages, tables

TEAL = "006962"
INK = "152E38"
TEXT = "1B2930"
GRAY = "405964"
RULE = "C9D6D7"


def xml(tag, **attrs):
    el = OxmlElement("w:"+tag)
    for k, val in attrs.items():
        el.set(qn("w:"+k), str(val))
    return el


def font(run, size, color=TEXT, bold=False, sans=False):
    run.font.size = Pt(size)
    run.font.name = "Arial" if sans else "Times New Roman"
    run.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)
    props = run._element.get_or_add_rPr()
    props.rFonts.set(qn("w:eastAsia"), "PingFang SC" if sans else "Songti SC")
    props.append(xml("lang", val="en-US", eastAsia="zh-CN"))
    return run


def text(p, message, size=11, color=TEXT, bold=False, sans=False):
    tags = re.split(r"(\*\*.*?\*\*|`[^`]+`|\[\d+\]|[₀₁₂ₖₜⱼ₊]+|[⁻¹⁰]+)", str(message))
    for tag in tags:
        if not tag:
            continue
        if tag.startswith("**"):
            font(p.add_run(tag[2:-2]), size-.45, INK, True, True)
        elif tag.startswith("`"):
            font(p.add_run(tag[1:-1]), size-.5, TEAL, False, True)
        elif tag.startswith("["):
            font(p.add_run(tag), size, TEAL, True).font.superscript = True
        elif tag[0] in "₀₁₂ₖₜⱼ₊":
            sub = tag.translate(str.maketrans("₀₁₂ₖₜⱼ₊","012ktj+"))
            font(p.add_run(sub), size, color).font.subscript = True
        elif tag[0] in "⁻¹⁰":
            sup = tag.translate(str.maketrans("⁻¹⁰","−10"))
            font(p.add_run(sup), size, color).font.superscript = True
        else:
            font(p.add_run(tag), size, color, bold, sans)
    return p


def spacing(p, line, before=0, after=0, align=Align.JUSTIFY, keep=False):
    fmt = p.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = Pt(line)
    fmt.alignment = align
    fmt.keep_with_next = keep
    fmt.widow_control = True
    props = p._p.get_or_add_pPr()
    props.append(xml("snapToGrid", val="0"))
    return p


def border(p, side):
    props = p._p.get_or_add_pPr()
    edges = xml("pBdr")
    edges.append(xml(side, val="single", sz=9 if side=="bottom" else 5, space=4,
                     color=TEAL if side=="bottom" else RULE))
    props.append(edges)


def grid(doc, name, data):
    widths, rows = data
    t = doc.add_table(rows=len(rows), cols=len(widths))
    t.autofit = False
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    attr = t._tbl.tblPr
    borders = xml("tblBorders")
    for side in ("top", "bottom", "insideH", "left", "right", "insideV"):
        visible = side in ("top", "bottom", "insideH")
        borders.append(xml(side, val="single" if visible else "nil", sz=5 if side=="insideH" else 8,
                           color=RULE if side=="insideH" else "20494C"))
    attr.append(borders)
    margins = xml("tblCellMar")
    for side in ("left", "right", "top", "bottom"):
        margins.append(xml(side, type="dxa", w=44 if side in ("left", "right") else 47))
    attr.append(margins)
    for col, w in enumerate(widths):
        t.columns[col].width = Mm(168*w/100)
    for i, values in enumerate(rows):
        row = t.rows[i]
        row._tr.get_or_add_trPr().append(xml("cantSplit"))
        if i == 0:
            row._tr.get_or_add_trPr().append(xml("tblHeader"))
        for j, (cell, value) in enumerate(zip(row.cells, values, strict=True)):
            cell.width = Mm(168*widths[j]/100)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            if i == 0:
                cell._tc.get_or_add_tcPr().append(xml("shd", fill="EFF6F3"))
            left = j == 0 or (j == 1 and i > 0 and name in ("settings", "demos", "census"))
            p = spacing(cell.paragraphs[0], 14, align=Align.LEFT if left else Align.CENTER)
            size = 9.1 if name in ("branches", "settings", "budget") else 9.45
            text(p, value, size, INK, not i or not j, True)


def references(doc):
    for i, (author, title, extra, url) in enumerate(REFS, 1):
        p = spacing(doc.add_paragraph(), 12.5, before=3, align=Align.LEFT)
        p.paragraph_format.left_indent = Mm(7.7)
        p.paragraph_format.first_line_indent = Mm(-7.7)
        font(p.add_run(f"[{i}]   "), 10.6, TEAL, True)
        font(p.add_run(author+" "), 10.6)
        link = xml("hyperlink")
        link.set(qn("r:id"), p.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
        r = font(p.add_run(title), 10.6, TEAL)
        link.append(r._r)
        p._p.append(link)
        font(p.add_run(" "+extra+"."), 10.6, GRAY).italic = True


def running(doc):
    s = doc.sections[0]
    s.page_width, s.page_height = Mm(210), Mm(297)
    s.left_margin, s.right_margin = Mm(21), Mm(21)
    s.top_margin, s.bottom_margin = Mm(24), Mm(22)
    s.header_distance, s.footer_distance = Mm(11.5), Mm(11)
    for top, elem in [(True, s.header), (False, s.footer)]:
        p = spacing(elem.paragraphs[0], 12, align=Align.LEFT)
        p.style = "Normal"
        p.paragraph_format.tab_stops.clear_all()
        p.paragraph_format.tab_stops.add_tab_stop(Mm(167), WD_TAB_ALIGNMENT.RIGHT)
        if top:
            text(p, "LIBERO  ×  SmolVLA", 9, TEAL, True, True)
            text(p, "\t机器人操作学习　 /　仿真实验研究报告", 8.4, GRAY, sans=True)
        else:
            text(p, "单臂抓放的闭环评估　 /　2026.12.29\t", 8.4, GRAY, sans=True)
            p._p.append(xml("fldSimple", instr="PAGE"))
            text(p, "　/　", 8.4, GRAY, sans=True)
            p._p.append(xml("fldSimple", instr="NUMPAGES"))
        border(p, "bottom" if top else "top")


def caption(doc, value, before):
    p = spacing(doc.add_paragraph(), 13.7, 6 if before else 3, 4.5 if before else 6, keep=before)
    label, rest = value.split("　", 1)
    text(p, label+"　", 9.35, TEAL, True, True)
    text(p, rest, 9.35, GRAY, sans=True)


def document(folder, data):
    doc = Document()
    meta = doc.core_properties
    sheets, grids = pages(), tables(data)
    meta.title = sheets[0]["title"]
    meta.author = "机器人操作学习项目"
    meta.subject = "LIBERO 单任务配对研究"
    meta.comments = ""
    meta.keywords = "SmolVLA, LIBERO, ASPIRE, DAgger"
    doc.styles["Normal"].font.name = "Times New Roman"
    doc.styles["Normal"].font.size = Pt(11)
    running(doc)
    for sheet in sheets:
        idx = sheet["number"]
        dense = idx in (4, 9, 14, 17)
        spacious = idx in (1, 2, 3, 5, 6, 16)
        line, size = (18.1, 11) if dense else ((20.0, 11.6) if spacious else (19, 11.35))
        p = spacing(doc.add_paragraph(style="Heading 1"),
                    34 if idx==1 else 25, after=5 if idx==1 else 7,
                    align=Align.CENTER if idx==1 else Align.LEFT, keep=True)
        p.paragraph_format.page_break_before = idx > 1
        text(p, sheet["title"], 22.5 if idx==1 else 17, INK, True, True)
        for kind, key, value in sheet["blocks"]:
            if kind == "sub":
                p = spacing(doc.add_paragraph(style="Heading 2"), 18.6, 7.3, 2.8, Align.LEFT, True)
                text(p, value, 12.5, TEAL, True, True)
            elif kind == "p":
                body = ("•  " + value[2:]) if value.startswith("- ") else value
                p = spacing(doc.add_paragraph(), line, before=4, after=4)
                if value.startswith("- "):
                    p.paragraph_format.left_indent = Mm(4)
                text(p, body, size)
            elif kind == "fig":
                p = spacing(doc.add_paragraph(), 13, before=8, align=Align.CENTER, keep=True)
                p.paragraph_format.line_spacing = 1.0
                graphic = p.add_run().add_picture(str(folder/(key+".png")), width=Mm(165 if dense else 168))
                graphic._inline.docPr.set("descr", value)
                caption(doc, value, False)
            elif kind == "tab":
                caption(doc, value, True)
                grid(doc, key, grids[key])
            elif kind == "refs":
                references(doc)
            elif kind == "math":
                text(spacing(doc.add_paragraph(), 21, 7, 7, Align.CENTER), value, 12.9, INK)
            elif kind == "note":
                p = spacing(doc.add_paragraph(), 15.5, before=8)
                p.paragraph_format.left_indent = Mm(3)
                border(p, "left")
                text(p, "【避坑与边界】" + value, 9.5, GRAY, sans=True)
            elif kind == "intuition":
                p = spacing(doc.add_paragraph(), 15.5, before=8)
                p.paragraph_format.left_indent = Mm(3)
                border(p, "left")
                text(p, "【直觉拆解】" + value, 9.5, INK, sans=True)
            elif kind == "quiz":
                q, a = value.split("|", 1)
                p = spacing(doc.add_paragraph(), 15.5, before=8)
                p.paragraph_format.left_indent = Mm(3)
                border(p, "left")
                text(p, "【学完自检】" + q + "　参考思路：" + a, 9.5, GRAY, sans=True)
            elif kind == "keywords":
                p = spacing(doc.add_paragraph(), 15, 7, 6, Align.LEFT)
                border(p, "top")
                text(p, value, 9.4, TEAL, True, True)
            elif kind in ("deck", "meta"):
                p = spacing(doc.add_paragraph(), 20, 1, 3, Align.CENTER)
                text(p, value, 12.4 if kind == "deck" else 9, GRAY, sans=True)
    doc.save(folder/"paper.docx")
