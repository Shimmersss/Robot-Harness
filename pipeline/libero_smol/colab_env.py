"""在 Colab 本地创建、复用环境。Drive 只存校验过的发行文件，不执行网盘脚本。"""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

if __package__:
    from . import drive_cache as cache
else:
    import drive_cache as cache

LOCK = Path(__file__).with_name("colab-lock.json")
PYTHON = "3.12"


def key(spec):
    data = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()[:24]


def filename(name, item):
    if name == "lerobot":
        return "lerobot-" + item["version"] + ".zip"
    return urllib.parse.unquote(item["url"].split("/")[-1])


def fetch(item, path):
    """只用项目内的固定地址和摘要。下载中断后重试一次。"""
    url = item["url"]
    for attempt in range(2):
        try:
            with (
                urllib.request.urlopen(url, timeout=75) as source,
                path.open("wb") as target,
            ):
                shutil.copyfileobj(source, target, 2 << 20)
            if cache.digest(path) != item["sha256"]:
                raise ValueError(f"{path.name} 下载校验失败")
            return
        except (OSError, ValueError):
            if attempt:
                raise
            url = url.replace("://download-r2.pytorch.org/", "://download.pytorch.org/")


def package_group(group, spec, folder, drive):
    files = {filename(n, item): folder / filename(n, item) for n, item in spec.items()}
    destination = cache.ROOT / "packages" / f"cp312-{group}-{key(spec)}.zip"
    if drive:
        try:
            cache.restore(destination, files)
            if all(
                cache.digest(files[filename(n, i)]) == i["sha256"]
                for n, i in spec.items()
            ):
                return "drive"
        except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile):
            pass
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = [pool.submit(fetch, i, files[filename(n, i)]) for n, i in spec.items()]
        for job in jobs:
            job.result()
    if drive:
        try:
            cache.archive(destination, files)
        except OSError as exc:
            print(json.dumps(dict(package_write_error=type(exc).__name__)), flush=True)
    return "network"


def valid_environment(env, spec):
    if not (env / ".ready").is_file() or not (env / "bin/python").is_file():
        return False
    try:
        if (env / ".ready").read_text() != key(spec):
            return False
        probe = subprocess.check_output(
            [
                str(env / "bin/python"),
                "-I",
                "-c",
                "from importlib.metadata import version; import json,sys; "
                "assert sys.version_info[:2]==(3,12); "
                "print(json.dumps({n:version(n) for n in sys.argv[1:]}))",
                *spec,
            ],
            timeout=15,
            stderr=subprocess.DEVNULL,
        )
        return json.loads(probe) == {n: entry["version"] for n, entry in spec.items()}
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def install(env, packages):
    """将已验发行文件离线装入指定解释器，禁止修改 Colab 自带环境。"""
    subprocess.run(["uv", "venv", "--no-config", "-p", PYTHON, str(env)], check=True)
    cmd = [
        "uv",
        "pip",
        "install",
        "--no-config",
        "--offline",
        "--no-index",
        "--no-deps",
        "--no-build-isolation",
        "--python",
        str(env / "bin/python"),
    ]
    wheels = sorted(packages.glob("*.whl"))
    subprocess.run([*cmd, *map(str, wheels)], check=True)
    # 这两个固定源码包只依赖已安装的 setuptools 构建。
    sources = [
        packages / filename(n, i)
        for n, i in json.loads(LOCK.read_text())["common"].items()
        if n in ("docopt", "lerobot")
    ]
    subprocess.run([*cmd, *map(str, sources)], check=True)


def ensure(root, backend, drive):
    start = time.monotonic()
    lock = json.loads(LOCK.read_text())
    spec = lock["common"] | lock[backend]
    env = root / "envs" / f"cp312-{backend}-{key(spec)}"
    groups = {}
    if valid_environment(env, spec):
        source = "local"
    else:
        env.parent.mkdir(parents=True, exist_ok=True)
        if env.exists():
            shutil.rmtree(env)
        with tempfile.TemporaryDirectory(dir=root) as work:
            folder = Path(work)
            for group in ("common", backend):
                groups[group] = package_group(group, lock[group], folder, drive)
            source = "network" if "network" in groups.values() else "drive"
            install(env, folder)
        (env / ".ready").write_text(key(spec))
        if not valid_environment(env, spec):
            (env / ".ready").unlink()
            raise RuntimeError("安装后依赖版本与锁定清单不符")
    Path("env").symlink_to(env, target_is_directory=True)
    return dict(
        env_source=source,
        package_sources=groups,
        env_s=round(time.monotonic() - start, 4),
    )


def prepare_assets(drive, python):
    return subprocess.check_output(
        [python, "-u", "drive_cache.py", "drive" if drive else "local"],
        text=True,
    )


def setup(root, backend, drive):
    # Colab 自带的 Hub 客户端只负责搬运固定版本文件。训练始终用隔离的解释器。
    # 双源测速串行执行，避免依赖下载争用带宽。
    parallel = os.environ.get("SMOL_MODEL_SOURCE", "auto") == "auto"
    if parallel:
        try:
            from huggingface_hub import snapshot_download
        except ImportError:
            parallel = False
        else:
            parallel = callable(snapshot_download)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(prepare_assets, drive, sys.executable) if parallel else None
        result = ensure(root, backend, drive)
        result["parallel_setup"] = parallel
        print(json.dumps(result), flush=True)
        model = pending.result() if pending else prepare_assets(drive, "env/bin/python")
    print(model, end="", flush=True)
    result.update(json.loads(model.splitlines()[-1]))
    return result


def prepare(backend, drive):
    start = time.monotonic()
    if (
        backend not in ("cpu", "cu128")
        or platform.machine() != "x86_64"
        or sys.platform != "linux"
    ):
        raise RuntimeError("此安装清单仅适用 Colab 的 Linux x86_64 实例")
    if drive:
        cache.mounted()
    root = Path(os.environ["SMOL_CACHE_ROOT"])
    root.mkdir(parents=True, exist_ok=True)
    # 并行提交的任务不能同时写入同一环境或同一套权重。
    with (root / "prepare.lock").open("a") as lockfile:
        fcntl.flock(lockfile, fcntl.LOCK_EX)
        result = setup(root, backend, drive)
        if Path("dataset-probe.json").is_file():
            result.update(json.loads(Path("dataset-probe.json").read_text()))
        result["setup_s"] = round(time.monotonic() - start, 4)
        Path("setup.json").write_text(json.dumps(result, indent=2))
        print(json.dumps({"setup_s": result["setup_s"]}), flush=True)


if __name__ == "__main__":
    prepare(sys.argv[1], sys.argv[2] == "drive")
