"""合订历史实验与本轮评测。保留原文、原页码，增加导读和 PDF 导航。"""

import argparse
import json
from pathlib import Path

import fitz


PART_A = [
    "让夹爪把盒子放稳",
    "感知、动作与下一次观察",
    "ASPIRE 示范与 DAgger 纠错",
    "示范的数量与构成",
    "同一条训练轨迹与训练步数",
    "预测动作块与重看时机",
    "每次执行多少步、采样多少组",
    "最后半秒的松手检查",
    "实验边界与原始证据",
]
PART_B = [
    "强化学习要更新多少参数",
    "核心结果与动作干预",
    "配对比较与一次手算",
    "逐个初态核查结果",
    "抬升与搬运失误",
    "微调的共同起点",
    "示范误差与闭环表现",
    "PPO 和 RECAP 如何使用经验",
    "优势计算与奖励误判",
    "RECAP A 和 B 的三组对照",
    "参数、显存、耗时与费用",
    "复现与实验边界",
]


def merge(root, preview=False):
    staging = root / "staging"
    files = [
        staging / "front.pdf",
        root.parent / "study-20261229/report.pdf",
        root / "report.pdf",
    ]
    source = [fitz.open(p) for p in files]
    expected = [1, len(PART_A), len(PART_B)]
    if [len(d) for d in source] != expected:
        raise ValueError("合订前请检查每篇的分页")
    if not preview and "进度快照" in source[2][0].get_text():
        raise ValueError("正式合订本不能含进度稿")
    target = (staging if preview else root) / "handbook.pdf"
    out = fitz.open()
    for doc in source:
        if any(
            not a.get("uri", "").startswith("https://")
            for pg in doc
            for a in pg.get_links()
        ):
            raise ValueError("源 PDF 带有本地链接")
        out.insert_pdf(doc)
    cover = out[0]
    links = json.loads((staging / "front.json").read_text())
    if [row[0] for row in links] != [2, 4, 7, 11, 15, 18, 21]:
        raise ValueError("导读目录与预期不一致")
    for number, x, y, w, h in links:
        rect = fitz.Rect(x, y, x + w, y + h) * 0.75
        if not cover.get_textbox(rect).strip():
            raise ValueError("目录位置不符")
        cover.insert_link(
            dict(
                kind=fitz.LINK_GOTO,
                page=number - 1,
                to=fitz.Point(0, 0),
                **{"from": rect},
            )
        )
    toc = [[1, "导读　从示范到强化学习", 1]]
    for title, offset, part in [
        ("上篇　示范、纠错与执行频率", 2, PART_A),
        ("下篇　全量微调与强化学习", 11, PART_B),
    ]:
        toc.append([1, title, offset])
        for i, chapter in enumerate(part):
            toc.append([2, f"{i + 1:02d}　{chapter}", offset + i])
    out.set_toc(toc)
    out.set_metadata(
        dict(
            title="从示范到强化学习 · SmolVLA 抓放实验合订本",
            subject="LIBERO-Object 单臂夹爪仿真实验",
        )
    )
    tmp = staging / "handbook.tmp.pdf"
    out.save(tmp, garbage=3, deflate=True)
    out.close()
    with fitz.open(tmp) as book:
        assert len(book) == sum(expected) and book.get_toc() == toc
        assert [a["page"] + 1 for a in book[0].get_links()] == [q[0] for q in links]
        for i, original in enumerate(page for doc in source for page in doc):
            copied = book[i]
            assert original.get_text() == copied.get_text()
            assert (
                original.get_pixmap(matrix=fitz.Matrix(0.7, 0.7)).digest
                == copied.get_pixmap(matrix=fitz.Matrix(0.7, 0.7)).digest
            )
        print("合订核对", len(book), "页", len(toc), "个书签", len(links), "个目录跳转")
    tmp.replace(target)
    for doc in source:
        doc.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("--preview", action="store_true")
    args = cli.parse_args()
    merge(args.root, args.preview)
