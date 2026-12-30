"""生成 Colab 网页版笔记本和单独的 LIBERO 仿真数据包。"""
import argparse
import base64
import hashlib
import inspect
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import zipfile

from . import colab_job


def _pack(entries):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries:
            z.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def dataset_zip(destination):
    """先核验完整输入再创建文件，避免覆盖已有数据。"""
    data = _pack(colab_job.inputs(colab_job.DATA))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as out:
        out.write(data)


# 以下函数的源码直接写入笔记本，单测与网页使用同一套校验。
def _unpack_scripts(work, payload, hashes):
    with zipfile.ZipFile(BytesIO(base64.b64decode(payload, validate=True))) as z:
        if z.namelist() != list(hashes):
            raise ValueError("训练脚本清单不符，请重新下载笔记本")
        for name, expected in hashes.items():
            data = z.read(name)
            if Path(name).name != name or hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("训练脚本校验失败")
            (work / name).write_bytes(data)


def _unpack_data(work, archive, manifest):
    limit = 32 << 20
    if archive.stat().st_size > limit:
        raise ValueError("请上传不超过 32 MiB 的 LIBERO 数据包")
    names = ["packed/summary.json"] + [f"packed/ep_{i:03d}.npz" for i in range(36)]
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        if len(entries) != len(names) or {e.orig_filename for e in entries} != set(names):
            raise ValueError("数据包只允许清单和 36 条固定仿真示范")
        if sum(e.file_size for e in entries) > limit or any(
            e.file_size > 2 << 20 or stat.S_IFMT(e.external_attr >> 16) not in (0, stat.S_IFREG)
            or e.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
            for e in entries
        ):
            raise ValueError("数据包存在超限文件或不支持的类型")
        # probe 未命中时可能留下部分文件。全部通过后才替换。
        content = {}
        hashes = [manifest]
        for i, name in enumerate(names):
            data = z.read(name)
            if hashlib.sha256(data).hexdigest() != hashes[i]:
                raise ValueError(f"{name} 摘要不符")
            if i == 0:
                hashes.extend(row["sha256"] for row in json.loads(data)["episodes"])
            content[name] = data
    (work / "packed").mkdir(exist_ok=True)
    for name, data in content.items():
        (work / name).write_bytes(data)


def _check_hardware(gpu):
    cards = []
    if shutil.which("nvidia-smi"):
        info = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=15)
        if info.returncode == 0:
            cards = info.stdout.strip().splitlines()
    if gpu == "L4":
        if len(cards) != 1 or cards[0].split(",")[0].strip() not in ("NVIDIA L4", "L4"):
            raise RuntimeError(f"未分到 L4，检测结果为 {cards or '无显卡'}，已取消训练")
        print("实际显卡与总显存", cards[0])
    elif cards or os.getenv("COLAB_GPU", "0") not in ("", "0") or Path("/dev/nvidia0").exists():
        raise RuntimeError("无卡任务请在运行时设置中选择 CPU，已取消训练")


def _metrics(work, drive_root):
    result = work / "result"
    files = [result / name for name in ("metrics.jsonl", "settings.json", "stats.json", "weights.sha256")]
    setup = work / "setup.json"
    if setup.is_file():
        files.append(setup)
        info = json.loads(setup.read_bytes())
        print("环境与模型准备耗时", info["setup_s"], "秒，不含挂载、数据查找和补传。详情见指标包 setup.json")
        print(json.dumps(info, ensure_ascii=False))
    files.extend(sorted(result.glob("eval-*.npz")))
    files = [f for f in files if f.is_file()]
    if not files:
        return
    bundle = work / (work.name + "-metrics.zip")
    with zipfile.ZipFile(bundle, "x", compression=zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.name)
    if drive_root:
        target = drive_root / "runs" / bundle.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundle, target)
        print("Drive 指标包", target)
    print("实例内指标包", bundle)
    # files.download 依赖仍在运行的内核。内嵌小文件可在释放后从单元输出取回。
    from IPython.display import HTML, display
    if bundle.stat().st_size > 8 << 20:
        print("完整包超过 8 MiB，单元输出仅提供指标日志。可从 Drive 或实例文件栏取回完整包。")
        bundle = work / (work.name + "-logs.zip")
        with zipfile.ZipFile(bundle, "x", compression=zipfile.ZIP_DEFLATED) as z:
            for f in files:
                if f.suffix != ".npz":
                    z.write(f, f.name)
    if bundle.stat().st_size <= 8 << 20:
        payload = base64.b64encode(bundle.read_bytes()).decode()
        display(HTML(f'<a download="{bundle.name}" href="data:application/zip;base64,{payload}">下载 {bundle.name}</a>'))
    else:
        print("日志包仍过大，请导出带输出的笔记本保留训练日志。")


def _run(gpu, argv, scripts, hashes, manifest, prepare_only, auto_release):
    from google.colab import drive, files, runtime
    mounted = False
    try:
        _check_hardware(gpu)
        work = Path(tempfile.mkdtemp(prefix="kuavo-", dir="/content"))
        _unpack_scripts(work, scripts, hashes)
        env = dict(os.environ, SMOL_CACHE_ROOT="/content/.kuavo-smol-cache", SMOL_MODEL_SOURCE="auto",
                   SMOL_PREPARE_ONLY=str(int(prepare_only)))
        if gpu == "CPU":
            env["CUDA_VISIBLE_DEVICES"] = ""
        root = None
        probe = ["python3", "drive_cache.py", "probe"]
        if "drive" in argv:
            if not (os.path.ismount("/content/drive") and Path("/content/drive/MyDrive").is_dir()):
                drive.mount("/content/drive")
            mounted = True
            root = Path("/content/drive/MyDrive/KuavoTraining/LIBERO-SmolVLA")
        else:
            probe.append("local")
        response = subprocess.check_output(probe, cwd=work, env=env, text=True)
        print(response.strip())
        (work / "dataset-probe.json").write_text(response.splitlines()[-1])
        cache = json.loads(response.splitlines()[-1])["dataset_cache"]
        if cache == "miss":
            print("请上传本机生成的 colab-data.zip（仅含 36 条仿真示范和清单）")
            archive = work / "input.zip"
            files.upload_file(str(archive))
            _unpack_data(work, archive, manifest)
            archive.unlink()
        elif cache != "hit":
            raise RuntimeError("仿真数据缓存探测异常")
        print("工作目录", work, flush=True)
        try:
            subprocess.run(argv, cwd=work, env=env, check=True)
        finally:
            _metrics(work, root)
        print("准备完成" if prepare_only else "训练完成", flush=True)
    finally:
        try:
            if mounted and auto_release:
                drive.flush_and_unmount(timeout_ms=120000)
                print("Drive 已同步并卸载", flush=True)
        finally:
            if auto_release:
                print("正在释放运行时，请勿再次点击运行或重新连接。", flush=True)
                runtime.unassign()
            else:
                print("运行时仍在计费。完成下载后请同步 Drive 并断开连接、删除运行时。", flush=True)


def build_notebook(gpu, steps, batch, drive=True, resume=False, resume_every=400, quick=False):
    """生成纯代码笔记本，不读取本地数据、授权信息或既有任务输出。"""
    if gpu not in ("CPU", "L4"):
        raise ValueError("网页笔记本支持 CPU 和 L4")
    if any(type(v) is not bool for v in (drive, resume, quick)) or (resume and not drive):
        raise ValueError("续训需要 Google Drive，请核对选项")
    for value, maximum in ((steps, 5_000_000), (batch, 1024), (resume_every, 5_000_000)):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("请核对训练步数、批量和保存间隔")
    argv = ["bash", "colab_train.sh", str(steps), str(batch), "cpu" if gpu == "CPU" else "cuda",
            "drive" if drive else "local", "resume" if resume else "fresh", str(resume_every), "0", str(int(quick))]
    scripts = {}
    for name in colab_job.SCRIPTS:
        path = colab_job.HERE / name
        if Path(name).name != name or path.is_symlink():
            raise ValueError("脚本清单只允许本目录内的普通文件")
        scripts[name] = path.read_bytes()
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in scripts.items()}
    payload = base64.b64encode(_pack(scripts.items())).decode()
    notes = f"""# SmolVLA · LIBERO 仿真
**{gpu}　·　{steps} 步　·　批量 {batch}　·　验证 {'1 个窗口' if quick else '64 个窗口'}**

1. 新建专用运行时，选择 **{gpu}**。只运行下方单元一次，实际硬件不符会退出。
2. {'启用 Drive，授权后本实例可访问网盘。' if drive else '未启用 Drive，仅复用本实例缓存。'}缺少数据时请上传备用包。在项目根目录执行 `python3 -m pipeline.libero_smol.colab_notebook --dataset-zip runs/libero/colab-data.zip`。
3. {'续训将读取相同计划的 latest.pt。' if resume else '本次从基座开始。'}"""
    if drive:
        notes += f"断点每 {resume_every} 步及末步写入 Drive 的 `KuavoTraining/LIBERO-SmolVLA/checkpoints`，替换同计划旧断点。指标包保存在同级 `runs`。"
    else:
        notes += "关闭 Drive 时不保存续训断点。请点击单元输出中的指标包下载链接，或导出带输出的笔记本保留日志。"
    notes += """

默认完成或出错后同步并释放实例。**请勿重新连接**，在「管理会话」核对释放状态。
若要从文件栏下载完整末步权重或在同一台机器复用环境，运行前取消勾选 `auto_release`，完成后自行断开并删除运行时，期间持续计费。
`prepare_only` 仅准备环境、数据和模型，部署时间和来源见指标包的 `setup.json`。"""
    code = """# @title 单次执行 · 可选仅准备环境与缓存
prepare_only = False  # @param {type:"boolean"}
auto_release = True  # @param {type:"boolean"}

import base64, hashlib, json, os, shutil, stat, subprocess, tempfile, zipfile
from io import BytesIO
from pathlib import Path

"""
    for helper in (_unpack_scripts, _unpack_data, _check_hardware, _metrics, _run):
        code += inspect.getsource(helper) + "\n"
    code += f"_run({gpu!r}, {argv!r}, {payload!r}, {hashes!r}, {colab_job.MANIFEST!r}, prepare_only, auto_release)\n"
    metadata = {"kernelspec": {"name": "python3", "display_name": "Python 3"}, "colab": {"provenance": []}}
    if gpu == "L4":
        metadata.update(accelerator="GPU")
        metadata["colab"]["gpuType"] = gpu
    cells = [
        dict(id="guide", cell_type="markdown", metadata={"id": "guide"}, source=notes.splitlines(True)),
        dict(id="train", cell_type="code", metadata={"id": "train", "cellView": "form"},
             execution_count=None, outputs=[], source=code.splitlines(True)),
    ]
    return json.dumps(dict(nbformat=4, nbformat_minor=5, metadata=metadata, cells=cells), ensure_ascii=False).encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-zip", type=Path, required=True, help="新建备用数据 ZIP")
    dataset_zip(parser.parse_args().dataset_zip)
