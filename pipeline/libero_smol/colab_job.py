"""训练台本机队列中的 Colab LIBERO 任务。只传固定实验输入。"""
import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
SCRIPTS = ("train.py", "colab_train.sh", "drive_cache.py", "colab_env.py", "colab-lock.json")
CACHE_ROOT = "/content/.kuavo-smol-cache"
DATA = HERE.parents[1] / "runs/libero/smol-first-20261229/packed"
MANIFEST = "04dddca29d23bac4d5c27c4b15eda0c5fe858929f82f7729099b9b8f780906cd"
CLI = shutil.which("colab") or str(Path.home() / ".local/bin/colab")


def inputs(root):
    manifest = (root / "summary.json").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("请使用 LIBERO 第一轮仿真清单")
    yield "packed/summary.json", manifest
    for i, row in enumerate(json.loads(manifest)["episodes"]):
        name = f"ep_{i:03d}.npz"
        blob = (root / name).read_bytes()
        if hashlib.sha256(blob).hexdigest() != row["sha256"]:
            raise ValueError(f"{name} 摘要不符")
        yield "packed/" + name, blob


class AllocationUnavailableError(RuntimeError):
    """申请被明确拒绝。超时和不确定状态不能直接转到网页。"""


def cli(*args):
    # OAuth 提示和远端标识不写入训练日志。
    result = subprocess.run([CLI, *args], stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=120, env={**os.environ, "NO_COLOR": "1",
                                            "COLAB_CLI_REQUEST_TIMEOUT": "45",
                                            "COLAB_CLI_ASSIGN_RETRIES": "0"})
    if result.returncode:
        message = result.stdout + result.stderr
        unavailable = (
            ("HTTP 503", "HTTP 503，后端暂时无法分配，可稍后重试或改选卡型"),
            ("Allocation refused", "并发、配额或当前容量受限"),
            ("rejected accelerator", "该卡型被拒绝，请核对账号资格"),
        )
        reason = next((label for pattern, label in unavailable if pattern in message), None)
        if reason and args[0] == "new":
            raise AllocationUnavailableError(f"colab new 失败，{reason}")
        if "timed out" in message:
            reason = "超时，请先运行 colab sessions 核对是否仍在计费"
        raise RuntimeError(f"colab {args[0]} 失败，{reason or '请在本机终端检查 colab usage、登录状态及配额'}")
    return result.stdout


def usage(text):
    return {key: float(text.split(label, 1)[1].split()[0].split("/")[0])
            for key, label in (("balance", "Current balance:"), ("cu_h", "Usage rate:"),
                               ("active", "Active assignments:"))}


def speed(rows, batch):
    base = next(r for r in rows if r["step"] == 0 and "validation" in r)
    elapsed = 0
    last = None
    for r in rows:
        if "loss" in r:
            last = r
        elif "validation" in r and last and last["step"] > base["step"]:
            elapsed += last["elapsed_s"] - base["elapsed_s"]
            base = r
    if last and last["step"] > base["step"]:
        elapsed += last["elapsed_s"] - base["elapsed_s"]
    if not last or elapsed <= 0:
        return {}
    return dict(train_s=round(elapsed, 2), steps_s=round(last["step"]/elapsed, 3),
                samples_s=round(batch*last["step"]/elapsed, 2), peak_mib=rows[-1].get("peak_mib"),
                elapsed_s=rows[-1]["elapsed_s"], last_loss=last["loss"])


def mount_drive(session="colab"):
    """官方 CLI 负责授权页面和凭据；不向任务日志转发授权 URL。"""
    print("正在挂载 Google Drive，如出现授权页，请选择与 Colab 相同的账号。", flush=True)
    with subprocess.Popen([CLI, "drivemount", "-s", session], start_new_session=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, env={**os.environ, "PYTHONUNBUFFERED": "1"}) as proc:
        try:
            for line in proc.stdout:
                if "Please visit:" in line and sys.platform != "darwin":
                    raise RuntimeError("请先在终端用 colab drivemount -s colab 完成授权")
                if "Opened the authorization page" in line:
                    dialog = 'display dialog "请在 Google 授权页使用 Colab 同一账号允许访问 Drive。完成后点击继续。" buttons {"取消","继续"} default button "继续" cancel button "取消" giving up after 110'
                    reply = subprocess.run(["/usr/bin/osascript", "-e", dialog], capture_output=True, text=True)
                    if reply.returncode or "true" in reply.stdout:
                        raise RuntimeError("未完成 Google Drive 授权")
                    proc.stdin.write("\n")
                    proc.stdin.flush()
                if "mount failed" in line or "could not be propagated" in line:
                    raise RuntimeError("Drive 挂载失败，请在本机终端用同一账号完成 colab drivemount -s colab")
            if proc.wait():
                raise RuntimeError("Google Drive 授权失败，请检查本机 CLI 与浏览器登录账号")
        finally:
            if proc.poll() is None:
                proc.terminate()


def flush_drive(session="colab"):
    # DriveFS 的运行配置来自笔记本内核，SSH 的 Python 不具备该环境。
    code = 'from google.colab import drive; drive.flush_and_unmount(timeout_ms=120000); print("Drive flush OK")'
    result = subprocess.run([CLI, "exec", "-s", session], input=code+"\n",
                            capture_output=True, text=True, timeout=145)
    if result.returncode or "Drive flush OK" not in result.stdout.splitlines():
        raise RuntimeError("Google Drive 未确认同步，请核对网盘中最新的完整断点")
    print("Google Drive 已同步并卸载", flush=True)


def upload(ssh, path, *, scripts=False, data=False, command="true", capture=False):
    with tempfile.TemporaryFile() as bundle:
        with tarfile.open(fileobj=bundle, mode="w") as tar:
            if data:
                for name, blob in inputs(DATA):
                    info = tarfile.TarInfo(name)
                    info.size = len(blob)
                    tar.addfile(info, BytesIO(blob))
            if scripts:
                for name in SCRIPTS:
                    tar.add(HERE/name, name, recursive=False)
        bundle.seek(0)
        prefix = f"mkdir {path} && " if scripts else ""
        return ssh(f"{prefix}cd {path} && tar xf - && {command}", stdin=bundle, capture_output=capture)


def idle(sessions, meter):
    return ("[colab] No active sessions found on server." in sessions.splitlines()
            and " | Hardware:" not in sessions and meter["active"] == 0 and meter["cu_h"] == 0)


def web_fallback(resume):
    if not __package__:
        # 训练台通过脚本绝对路径启动，需要从项目根目录导入同包的笔记本生成器。
        sys.path.insert(0, str(HERE.parents[1]))
    from pipeline.libero_smol.colab_shortcut import open_web
    open_web(resume=resume)


def run(args):
    out = args.out
    out.mkdir(parents=True)
    report = {"steps": args.steps, "batch": args.batch, "manifest": MANIFEST, "drive": args.drive}
    start = time.monotonic()

    def record(**fields):
        report.update(fields)
        (out/"colab.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(fields, ensure_ascii=False), flush=True)

    def meter(stage):
        record(**{stage: usage(cli("usage"))})

    meter("before")
    quick = getattr(args, "one_click", False)
    # 一键任务不复用普通会话，也不让并发创建的同名会话被误释放。
    session = "kuavo-l4-" + secrets.token_hex(6) if quick else "colab"
    sessions = cli("sessions")
    if quick and not idle(sessions, report["before"]):
        raise RuntimeError("账户仍有运行时或空闲状态未确认。一键任务不会接管已有实例，可用普通入口复用 colab 会话。")
    found = re.search(r"^\[colab\] [^ ]+ \| Hardware: ([^|]+) \|", sessions, re.M)
    existing = bool(found)
    cpu = args.gpu == "CPU"
    if found and (cpu != (found[1] == "CPU") or "TPU" in found[0]):
        raise RuntimeError("现有 colab 会话与本次 CPU/GPU 选择不符，请先检查 colab sessions")
    path = "/content/smol-" + secrets.token_hex(8)
    proxy = shlex.join([CLI, "ssh", "--proxy-mode", "-s", session])
    opts = ["-F", "/dev/null", "-o", "ProxyCommand="+proxy, "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=20", "-o", "ConnectTimeout=90"]
    host = "root@colab"

    def ssh(command, **kw):
        return subprocess.run(["ssh", *opts, host, command], check=True, **kw)

    record(reused=existing, gpu_request=found[1] if found else args.gpu)
    if not existing:
        try:
            cli("new", "-s", session, *([] if cpu else ["--gpu", args.gpu]))
        except (RuntimeError, subprocess.TimeoutExpired, SystemExit, KeyboardInterrupt) as exc:
            # 中途取消和超时可能发生在后端已经分配之后。
            remaining = cli("sessions")
            if re.search(rf"^\[{re.escape(session)}\] [^ ]+ \| Hardware:", remaining, re.M):
                cli("stop", "-s", session)
            elif quick and isinstance(exc, AllocationUnavailableError):
                meter("after")
                if idle(remaining, report["after"]):
                    print(f"{exc}。已确认账户无活动实例，尝试打开备用网页。本机训练未完成。", flush=True)
                    web_fallback(args.resume)
                    record(web_fallback=True)
                    raise RuntimeError("本机训练未完成。已打开 Colab 网页，若为首页请先上传访达选中的笔记本，再点击运行。") from None
                raise RuntimeError("仍有实例或无法确认释放，未打开备用网页。请检查 colab sessions 和 colab usage。") from None
            raise
    mounted_here = False
    flush_required = False
    created = False
    try:
        meter("running")
        if quick:
            if report["running"]["active"] > 1:
                raise RuntimeError("检测到其他并行实例，取消本次一键任务。")
            hardware = ssh("nvidia-smi --query-gpu=name --format=csv,noheader",
                           capture_output=True, timeout=100).stdout.decode().strip()
            if hardware not in ("NVIDIA L4", "L4"):
                raise RuntimeError("实际显卡不符合单卡 L4 要求，已取消训练，未挂载 Drive。")
            record(verified_gpu="L4")
        if args.drive:
            mounted_here = b"YES" not in ssh(
                "if mountpoint -q /content/drive && test -d /content/drive/MyDrive; then echo YES; fi",
                capture_output=True).stdout
            if mounted_here:
                mount_drive(session)
            flush_required = mounted_here and not existing
        created = True
        storage = "drive" if args.drive else "local"
        probe = f"SMOL_CACHE_ROOT={CACHE_ROOT} python3 drive_cache.py probe {storage}"
        response = upload(ssh, path, scripts=True, command=probe, capture=True)
        cache = json.loads(response.stdout.decode().splitlines()[-1])
        record(**{k: cache[k] for k in ("dataset_cache", "dataset_source", "dataset_s")})
        if cache["dataset_cache"] == "miss":
            upload(ssh, path, data=True)
        record(upload_done_s=round(time.monotonic()-start, 2))
        params = [args.steps, args.batch, "cpu" if cpu else "cuda", "drive" if args.drive else "local",
                  "resume" if args.resume else "fresh", args.resume_every, args.stop_after, args.validation_windows]
        flags = f"SMOL_CACHE_ROOT={CACHE_ROOT} SMOL_MODEL_SOURCE={args.model_source} SMOL_PREPARE_ONLY={int(args.prepare_only)}"
        ssh(f"cd {path} && {flags} bash colab_train.sh " + shlex.join(map(str, params)))
        record(remote_done_s=round(time.monotonic()-start, 2))
        timing = ssh(f"cd {path} && cat setup.json", capture_output=True)
        record(**json.loads(timing.stdout))
        if args.prepare_only:
            return
        # 只回收训练产物，排除数 GB 解码缓存。一次 SCP 避免并发 SSH 连接。
        transfer = "metrics.jsonl stats.json settings.json eval-*.npz"
        if not args.stop_after:
            transfer += " weights.sha256"
            if not args.verify_only:
                transfer += f" step-{args.steps}"
        ssh(f"cd {path}/result && mkdir ../export && mv {transfer} ../export/")
        subprocess.run(["scp", "-q", "-r", *opts, f"{host}:{path}/export/.", str(out)], check=True)
        if not args.stop_after and not args.verify_only:
            with (out/f"step-{args.steps}/model.safetensors").open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            if digest != (out/"weights.sha256").read_text().split()[0]:
                raise ValueError("末步权重回传校验失败")
        rows = [json.loads(line) for line in (out/"metrics.jsonl").read_text().splitlines()]
        record(completed_step=args.stop_after or rows[-1]["step"], **speed(rows, args.batch))
    finally:
        try:
            if flush_required:
                flush_drive(session)
            if existing and created:
                ssh(f"rm -rf -- {path}")
        finally:
            if not existing:
                cli("stop", "-s", session)
            record(wall_s=round(time.monotonic()-start, 2))
            meter("after")
            record(account_delta_cu=round(report["before"]["balance"]-report["after"]["balance"], 2))


def cancel(*_):
    raise SystemExit(130)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one-click", action="store_true", help="仅申请专用 L4，200 步，批量 12，使用 Drive")
    parser.add_argument("--gpu", choices=["CPU", "T4", "L4", "G4", "A100", "H100"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--batch", type=int, default=12)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--drive", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--model-source", choices=["auto", "drive", "hf", "compare"], default="auto")
    parser.add_argument("--prepare-only", action="store_true", help="仅校验输入及准备环境、模型，不训练")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--resume-every", type=int)
    parser.add_argument("--stop-after", type=int, default=0)
    parser.add_argument("--validation-windows", type=int, default=0)
    parser.add_argument("--verify-only", action="store_true", help="验证断点时仅回传指标和权重摘要")
    options = parser.parse_args(argv)
    if options.gpu is None:
        options.gpu = "L4" if options.one_click else "T4"
    if options.steps is None:
        options.steps = 200 if options.one_click else 1200
    if options.resume_every is None:
        options.resume_every = 100 if options.one_click else 400
    if options.one_click and (
        options.gpu != "L4" or options.steps != 200 or options.batch != 12 or not options.drive
        or options.resume_every != 100 or options.validation_windows or options.prepare_only
        or options.stop_after or options.verify_only or options.model_source != "auto"
    ):
        parser.error("一键任务仅支持 L4、200 步、批量 12、完整验证、Drive 每 100 步保存和自动选择来源")
    if options.model_source in ("drive", "compare") and not options.drive:
        parser.error("使用 Drive 模型或双源测速需启用 --drive")
    if options.prepare_only and (options.resume or options.stop_after or options.verify_only):
        parser.error("仅准备环境时不执行断点操作")
    if (options.resume or options.stop_after or options.verify_only) and not options.drive:
        parser.error("断点操作需启用 --drive")
    if min(options.steps, options.batch, options.resume_every) < 1 or not 0 <= options.stop_after < options.steps:
        parser.error("训练步数、批量、保存间隔或暂停步号异常")
    return options


if __name__ == "__main__":
    options = parse_args()
    signal.signal(signal.SIGTERM, cancel)
    run(options)
