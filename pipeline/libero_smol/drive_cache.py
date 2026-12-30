"""仅在 Colab 使用。Drive 保存归档，训练从实例本地读取。"""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import zipfile

MANIFEST = "04dddca29d23bac4d5c27c4b15eda0c5fe858929f82f7729099b9b8f780906cd"
DRIVE = Path("/content/drive/MyDrive")
ROOT = DRIVE/"KuavoTraining"/"LIBERO-SmolVLA"
DATASET = ROOT/"datasets"/(MANIFEST+".zip")
# 固定权重及配置版本，恢复时不跟随上游 main 漂移。
MODELS = {
    "lerobot/smolvla_base": (
        "5e8d12a6e2975b0e5e5fce7c8caf47c371d257b6",
        "7cd549ac2351fb069c0ddb3c34ad2d09cfc92b56a15dccdfc2e41467aaca01eb",
        ["config.json", "model.safetensors"]),
    "HuggingFaceTB/SmolVLM2-500M-Video-Instruct": (
        "4cde9d208e19519c36917aa170fffc7e381aa0ad",
        "b9bfd456c9472c0acd5719d6e514c4b859891af205ee1a736552fd3497b8b0c3",
        ["added_tokens.json", "chat_template.json", "config.json", "generation_config.json",
         "merges.txt", "model.safetensors", "preprocessor_config.json", "processor_config.json",
         "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json", "vocab.json"]),
}
MODEL_KEY = hashlib.sha256(json.dumps(MODELS).encode()).hexdigest()
WEIGHTS = ROOT/"models"/(MODEL_KEY+".zip")


def mounted():
    if not DRIVE.is_dir() or not os.path.ismount(DRIVE.parent):
        raise RuntimeError("Google Drive 尚未挂载，不能把断点写到实例临时目录")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def archive(dest, files):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        with zipfile.ZipFile(name, "w", compression=zipfile.ZIP_STORED, strict_timestamps=False) as z:
            for key, path in files.items():
                z.write(path, key)
        with name.open("rb+") as file:
            os.fsync(file.fileno())
        name.replace(dest)
    finally:
        name.unlink(missing_ok=True)


def restore(src, files):
    # 只读白名单文件，忽略压缩包给出的路径、链接和权限。
    with zipfile.ZipFile(src) as z:
        for key, path in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(key) as f, path.open("wb") as out:
                shutil.copyfileobj(f, out, 4 << 20)


def dataset_files():
    names = ["summary.json"] + [f"ep_{i:03d}.npz" for i in range(36)]
    return {name: Path("packed")/name for name in names}


def verify_data(files):
    if digest(files["summary.json"]) != MANIFEST:
        raise ValueError("清单摘要不符")
    for r in json.loads(files["summary.json"].read_bytes())["episodes"]:
        if digest(files[r["filename"]]) != r["sha256"]:
            raise ValueError("仿真数据摘要不符")


def dataset_cache():
    root = os.environ.get("SMOL_CACHE_ROOT")
    return Path(root)/"datasets"/(MANIFEST+".zip") if root else None


def stage_data(drive=True):
    """探测成功就将文件放到本任务的 packed 目录，避免重传。"""
    if drive:
        mounted()
    marker = Path("dataset-hit")
    marker.unlink(missing_ok=True)
    files = dataset_files()
    start = time.monotonic()
    source = "mac"
    for kind, path in (("local", dataset_cache()), ("drive", DATASET if drive else None)):
        if path is None:
            continue
        try:
            restore(path, files)
            verify_data(files)
        except (OSError, ValueError, zipfile.BadZipFile, KeyError, RuntimeError):
            continue
        marker.write_text(kind)
        source = kind
        break
    result = dict(dataset_cache="miss" if source == "mac" else "hit", dataset_source=source,
                  dataset_s=round(time.monotonic()-start, 4))
    print(json.dumps(result))
    return result


def prepare_data(drive):
    files = dataset_files()
    verify_data(files)
    marker = Path("dataset-hit")
    source = marker.read_text() if marker.is_file() else "mac"
    local = dataset_cache()
    if local and source != "local":
        archive(local, files)
    if drive and (source == "mac" or not DATASET.is_file()):
        archive(DATASET, files)
        print("数据缓存已写入 Drive，字节数", DATASET.stat().st_size)


def model_files(home=None):
    files = {}
    home = home or Path(os.environ["HF_HOME"])
    for repo, (rev, _, names) in MODELS.items():
        folder = home/"hub"/("models--"+repo.replace("/", "--"))
        for name in names:
            files[f"{repo}/{name}"] = folder/"snapshots"/rev/name
    return files


def verify_models(files):
    for key, path in files.items():
        if not path.is_file() or not path.stat().st_size:
            raise ValueError("模型文件缺失或为空")
        if key.endswith(".json"):
            json.loads(path.read_bytes())
    for repo, (_, sha, _) in MODELS.items():
        if digest(files[repo+"/model.safetensors"]) != sha:
            raise ValueError("基座权重摘要不符")


def fetch_models(files, temp):
    from huggingface_hub import snapshot_download
    # 独立目录和固定 revision，避免将复用 HF 缓存误记为完整下载。
    for repo, (rev, _, names) in MODELS.items():
        snapshot_download(repo, revision=rev, allow_patterns=names, cache_dir=temp/"cache",
                          local_dir=files[repo+"/model.safetensors"].parent)


def history():
    try:
        record = json.loads(WEIGHTS.with_suffix(".timing.json").read_text())
        times = {key: record[key] for key in ("drive_model_s", "hf_model_s")}
        if (record["model_key"] == MODEL_KEY
                and all(type(v) in (float, int) and 0 < v < math.inf for v in times.values())):
            return times
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def faster(times):
    if times and times["hf_model_s"] < times["drive_model_s"]:
        return "hf"
    return "drive"


def save_history(times):
    dest = WEIGHTS.with_suffix(".timing.json")
    with tempfile.NamedTemporaryFile(mode="w", dir=dest.parent, delete=False) as stream:
        name = Path(stream.name)
        try:
            json.dump(dict(model_key=MODEL_KEY, preferred=faster(times), **times), stream)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            name.replace(dest)
        finally:
            name.unlink(missing_ok=True)


def prepare_models(drive):
    """先验证本地副本。只有显式 compare 会同时准备两个独立副本。"""
    mode = os.environ.get("SMOL_MODEL_SOURCE", "auto")
    if mode not in ("auto", "drive", "hf", "compare"):
        raise ValueError("SMOL_MODEL_SOURCE 仅支持 auto、drive、hf 或 compare")
    if mode == "compare" and not drive:
        raise ValueError("双源计时需要已挂载的 Drive")
    start = time.monotonic()
    home = Path(os.environ["HF_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    files = model_files(home)
    previous = history() if drive else {}
    times = {}
    sources = {}
    repair = False

    def load(source, temp):
        folder = temp/source
        targets = model_files(folder)
        before = time.monotonic()
        if source == "drive":
            restore(WEIGHTS, targets)
        else:
            fetch_models(targets, folder)
        verify_models(targets)
        times[source+"_model_s"] = round(time.monotonic()-before, 6)
        sources[source] = targets

    def activate(source):
        for key, src in sources[source].items():
            files[key].parent.mkdir(parents=True, exist_ok=True)
            src.replace(files[key])

    selected = None
    if mode == "auto" and os.environ.get("SMOL_CACHE_ROOT"):
        try:
            verify_models(files)
        except (OSError, ValueError):
            pass
        else:
            selected = "local"
    if selected is None:
        with tempfile.TemporaryDirectory(dir=home) as folder:
            temp = Path(folder)
            if mode == "compare":
                # Drive 恢复和 HF 拉取均含文件校验，计时不含首次创建 Drive 归档。
                try:
                    load("drive", temp)
                except (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError):
                    load("hf", temp)
                    archive(WEIGHTS, sources["hf"])
                    load("drive", temp)
                else:
                    load("hf", temp)
                selected = faster(times)
                save_history(times)
            else:
                first = faster(previous) if mode == "auto" else mode
                order = [first, "hf" if first == "drive" else "drive"] if drive else ["hf"]
                for source in order:
                    try:
                        load(source, temp)
                    except Exception as error:
                        # HF 客户端各版本抛出的网络错误类型不同。只输出类型，不打印请求详情。
                        if source == order[-1]:
                            raise
                        repair = source == "drive" and isinstance(
                            error, (ValueError, KeyError, zipfile.BadZipFile)
                        )
                        print(json.dumps({"model_fallback": source, "reason": type(error).__name__}))
                    else:
                        selected = source
                        break
            activate(selected)
    for repo, (rev, _, _) in MODELS.items():
        ref = files[repo+"/model.safetensors"].parents[2]/"refs/main"
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(rev)
    if drive and mode != "compare" and (repair or not WEIGHTS.is_file()):
        archive(WEIGHTS, files)
        print("模型缓存已写入 Drive，字节数", WEIGHTS.stat().st_size)
    result = dict(model_cache="miss" if selected == "hf" else "hit", model_source=selected,
                  model_s=round(time.monotonic()-start, 4), **(previous | times))
    print(json.dumps(result))
    return result


def resume_dir(steps, batch, windows):
    key = f"{MANIFEST[:16]}-{MODEL_KEY[:16]}-s{steps}-b{batch}-v{windows}"
    return ROOT/"checkpoints"/key


if __name__ == "__main__":
    if sys.argv[1] == "probe":
        stage_data(sys.argv[2:] != ["local"])
    else:
        drive = sys.argv[1] == "drive"
        if drive:
            mounted()
        prepare_data(drive)
        prepare_models(drive)
