"""从总表独立核对组合计数和整簇区间，核对三种出版物的页、图、表、文献与数据引用。"""
import argparse
from collections import Counter
from hashlib import sha256
import math
from pathlib import Path
import re
from zipfile import ZipFile

from docx import Document
import fitz
import numpy as np

from .analyze import BG, CELLS, FLAGS, METRICS, check, read, read_table
from .elements import REFS, pages, tables
from .publish import html


def limits(v):
    # 每个背景有六次观测。把可能为负的差值平移到非负数，以多项式幂独立求重抽分布。
    check(len(v) == 14, "背景数变化")
    poly = np.polynomial.Polynomial(np.bincount(np.array(v)+6, minlength=13).astype(object))
    mass = np.cumsum((poly**14).coef)
    check(mass[-1] == 14**14, "总质量不符")
    return [(next(i for i, n in enumerate(mass) if int(n)*40 >= u*14**14)-84)*100/84 for u in (1, 39)]


def comparison(table, data, pairs):
    keys = sorted((i, layout, s) for i in BG for layout in ("邻近 A", "邻近 B") for s in (42, 27182, 31415))
    vectors = {}
    for name in CELLS:
        model, h, k = name.split("/")
        rows = {(int(v["编号"]), v["摆位集"], int(v["推理种子"])): v for v in table
                if v["摆位集"].startswith("邻近") and v["模型"] == model
                and v["计划"] == "h"+h and v["采样组数"] == k}
        check(sorted(rows) == keys, "邻近回合缺失")
        for m, label in zip(METRICS, FLAGS, strict=True):
            vector = np.array([int(rows[key][label]) for key in keys])
            vectors[(name, label)] = vector
            item = data["cells"][name][m]
            totals = vector.reshape(14, 6).sum(axis=1)
            check(item["total"] == vector.sum() and totals.tolist() == item["by_bg"] and
                  np.allclose(limits(totals), item["interval"]), "单条件区间不符")
    check(len(pairs) == 20 and len({tuple(list(p.values())[:3]) for p in pairs}) == 20, "配对表行数不符")
    for row in pairs:
        a, b, k, *values = list(row.values())
        x, y = vectors[a, k], vectors[b, k]
        counts = Counter(zip(x, y, strict=True))
        expected = [sum(x), sum(y), counts[1, 1], counts[0, 1], counts[1, 0], counts[0, 0]]
        check(list(map(int, values[:6])) == expected, "配对表计数有误")
        v = (y-x).reshape(14, 6).sum(axis=1)
        check(v.tolist() == list(map(int, values[-14:])), "背景增减有误")
        drop = (sum(v)-v)*100/78
        vals = [sum(v)*100/84, *limits(v), min(drop), max(drop)]
        check(all(math.isclose(float(x), y, abs_tol=5.1e-5) for x, y in zip(values[6:11], vals, strict=True)),
              "配对差值、区间或去一背景范围有误")
        item = data["pairs"][f"{CELLS.index(a)}-{CELLS.index(b)}"][METRICS[FLAGS.index(k)]]
        check(np.allclose(limits(v), item["interval"]) and item["by_bg"] == v.tolist(), "图表数据不符")


def cell_value(cell):
    # Word 以字符属性表示上下标。还原为正文数据表里的 Unicode 字符后逐格比较。
    result = []
    for para in cell.paragraphs:
        for run in para.runs:
            if run.font.superscript:
                result.append(run.text.translate(str.maketrans("−10", "⁻¹⁰")))
            elif run.font.subscript:
                result.append(run.text.translate(str.maketrans("012", "₀₁₂")))
            else:
                result.append(run.text)
    return "".join(result)


def hanzi(v):
    return "".join(re.findall(r"[一-龥]", v))


def verify(out):
    data = read(out/"paper-statistics.json")
    for f in (out/"episodes.csv", out/"evidence.json", out.parent/"smol-cadence-20261229/trials.csv"):
        check(data["inputs"][f.name] == sha256(f.read_bytes()).hexdigest(), "数据已更新，请重新计算")
    comparison(read_table(out/"episodes.csv"), data, read_table(out/"paper-pairs.csv"))
    check((out/"paper.html").read_text(encoding="utf-8") == html(out, data), "网页或图表未刷新")
    urls = {v[3] for v in REFS}
    pdf = fitz.open(out/"paper.pdf")
    doc = Document(out/"paper.docx")
    manual = pages()
    check(len(pdf) == len(manual) and len(doc.inline_shapes) == 13 and len(doc.tables) == 14, "页、图或表数量不符")
    check(sum(len(p.get_images()) for p in pdf) == 12, "PDF 缺原始画面")
    check({link.get("uri") for p in pdf for link in p.get_links() if link.get("uri")} == urls, "PDF 文献链接缺失")
    check({rel.target_ref for rel in doc.part.rels.values() if rel.is_external} == urls, "Word 文献链接缺失")
    grids = tables(data)
    def tidy(s):
        return re.sub(r"\s|\*\*", "", s)
    i = 0
    for s, p in zip(manual, pdf, strict=True):
        body = tidy(p.get_text())
        check(tidy(s["title"]) in body and "\ufffd" not in body, "检查 PDF 页标题或缺字")
        for kind, key, value in s["blocks"]:
            if kind == "tab":
                lines = [[cell_value(c) for c in row.cells] for row in doc.tables[i].rows]
                check(lines == grids[key][1], f"Word 第 {i+1} 表与计算结果不符")
                i += 1
            if kind in ("p", "note", "intuition", "quiz", "sub", "tab", "fig"):
                check(hanzi(value) in hanzi(body), f"PDF 第 {s['number']} 页有缺文")
    protected = (b"file://", b"/Users/", b"/home/", b"/Volumes/")
    with ZipFile(out/"paper.docx") as z:
        blobs = [z.read(n) for n in z.namelist() if n.endswith((".xml", ".rels"))]
    blobs += [f.read_bytes() for f in out.glob("paper*") if f.is_file()]
    check(not any(tag in buf for tag in protected for buf in blobs), "出版物含本机路径")
    print("单条件 20 个区间与 20 行配对表经独立核对。18 页、13 图、14 表、9 篇文献与公开路径检查通过。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    verify(parser.parse_args().out)
