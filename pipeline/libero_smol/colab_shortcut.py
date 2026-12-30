"""Mac 一键启动与 Colab 网页备用入口。打开网页或导出笔记本不会分配算力。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, Request

from . import colab_job, colab_notebook

ROOT = Path(__file__).resolve().parents[2]
SHORTCUTS = ROOT / "runs" / ".platform" / "colab-l4"
COLAB = "https://colab.research.google.com"


def options(resume=False):
    return dict(gpu="L4", steps=200, batch=12, drive=True, resume=resume, resume_every=100, quick=False)


def notebook(resume):
    data = colab_notebook.build_notebook(**options(resume))
    digest = hashlib.sha256(data).hexdigest()
    kind = "resume" if resume else "train"
    return data, digest, SHORTCUTS / f"SmolVLA-L4-200-{kind}.ipynb"


def export(resume):
    data, _, path = notebook(resume)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def file_id(url):
    address = urlsplit(url)
    if address.scheme != "https" or address.netloc != "colab.research.google.com":
        raise ValueError("请填写 Colab 中打开该笔记本后的网址")
    match = re.fullmatch(r"/(?:u/\d+/)?drive/([A-Za-z0-9_-]{10,160})", address.path)
    if not match:
        raise ValueError("请填写已保存到 Google Drive 的 Colab 笔记本网址")
    return match[1]


def bind(resume, url):
    from web.job_runner import atomic_json

    data, digest, path = notebook(resume)
    if not path.is_file() or path.read_bytes() != data:
        raise ValueError("请先导出并上传当前版本的笔记本再绑定")
    atomic_json(path.with_suffix(".local.json"), dict(sha256=digest, file_id=file_id(url)))


def saved_link(resume):
    _, digest, path = notebook(resume)
    try:
        entry = json.loads(path.with_suffix(".local.json").read_text())
        if entry["sha256"] == digest and re.fullmatch(r"[A-Za-z0-9_-]{10,160}", entry["file_id"]):
            return COLAB + "/drive/" + entry["file_id"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def open_web(resume=False):
    url = saved_link(resume)
    if not url:
        path = export(resume)
        print(f"已生成 {path.name}，请在网页中上传访达选中的笔记本。", flush=True)
        subprocess.run(["/usr/bin/open", "-R", str(path)], check=True)
        url = COLAB + "/"
    else:
        print("已找到相同版本的 Drive 笔记本，在 Colab 网页点击运行即可。", flush=True)
    subprocess.run(["/usr/bin/open", url], check=True)


def request_job(resume):
    from web import launch

    body = json.dumps(dict(template="colab_smol", one_click=True, **options(resume))).encode()
    client = build_opener(ProxyHandler({}))

    def post(route):
        request = Request(launch.URL + "/api/" + route, data=body, headers={"Content-Type": "application/json"})
        try:
            with client.open(request, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RuntimeError(json.loads(exc.read()).get("error", "训练台提交失败")) from None

    # 不向仍在运行的旧版服务提交，否则它会忽略 one_click。
    if "--one-click" not in post("preview")["argv"]:
        raise RuntimeError("请先用关闭训练台.command 关闭旧版服务，再双击本入口。未提交任务。")
    job = post("start")["job"]
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-colab_smol_[a-f0-9]{8}", job["id"]):
        raise RuntimeError("未能读取本机任务编号，请先在训练台核对任务，避免重复提交。")
    return job["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", action="store_true", help="从同配置断点继续")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="只做本机参数检查")
    action.add_argument("--web", action="store_true", help="直接打开网页版")
    action.add_argument("--export", action="store_true", help="只生成本机笔记本")
    action.add_argument("--bind", metavar="URL", help="为当前版本保存网页版笔记本地址")
    args = parser.parse_args()
    if args.export:
        print(export(args.resume))
        return
    if args.bind:
        bind(args.resume, args.bind)
        print("已保存本机快捷链接。")
        return
    if args.web:
        open_web(args.resume)
        return
    if args.check:
        from web import jobs, storage
        _, argv, _, params = jobs.build_command(
            storage.load_config(), dict(template="colab_smol", one_click=True, **options(args.resume))
        )
        if "--one-click" not in argv or not os.access(colab_job.CLI, os.X_OK):
            raise RuntimeError("请检查训练台版本和 Google Colab CLI 安装情况")
        print(json.dumps(params, ensure_ascii=False))
        print("网页版已绑定" if saved_link(args.resume) else "网页版将生成本地上传文件")
        return

    from web import launch
    print("正在提交 Colab L4 训练，分配后消耗计算单元。请保持 Mac 联网并按提示授权 Drive。", flush=True)
    launch.ensure_running()
    job_id = request_job(args.resume)
    print("本机任务", job_id, flush=True)
    url = launch.URL + "/?localJob=" + job_id + "#jobs"
    if subprocess.run(["/usr/bin/open", url]).returncode:
        raise RuntimeError(f"任务已提交，请在浏览器打开 {url} 查看进度。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
