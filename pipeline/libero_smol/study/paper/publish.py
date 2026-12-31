"""生成离线教程与论文阅读版，用本机 Chrome 输出 PDF 及 Word 所需的插图。"""
import argparse
from html import escape
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .analyze import read, check
from .elements import REFS, SRC, pages, tables
from .figures import figures


def inline(t):
    safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(t))
    safe = re.sub(r"`([^`]+)`", r"<code>\1</code>", safe)
    return re.sub(r"\[(\d+)\]", r'<sup><a href="#ref\1">[\1]</a></sup>', safe)


def caption(t):
    k, rest = t.split("　", 1)
    return f"<b>{escape(k)}</b>{escape(rest)}"


def render_blocks(blocks, grids, charts):
    out, bullets = [], []
    def flush():
        if bullets:
            out.append('<ul class="bullets">' + "".join(f"<li>{inline(x)}</li>" for x in bullets) + "</ul>")
            bullets.clear()
    for block in blocks:
        kind, key, txt = block
        if kind == "p" and txt.startswith("- "):
            bullets.append(txt[2:])
            continue
        flush()
        if kind in ("sub", "p"):
            tag = "h3" if kind == "sub" else "p"
            out.append(f"<{tag}>{inline(txt)}</{tag}>")
        elif kind == "fig":
            out.append(f'<figure data-fig="{key}"><div class="scroll" tabindex="0"><div class="graph">{charts[key]}</div></div>'
                       f'<figcaption>{caption(txt)}</figcaption></figure>')
        elif kind == "tab":
            widths, rows = grids[key]
            header = "".join(f'<col style="width:{w}%">' for w in widths)
            body = []
            for i, row in enumerate(rows):
                tag = "td" if i else "th"
                cells = "".join(f"<{tag}>{escape(x)}</{tag}>" for x in row)
                body.append(f"<tr>{cells}</tr>")
            out.append(f'<div class="tbl" data-table="{key}"><div class="cap" id="t-{key}">{caption(txt)}</div>'
                       f'<div class="scroll" tabindex="0"><table aria-labelledby="t-{key}"><colgroup>{header}</colgroup>'
                       + "".join(body)+"</table></div></div>")
        elif kind == "refs":
            items = [f'<div class="ref" id="ref{i}"><span>[{i}]</span>{escape(author)} '
                     f'<a href="{url}">{escape(title)}</a> <i>{escape(extra)}.</i></div>'
                     for i, (author, title, extra, url) in enumerate(REFS, 1)]
            out.append('<div class="refs">'+"".join(items)+'</div>')
        elif kind == "quiz":
            q, a = txt.split("|", 1)
            out.append(f'<div class="quiz is-hidden"><div class="quiz-q"><span>{inline(q)}</span>'
                       f'<button type="button" class="quiz-toggle" aria-expanded="false">点我看思路</button></div>'
                       f'<div class="quiz-a">{inline(a)}</div></div>')
        else:
            check(kind in ("deck", "meta", "keywords", "math", "note", "intuition"), f"未知段落 {kind}")
            out.append(f'<div class="{kind}">{inline(txt)}</div>')
    flush()
    return "".join(out)


def html(out, data):
    sheets = pages()
    charts, grids = figures(out, data), tables(data)
    check(set(charts) == {b[1] for s in sheets for b in s["blocks"] if b[0] == "fig"}, "图表引用不一致")
    check(set(grids) == {b[1] for s in sheets for b in s["blocks"] if b[0] == "tab"}, "表格引用不一致")
    title = sheets[0]["title"]
    nav, article = [], []
    for page in sheets:
        i = page["number"]
        short = re.sub(r"^(?:[0-9.]+|附录 [AB])　", "", page["title"]) if i > 1 else "先看全局：学什么与结论"
        nav.append(f'<a href="#s{i}" data-sec="s{i}"><em>{i:02d}</em><span>{short}</span></a>')
        heading = "h1" if i == 1 else "h2"
        content = render_blocks(page["blocks"], grids, charts)
        article.append(f"""<section id="s{i}">
<header><span>LIBERO　×　SmolVLA</span><span>{page["tag"]}</span></header>
<div class="copy"><{heading}>{page["title"]}</{heading}>{content}</div>
<footer><span>VLA 闭环实战教程　/　2026.12.29</span><button type="button" class="done-btn" data-done="s{i}">标记已看懂</button><b>{i:02d}　/　{len(sheets)}</b></footer>
</section>""")
    styles = (SRC/"paper.css").read_text(encoding="utf-8")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{styles}</style></head><body>
<div class="headbar"><a href="index.html">← 交互学习报告</a><b>VLA 闭环调试实战教程</b>
<div><a href="index.html#studio">录像对照</a><a download href="paper.docx">Word</a>
<a class="primary" download href="paper.pdf">教程 PDF</a></div></div>
<main class="layout"><aside>
<div class="study-box"><div class="study-head"><span>学习打卡</span><b id="study-count">0 / {len(sheets)}</b></div>
<div class="study-bar"><i id="study-fill"></i></div></div>
<nav aria-label="教程目录"><strong>课程目录</strong>{''.join(nav)}</nav>
<details class="cheat"><summary>符号与代号速查</summary><dl>
<dt>H / h / K</dt><dd>H：一次预测 32 步；h：走几步重看画面；K：同帧抽几组取平均</dd>
<dt>R1 – R4</dt><dd>四轮迭代：普通 / 加恢复 / 加接管重训 / R2 轻续训 10%</dd>
<dt>A – H</dt><dd>A–E 锁 1,200 步换数据；E–H 锁千条数据加步数至 2 万</dd>
<dt>n₀₁ / n₁₀</dt><dd>改方案后救回的对数 / 反被改坏的对数</dd>
<dt>首次入篮 vs 严格放置</dt><dd>一触发判定即停 vs 保持 1 秒且末半秒碰篮并彻底松手</dd>
</dl></details>
<div class="data"><a download href="paper-pairs.csv">配对分析表 CSV</a><a download href="episodes.csv">912 回合明细 CSV</a>
<a download href="paper-statistics.json">统计与制图 JSON</a></div></aside>
<article>{''.join(article)}</article></main>
<script>
const sections = Array.from(document.querySelectorAll("section"))
const toc = Array.from(document.querySelectorAll("nav a"))
const headbar = document.querySelector(".headbar")
function mark() {{
  const k = sections.reduce((j,s,i)=>s.getBoundingClientRect().top<innerHeight*.35?i:j,0)
  toc.forEach((el,i)=>el.classList.toggle("active",i===k))
  const max = Math.max(1, document.documentElement.scrollHeight - innerHeight)
  headbar.style.setProperty("--progress", Math.min(100, Math.max(0, scrollY/max*100)).toFixed(1)+"%")
}}
document.addEventListener("scroll", mark, {{passive:true}})
mark()

document.querySelectorAll(".quiz-toggle").forEach(btn=>{{
  btn.addEventListener("click", ()=>{{
    const box = btn.closest(".quiz")
    const hidden = box.classList.toggle("is-hidden")
    btn.setAttribute("aria-expanded", String(!hidden))
    btn.textContent = hidden ? "点我看思路" : "收起思路"
  }})
}})

const KEY = "smolvla_tutorial_done_v1"
let learned = new Set()
try {{ learned = new Set(JSON.parse(localStorage.getItem(KEY) || "[]")) }} catch {{}}
function syncDone() {{
  document.querySelectorAll(".done-btn").forEach(btn=>{{
    const ok = learned.has(btn.dataset.done)
    btn.classList.toggle("is-done", ok)
    btn.textContent = ok ? "✓ 这节看懂了" : "标记已看懂"
  }})
  toc.forEach(a=>a.classList.toggle("learned", learned.has(a.dataset.sec)))
  const count = document.getElementById("study-count")
  const fill = document.getElementById("study-fill")
  if (count) count.textContent = learned.size + " / " + sections.length
  if (fill) fill.style.width = (learned.size / sections.length * 100).toFixed(1) + "%"
}}
document.querySelectorAll(".done-btn").forEach(btn=>{{
  btn.addEventListener("click", ()=>{{
    const id = btn.dataset.done
    if (learned.has(id)) learned.delete(id); else learned.add(id)
    try {{ localStorage.setItem(KEY, JSON.stringify([...learned])) }} catch {{}}
    syncDone()
  }})
}})
syncDone()
</script></body></html>"""


def publish(out, measured=False):
    data = read(out/"paper-statistics.json")
    content = html(out, data)
    with TemporaryDirectory(dir=out, prefix=".paper-") as work:
        folder = Path(work)
        (folder/"paper.html").write_text(content, encoding="utf-8")
        subprocess.run(["node", str(SRC/"print.cjs"), str(folder), *(["--measure"] if measured else [])], check=True)
        if measured:
            return
        from .word import document
        document(folder, data)
        for name in ("paper.pdf", "paper.docx", "paper.html"):
            (folder/name).replace(out/name)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--measure", action="store_true")
    args = cli.parse_args()
    publish(args.out.resolve(), args.measure)
