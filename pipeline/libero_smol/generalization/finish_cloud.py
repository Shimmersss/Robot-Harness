"""在 Colab 本机逐回合生成可下载的原始双视角录像，并在封存后更新私有 Drive。"""

from __future__ import annotations
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

import contactmap
import ingest
import movie
import protocol as p
import restore
import vault

CLOUD = Path("vault")
OUT = Path("study")
WORK = Path("media-work")


def stage(file, name=None):
    file = Path(file)
    p.require(
        os.path.ismount("/content/drive")
        and (CLOUD / "inputs/protocol.json").is_file(),
        "云盘未就绪",
    )
    return vault.stage(file, CLOUD / (name or file))


def make(env, key):
    raw = Path("results") / (key + ".npz")
    dst = Path("movie") / (key + ".mp4")
    try:
        proof = movie.render(env, raw, dst, hardware=True)
    except (BrokenPipeError, RuntimeError, subprocess.CalledProcessError):
        # 部分运行时没有 NVENC。编码器失败时用同分辨率的软件 H.264 重做。
        proof = movie.render(env, raw, dst)
    contact = contactmap.inspect(env.sim, raw)
    p.require(proof["movie_sha256"] == contact["states"], "帧数据不同")
    return contact


def seal(group, records):
    receipt = Path("saved") / (group + ".json")
    proof = p.read(receipt)
    ingest.check_proof(Path("."), group, proof)
    for k, sha in proof["hashes"].items():
        p.require(p.digest(k) == sha, "云端接收原始回合时摘要不符")
    p.write(f"saved/contacts-{group}.json", records)
    summary = ingest.verify_footage(Path("."), group)
    print("解码", group, summary, flush=True)
    hashes = {}
    for key in records:
        m = Path("movie") / (key + ".mp4")
        dest = Path("study") / m
        hashes[str(dest)] = stage(m, dest)
        p.require(
            hashes[str(dest)] == p.read(m.with_suffix(".json"))["video_sha256"],
            "视频摘要异常",
        )
    for kind in ("decoded", "contacts"):
        f = Path("saved") / f"{kind}-{group}.json"
        hashes["study/" + str(f)] = stage(f, OUT / f)
    media = Path("saved") / f"media-{group}.tar"
    with tarfile.open(media, "w") as tf:
        for key in records:
            tf.add(Path("movie") / (key + ".json"), recursive=False)
    hashes[str(media)] = stage(media)
    f = Path("saved") / f"study-{group}.json"
    p.write(f, hashes)
    stage(f, OUT / "checks" / (group + ".json"))
    print("云盘核对", group, len(hashes), flush=True)


def summary(groups):
    data = []
    for g in groups:
        for tags in p.group_keys(g):
            key = p.key(*tags)
            r = p.read("results/" + key + ".json")
            data.append(
                [
                    key,
                    r["model"],
                    r["scene"],
                    r["test"],
                    r["move"],
                    r["seed"],
                    r["steps"],
                    int(r["success"]),
                    int(r["stable"]),
                    int(r["released"]),
                    r["peak"],
                    r["movie_sha256"],
                ]
            )
    csvname = OUT / "scores.csv"
    with csvname.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "key",
                "model",
                "scene",
                "condition",
                "movement",
                "seed",
                "steps",
                "hit",
                "stable",
                "released",
                "peak_m",
                "state_sha256",
            ]
        )
        w.writerows(data)
    stage(csvname)
    results = []
    for m in p.ARMS:
        counts = []
        for test in ("native", "far", "all"):
            sub = [r for r in data if r[1] == m and (test == "all" or r[3] == test)]
            n = len(sub)
            s = sum(x[9] for x in sub)
            counts.append(f"{s}/{n} · {s / n:.1%}" if n else "待完成")
        results.append(
            "<tr><th>"
            + p.TITLES[m]
            + "</th>"
            + "".join(f"<td>{i}</td>" for i in counts)
            + "</tr>"
        )
    title = "配对复测完成" if len(groups) == 36 else "配对复测进行中"
    report = OUT / "overview.html"
    report.write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>RECAP · {title}</title>
    <style>body{{font:17px/1.75 system-ui;max-width:960px;margin:auto;padding:3vw;color:#112f39;background:#f9f8f2}}h1{{line-height:1.18}}table{{width:100%;border-collapse:collapse}}td,th{{padding:12px 4px;text-align:left;border-bottom:1px solid #ccd6d2}}a,b{{color:#006857}}small{{color:#405c69}}</style>
    <small>LIBERO　/　SMOLVLA　/　RECAP</small><h1>奶酪和篮子换个位置，还能放稳吗？</h1>
    <p><b>{title} · {len(data):,} / 1,440 回合</b></p>
    <table><tr><th>冻结检查点</th><th>常规新摆位</th><th>远移新摆位</th><th>合计</th></tr>{"".join(results)}</table>
    <p>表中按稳定放手计分。命中后保持一秒，最后半秒每一步都须满足任务、奶酪接触篮子且脱离夹爪。所有检查点均完成后再作排名。未完成阶段的样本可能不平衡。</p>
    <p>每个场景生成常规与远移两种布局，各跑五个推理种子。场景才是独立比较单位。全程冻结参数，无老师接管。A 与 B 的标签、条件省略率也不同，不能把两者差距只归于可训练参数量。</p>
    <p><a href="scores.csv">下载逐回合得分</a>　完整录像在 movie 目录，按模型、场景、摆位与种子命名。左为外部视野，右为腕部相机。下载整个 study 目录后可用相对路径打开。</p></html>""")
    stage(report)
    print("原始成绩已保存", len(data), flush=True)


def readback_alive():
    try:
        os.kill(int(Path("oldmovies.pid").read_text()), 0)
    except (OSError, ValueError):
        return False
    return True


def check_old_movies(groups):
    """旧录像由 continue_run.sh 在后台回读，交付前等它结束并逐条核对原片。"""
    if not groups:
        return
    if not Path("oldmovies.pid").is_file() and not Path("oldmovies.exit").is_file():
        # 首台实例原地重启时不经过 continue_run.sh，没有后台回读，在这里补做。
        restore.fetch_movies(Path("."), CLOUD)
        Path("oldmovies.exit").write_text("0\n")
    # 先看进程再读退出码，避免把刚好结束的正常回读当成中断。
    while True:
        alive = readback_alive()
        done = Path("oldmovies.exit")
        code = done.read_text().strip() if done.is_file() else ""
        if code:
            break
        p.require(alive, "旧录像回读中途退出")
        time.sleep(3)
    p.require(code == "0", "旧录像回读失败")
    for group in groups:
        p.require(
            Path(f"saved/{group}.movies-ready").is_file(), group + " 旧录像未回读"
        )
        checks = p.read(f"saved/study-{group}.json")
        for tags in p.group_keys(group):
            name = f"movie/{p.key(*tags)}.mp4"
            p.require(
                Path(name).is_file() and p.digest(name) == checks["study/" + name],
                name + " 旧录像缺失或摘要不符",
            )


def run():
    OUT.mkdir(exist_ok=True)
    WORK.mkdir(exist_ok=True)
    p.require(
        p.digest(CLOUD / "inputs/protocol.json") == p.digest("inputs/protocol.json"),
        "远端方案不一致",
    )
    env = movie.world()
    sealed = []
    verified = p.read("restored.json")["videos"] if restore.archived(Path(".")) else {}
    try:
        for group in p.pack_order():
            if group in verified:
                p.require(
                    p.digest(f"saved/study-{group}.json") == verified[group],
                    group + " 已恢复的录像清单发生变化",
                )
                sealed.append(group)
                continue
            records = {}
            for tags in p.group_keys(group):
                key = p.key(*tags)
                while not Path("results", key + ".json").is_file():
                    if Path("evaluate.exit").exists():
                        raise RuntimeError("评测在预期回合之前结束")
                    time.sleep(3)
                records[key] = make(env, key)
            while not (CLOUD / "saved" / (group + ".json")).exists():
                if Path("evaluate.exit").exists():
                    raise RuntimeError("封存未完成")
                time.sleep(2)
            seal(group, records)
            sealed.append(group)
            if Path("enrich.py").is_file():
                proc = subprocess.run(
                    [sys.executable, "-B", "enrich.py", str(len(sealed))], check=False
                )
                print("增补结果", proc.returncode, flush=True)
                if len(sealed) == len(list(p.pack_order())):
                    proc.check_returncode()
        while not Path("evaluate.exit").is_file():
            time.sleep(2)
        p.require(Path("evaluate.exit").read_text().strip() == "0", "评测未正常完成")
        event = json.loads(Path("progress.jsonl").read_text().splitlines()[-1])
        p.require(event["event"] == "done" and event["trials"] == 1440, "最终记录有误")
        for _ in range(120):
            if (
                Path("raw-ready.json").is_file()
                and (CLOUD / "raw-ready.json").is_file()
            ):
                break
            time.sleep(1)
        p.require(
            (CLOUD / "raw-ready.json").is_file()
            and (CLOUD / "study/analysis.json").is_file()
            and p.read(CLOUD / "study/analysis.json")["n"] == event["trials"],
            "末版汇总缺失",
        )
        check_old_movies([g for g in sealed if g in verified])
        p.write(
            "delivery.json",
            dict(
                completed=time.time(),
                groups=sealed,
                episodes=1440,
                protocol=p.digest("inputs/protocol.json"),
                videos=sum(
                    len(p.read(f"saved/decoded-{g}.json")["hashes"]) for g in sealed
                ),
            ),
        )
        stage("delivery.json")
        print("已确认 1440 回合与全部录像", flush=True)
    finally:
        env.close()
    # 同一运行时的笔记本负责把 Drive 缓冲落盘、卸载并释放。短暂留出本地取回最后一包的时间。
    time.sleep(150)
    Path("pull.ok").touch()


if __name__ == "__main__":
    run()
