"""从本地 LIBERO 示范微调 LeRobot SmolVLA，训练与推理共用特征和统计量。"""
import argparse
from contextlib import nullcontext
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import random
from tempfile import NamedTemporaryFile
import time

import numpy as np
import torch

TASK = "pick up the cream cheese and place it in the basket"
BASE = "lerobot/smolvla_base"
CHUNK = 32
KEYS = ("observation.images.camera1", "observation.images.camera2")
IMAGE_SIZE = 256


def save_json(path, obj):
    path.write_text(json.dumps(obj, allow_nan=False, indent=2, ensure_ascii=False) + "\n")


def load_policy(path, device):
    from lerobot.configs import PreTrainedConfig, PolicyFeature, FeatureType
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy

    cfg = PreTrainedConfig.from_pretrained(str(path), local_files_only=True)
    cfg.device = "cpu"  # 避免在共享卡上同时保留权重文件和模型副本
    cfg.push_to_hub = False
    if str(path) == BASE:
        cfg.input_features = {k: cfg.input_features[k] for k in KEYS}
        cfg.input_features["observation.state"] = PolicyFeature(FeatureType.STATE, (8,))
        cfg.output_features = {"action": PolicyFeature(FeatureType.ACTION, (7,))}
        cfg.chunk_size = cfg.n_action_steps = CHUNK
        cfg.resize_imgs_with_padding = (256, 256)
        cfg.train_expert_only = cfg.freeze_vision_encoder = cfg.train_state_proj = True
    if (tuple(cfg.image_features) != KEYS or cfg.chunk_size != CHUNK
            or tuple(cfg.action_feature.shape) != (7,)
            or tuple(cfg.input_features["observation.state"].shape) != (8,)):
        raise ValueError("模型输入或输出不匹配")
    policy = SmolVLAPolicy.from_pretrained(str(path), config=cfg, strict=True, local_files_only=True)
    policy.to(device)
    policy.config.device = str(device)
    policy.eval()
    return policy


def unpack(blob):
    import av

    with av.open(BytesIO(blob.tobytes()), format="mp4") as stream:
        stream.streams.video[0].thread_count = 1
        frames = []
        for f in stream.decode(video=0):
            if abs(float(f.pts * f.time_base) - len(frames) / 20) > 1e-5:
                raise ValueError("视频时间与动作不匹配")
            frames.append(f.to_ndarray(format="rgb24"))
        return np.stack(frames)


def manifest(root, *, extra=False, dagger=False):
    extra = extra or dagger
    meta = json.loads((root / "summary.json").read_text())
    if meta["task"] != TASK or meta["hz"] != 20 or meta["frames"] != 188:
        raise ValueError("任务、时长或帧率异常")
    rows = sorted(meta["episodes"], key=lambda e: e["index"])
    if not rows or [r["index"] for r in rows] != list(range(len(rows) if extra else 36)):
        raise ValueError("训练和验证的初态集合不符")
    for row in rows:
        i = row["index"]
        split = "train" if extra or i < 32 else "val"
        if row["split"] != split or not row["success"]:
            raise ValueError(f"第 {i} 条分组不符或未成功，请复核")
        if extra:
            source = row.get("source_index")
            if type(source) is not int or not 0 <= source < 32:
                raise ValueError(f"第 {i} 条纠错示范必须来自训练初态 0–31")
            if type(i) is not int or row.get("filename") != f"ep_{i:03d}.npz" or row["success"] is not True:
                raise ValueError("纠错示范文件名、序号或成功标记异常")
        if dagger:
            start, count = row.get("teacher_start"), row.get("valid_actions")
            if type(start) is not int or start <= 0:
                raise ValueError(f"第 {i} 条接管示范 teacher_start 必须是正整数")
            if type(count) is not int or not 1 <= count <= 188:
                raise ValueError(f"第 {i} 条接管示范 valid_actions 必须是 1–188 的整数")
    return rows


def episodes(root, cache, extra=None, dagger=None):
    base = manifest(root)
    corrections = manifest(extra, extra=True) if extra is not None else []
    takeovers = manifest(dagger, dagger=True) if dagger is not None else []
    dagger_start = len(base) + len(corrections)
    rows = base + corrections + takeovers
    folders = [root] * len(base) + [extra] * len(corrections) + [dagger] * len(takeovers)
    # 36 及以后的行号只用于读取拼接后的数组，纠错示范的原始初态另存。
    ids = {"train": [], "val": []}
    valid = np.ones((len(rows), 188), dtype=bool)
    # 临时解码文件用于按帧随机采样。每轮训练结束后可完全删除。
    cache.mkdir(parents=True, exist_ok=True)
    rgb = np.memmap(cache / "rgb.u8", mode="w+", dtype=np.uint8, shape=(len(rows), 188, 2, IMAGE_SIZE, IMAGE_SIZE, 3))
    states, actions = [], []
    for i, row in enumerate(rows):
        ids[row["split"]].append(i)
        path = folders[i] / f"ep_{row['index']:03d}.npz"
        if hashlib.sha256(path.read_bytes()).hexdigest() != row.get("sha256"):
            raise ValueError(f"校验失败 {path.name}")
        with np.load(path, allow_pickle=False) as data:
            success = data["success"].item()
            if not success or (i >= len(base) and success is not True):
                raise ValueError("失败示范不可用于训练")
            if i >= len(base) and "action_valid" in data:
                mask = data["action_valid"]
                if mask.shape != (188,) or mask.dtype != np.bool_:
                    raise ValueError("action_valid 必须是长度为 188 的布尔向量")
                valid[i] = mask
            if i >= dagger_start:
                # 接管包从第一个老师动作开始，teacher_start 是原回合步号，不能再切掉前缀。
                expected = np.arange(188) < row["valid_actions"]
                if "action_valid" not in data or not np.array_equal(valid[i], expected):
                    raise ValueError(f"{path.name} 的 action_valid 必须是与 valid_actions 一致的连续有效前缀")
            for j, key in enumerate(("main", "wrist")):
                frames = unpack(data[key])
                if frames.shape != (188, IMAGE_SIZE, IMAGE_SIZE, 3) or np.ptp(frames[0]) < 20:
                    raise ValueError("相机帧格式或内容异常")
                rgb[i, :, j] = frames
            states.append(data["state"])
            actions.append(data["action"])
    rgb.flush()
    state, action = np.stack(states), np.stack(actions)
    if (state.shape != (len(rows), 188, 8) or action.shape != (len(rows), 188, 7)
            or not np.isfinite(state).all() or not np.isfinite(action).all() or np.max(abs(action)) > 1):
        raise ValueError("状态或动作越界")
    stats = dict(ids=ids, task=TASK, hz=20, chunk_size=CHUNK, cameras=list(KEYS))
    if corrections:
        stats["extra"] = [dict(row=i, index=r["index"], source_index=r["source_index"], sha256=r["sha256"])
                          for i, r in enumerate(corrections, start=len(base))]
    if takeovers:
        stats["dagger"] = [
            dict(row=i, index=r["index"], source_index=r["source_index"], sha256=r["sha256"],
                 teacher_start=r["teacher_start"], valid_actions=r["valid_actions"])
            for i, r in enumerate(takeovers, start=dagger_start)
        ]
    valid_train = valid[ids["train"]]
    if not valid_train.all():
        stats["invalid_actions"] = np.argwhere(~valid).tolist()
    for key, tensor in (("state", state), ("action", action)):
        train = tensor[ids["train"]][valid_train].astype(np.float64)
        stats[key] = dict(mean=train.mean(axis=0).tolist(), std=train.std(axis=0).clip(min=0.003).tolist())
    return rgb, state, action, stats


def batch_inputs(policy, stats, main, wrist, state):
    if stats["task"] != TASK:
        raise ValueError("任务不符")
    device = policy.config.device
    key = "observation.language."
    codes = policy.model.vlm_with_expert.processor.tokenizer(
        [TASK + "\n"], return_tensors="pt", padding="max_length",
        truncation=True, max_length=policy.config.tokenizer_max_length,
    )
    size = len(state)
    result = {
        key + "tokens": codes.input_ids.to(device).expand(size, -1),
        key + "attention_mask": codes.attention_mask.bool().to(device).expand(size, -1),
    }
    for k, a in zip(KEYS, (main, wrist), strict=True):
        result[k] = torch.as_tensor(a, device=device).permute(0, 3, 1, 2).float().div_(255)
    norm = (state - np.array(stats["state"]["mean"])) / np.array(stats["state"]["std"])
    result["observation.state"] = torch.as_tensor(norm, device=device, dtype=torch.float32)
    return result


def precision(device):
    if str(device).startswith("cuda") and torch.cuda.is_bf16_supported(including_emulation=False):
        return torch.autocast("cuda", dtype=torch.bfloat16)
    return nullcontext()


@torch.no_grad()
def predict(policy, stats, main, wrist, state, noise=None):
    policy.reset()
    batch = batch_inputs(policy, stats, main, wrist, state)
    with precision(policy.config.device):
        y = policy.predict_action_chunk(batch, noise=noise).float().cpu().numpy()
    values = y * np.array(stats["action"]["std"]) + np.array(stats["action"]["mean"])
    if not np.isfinite(values).all():
        raise ValueError("推理出现无效动作")
    return values.astype(np.float32)


def windows(action, ep, t, valid=None):
    """最后不足一块时用掩码忽略填充，禁止跨演示取动作。"""
    idx = t[:, None] + np.arange(CHUNK)
    pad = idx >= action.shape[1]
    positions = ep[:, None], idx.clip(max=action.shape[1]-1)
    block = action[positions]
    if valid is not None:
        ignored = ~valid[positions]
        block[ignored] = 0
        pad |= ignored
    return block, pad


def training_mask(stats, shape):
    if "invalid_actions" not in stats:
        return None, None
    valid = np.zeros(shape, dtype=bool)
    valid[stats["ids"]["train"]] = True
    valid[tuple(np.array(stats["invalid_actions"]).T)] = False
    return valid, np.argwhere(valid)


def sample_frames(rng, ids, batch, starts=None):
    if starts is None:
        return rng.choice(ids, batch), rng.integers(0, 188, batch)
    return starts[rng.integers(0, len(starts), batch)].T


def inherit_scale(stats, previous):
    """延用原检查点的状态及动作坐标系，保留新数据集自己的训练掩码。"""
    for key in ("task", "hz", "chunk_size", "cameras", "extra"):
        if previous.get(key) != stats.get(key):
            raise ValueError(f"续训检查点 {key} 与原有示范不一致")
    if previous.get("dagger") or previous["ids"]["val"] != stats["ids"]["val"]:
        raise ValueError("需要未加入接管数据且验证集相同的原检查点")
    new = {row["row"] for row in stats["dagger"]}
    if ([i for i in stats["ids"]["train"] if i not in new] != previous["ids"]["train"]
            or [x for x in stats.get("invalid_actions", []) if x[0] not in new] != previous.get("invalid_actions", [])):
        raise ValueError("续训前的训练划分或动作掩码改变")
    for key, size in (("state", 8), ("action", 7)):
        scale = previous[key]
        values = np.asarray([scale["mean"], scale["std"]], dtype=float)
        if values.shape != (2, size) or not np.isfinite(values).all() or np.any(values[1] <= 0):
            raise ValueError(f"检查点 {key} 归一化参数无效")
        stats[key] = scale


def mixture(rng, stats, valid, steps, batch, fraction):
    """从两组有效窗口起点中有放回抽样。按累计配额分配，批内打乱。"""
    n = steps * batch
    quota = round(fraction * n)
    if not 0 < quota < n or abs(fraction * n - quota) > 1e-8:
        raise ValueError("训练窗口数与接管比例不能精确匹配")
    starts = np.argwhere(valid)
    mask = np.isin(starts[:, 0], [r["row"] for r in stats["dagger"]])
    if not mask.any() or mask.all():
        raise ValueError("原有示范和接管示范都需要有效起点")
    groups = (starts[~mask], starts[mask])
    plan = np.empty((steps, batch, 2), dtype=np.int64)
    for i in range(steps):
        take = (i+1)*quota//steps - i*quota//steps
        for group, part in zip(groups, (plan[i, :batch-take], plan[i, batch-take:]), strict=True):
            part[:] = group[rng.integers(0, len(group), len(part))]
        rng.shuffle(plan[i])
    return plan


def validate(policy, data, batch_size, output, limit=None):
    rgb, state, action, stats = data
    device = policy.config.device
    rng = torch.Generator(device=device).manual_seed(713)
    ep, t = np.meshgrid(stats["ids"]["val"], np.arange(0, 188-CHUNK+1, 10))
    ep, t = ep.flatten()[:limit], t.flatten()[:limit]
    preds = []
    for i in range(0, len(ep), batch_size):
        e, a = ep[i:i+batch_size], t[i:i+batch_size]
        noise = torch.randn((len(e), CHUNK, policy.config.max_action_dim), device=device, generator=rng)
        images = rgb[e, a]
        preds.append(predict(policy, stats, images[:, 0], images[:, 1], state[e, a], noise))
    pred = np.concatenate(preds)
    gt, _ = windows(action, ep, t)
    np.savez_compressed(output, pred=pred, truth=gt, episode=ep, start=t)
    diff = abs(pred-gt)
    return dict(windows=len(ep), xyz_mae=float(diff[:, :, :3].mean()),
                angle_mae=float(diff[:, :, 3:6].mean()), grip_sign=float(((pred[:, :, 6] > 0) == (gt[:, :, 6] > 0)).mean()),
                zero_xyz_mae=float(abs(gt[:, :, :3]).mean()),
                standardized_mae=float((diff/np.array(stats["action"]["std"])).mean()))


def resume_contract(args, policy, stats):
    """数据和冻结部分按内容识别，临时目录、显卡和保存频率允许变化。"""
    manifests = {}
    for name in ("data", "extra", "dagger"):
        root = getattr(args, name)
        if root is not None:
            manifests[name] = hashlib.sha256((root/"summary.json").read_bytes()).hexdigest()
    frozen = hashlib.sha256()
    for name, p in policy.named_parameters():
        if not p.requires_grad:
            frozen.update(str((name, p.shape, p.dtype)).encode())
            frozen.update(p.detach().cpu().contiguous().reshape(-1).view(torch.uint8).numpy())
    return dict(version=1, base=BASE, frozen=frozen.hexdigest(), manifests=manifests, stats=stats,
                steps=args.steps, batch=args.batch, lr=args.lr, seed=args.seed,
                eval_every=args.eval_every, validation_windows=args.validation_windows,
                dagger_fraction=args.dagger_fraction)


def mutable_tensors(policy):
    # AdamW 的状态按参数顺序关联，须核对名称和顺序，同时保留模型内会变化的缓冲区。
    tensors = {name: p.detach() for name, p in policy.named_parameters() if p.requires_grad}
    persistent = policy.state_dict()
    tensors.update((name, buf.detach()) for name, buf in policy.named_buffers() if name in persistent)
    return tensors


class DigestWriter:
    def __init__(self, file):
        self.file = file
        self.digest = hashlib.sha256()

    def write(self, data):
        self.digest.update(data)
        return self.file.write(data)

    def flush(self):
        self.file.flush()


def save_resume(directory, contract, policy, optimizer, rng, step, losses, out, elapsed):
    directory.mkdir(parents=True, exist_ok=True)
    _, keys, pos, gaussian, cached = np.random.get_state()
    state = dict(contract=contract, step=step, elapsed_s=elapsed, losses=losses,
                 tensors=mutable_tensors(policy), optimizer=optimizer.state_dict(),
                 sampling_rng=rng.bit_generator.state, torch_rng=torch.get_rng_state(),
                 cuda_rng=torch.cuda.get_rng_state() if policy.config.device == "cuda" else None,
                 python_rng=random.getstate(), numpy_rng=(keys.tolist(), pos, gaussian, cached),
                 metrics=(out/"metrics.jsonl").read_text(),
                 evaluations={int(p.stem[5:]): p.read_bytes() for p in out.glob("eval-*.npz")})
    # 临时文件必须与目标位于同一文件系统，中断写入仍能读取上一次完整状态。
    with NamedTemporaryFile(dir=directory, prefix=".resume-", delete=False) as f:
        temp = Path(f.name)
        try:
            writer = DigestWriter(f)
            torch.save(state, writer)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            with temp.open("rb") as check:
                digest = hashlib.file_digest(check, "sha256").hexdigest()
            if digest != writer.digest.hexdigest():
                raise ValueError("断点写入后摘要不一致，保留上次断点")
            temp.replace(directory/"latest.pt")
        finally:
            temp.unlink(missing_ok=True)
    print(json.dumps(dict(saved_step=step, sha256=digest)), flush=True)


def restore_resume(path, contract, policy, optimizer, rng, out):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["contract"] != contract:
        raise ValueError("断点的基座、数据或训练计划不匹配")
    step = state["step"]
    if type(step) is not int or not 0 < step <= contract["steps"]:
        raise ValueError("断点步数无效")
    tensors = mutable_tensors(policy)
    if list(state["tensors"]) != list(tensors):
        raise ValueError("断点参数名称或顺序不匹配")
    for name, dest in tensors.items():
        src = state["tensors"][name]
        if src.shape != dest.shape or src.dtype != dest.dtype:
            raise ValueError(f"断点张量不匹配 {name}")
        dest.copy_(src)
    optimizer.load_state_dict(state["optimizer"])
    policy.train()
    rng.bit_generator.state = state["sampling_rng"]
    keys, pos, gaussian, cached = state["numpy_rng"]
    np.random.set_state(("MT19937", np.asarray(keys, dtype=np.uint32), pos, gaussian, cached))
    random.setstate(state["python_rng"])
    torch.set_rng_state(state["torch_rng"])
    if (policy.config.device == "cuda") != (state["cuda_rng"] is not None):
        print("续训跨 CPU 与 CUDA，无法保证逐值复现。", flush=True)
    elif state["cuda_rng"] is not None:
        torch.cuda.set_rng_state(state["cuda_rng"])
    (out/"metrics.jsonl").write_text(state["metrics"])
    for i, data in state["evaluations"].items():
        (out/f"eval-{int(i)}.npz").write_bytes(data)
    print(json.dumps(dict(resumed_step=step, optimizer_states=len(optimizer.state))), flush=True)
    return step, state["losses"], state["elapsed_s"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=Path("packed"))
    cli.add_argument("--extra", type=Path, help="额外的已打包纠错示范目录，仅用于训练")
    cli.add_argument("--dagger", type=Path, help="已打包的老师接管示范目录，仅训练连续有效的前缀")
    cli.add_argument("--init", type=Path, help="从未加入接管示范的检查点继续训练，重建优化器")
    cli.add_argument("--dagger-fraction", type=float, help="接管示范在全部采样窗口中的比例")
    cli.add_argument("--save-final-only", action="store_true", help="只保留末步模型，中间验证仍记录")
    cli.add_argument("--resume-dir", type=Path, help="定期原子保存续训状态 latest.pt")
    cli.add_argument("--resume-state", type=Path, help="从同一计划的 latest.pt 恢复，使用新输出目录")
    cli.add_argument("--resume-every", type=int, default=400, help="每训练多少步保存一次断点")
    cli.add_argument("--stop-after", type=int, help="到指定累计步数写出断点并暂停，不改变学习率计划")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--steps", type=int, default=800)
    cli.add_argument("--batch", type=int, default=8)
    cli.add_argument("--eval-every", type=int, default=400)
    cli.add_argument("--validation-windows", type=int, help="仅验证前 N 个真实窗口，默认全部")
    cli.add_argument("--lr", type=float, default=1e-4)
    cli.add_argument("--memory-mib", type=int, default=3600)
    cli.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    cli.add_argument("--seed", type=int, default=42)
    args = cli.parse_args()
    if min(args.steps, args.batch, args.eval_every, args.lr) <= 0 or not math.isfinite(args.lr):
        cli.error("步数、批量、评测间隔及学习率必须为正")
    if args.init and not args.dagger:
        cli.error("此续训流程需要指定接管示范")
    if args.dagger_fraction is not None and (not args.dagger or not 0 < args.dagger_fraction < 1):
        cli.error("请指定接管示范及 0 到 1 之间的接管比例")
    if args.resume_every <= 0:
        cli.error("断点保存间隔必须为正")
    if args.validation_windows is not None and args.validation_windows <= 0:
        cli.error("验证窗口数必须为正")
    if args.stop_after is not None and (not args.resume_dir or not 0 < args.stop_after < args.steps):
        cli.error("提前暂停需要 --resume-dir 和小于总步数的正数步号")
    out, device = args.out, args.device
    out.mkdir(parents=True)
    start = time.monotonic()
    data = episodes(args.data, out / "temporary", args.extra, args.dagger)
    rgb, state, action, stats = data
    settings = {**vars(args), "data": args.data.name, "out": out.name, "base": BASE}
    for key in ("resume_dir", "resume_state", "resume_every", "stop_after"):
        del settings[key]
    if args.resume_dir:
        settings["resume_every"] = args.resume_every
    if args.stop_after:
        settings["stop_after"] = args.stop_after
    if args.validation_windows is None:
        del settings["validation_windows"]
    if args.init:
        inherit_scale(stats, json.loads((args.init/"stats.json").read_text()))
        with (args.init/"model.safetensors").open("rb") as f:
            settings["init_sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
        settings["init"] = args.init.name
    else:
        del settings["init"]
    if args.dagger_fraction is None:
        del settings["dagger_fraction"]
    if not args.save_final_only:
        del settings["save_final_only"]
    save_json(out/"stats.json", stats)
    for key in ("extra", "dagger"):
        if settings[key] is None:
            del settings[key]
        else:
            settings[key] = settings[key].name
    save_json(out/"settings.json", settings)
    print("数据校验通过", len(stats["ids"]["train"]), "训练，", len(stats["ids"]["val"]), "验证", flush=True)
    if device == "cuda":
        free, total = torch.cuda.mem_get_info()
        if free < (args.memory_mib+450)*2**20:
            raise RuntimeError("卡上空闲显存变少，请等待")
        torch.cuda.set_per_process_memory_fraction(args.memory_mib*2**20/total)
    torch.manual_seed(args.seed)
    if args.resume_dir or args.resume_state:
        random.seed(args.seed)
        np.random.seed(args.seed % (2**32))
    rng = np.random.default_rng(args.seed)
    policy = load_policy(args.init or BASE, device)
    params = [p for p in policy.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=args.lr, betas=(.9, .95), weight_decay=1e-10, foreach=False)
    train_size = sum(x.numel() for x in params)
    print("参数量", sum(x.numel() for x in policy.parameters()), "参与训练", train_size, flush=True)
    normalized = ((action - np.array(stats["action"]["mean"])) / np.array(stats["action"]["std"])).astype(np.float32)
    valid, starts = training_mask(stats, action.shape[:2])
    plan = None
    if args.dagger_fraction is not None:
        if valid is None:
            valid = np.zeros(action.shape[:2], dtype=bool)
            valid[stats["ids"]["train"]] = True
        plan = mixture(rng, stats, valid, args.steps, args.batch, args.dagger_fraction)
        np.save(out/"sampling.npy", plan, allow_pickle=False)
        rows = plan[:, :, 0]
        counts = {key: int(np.isin(rows, [r["row"] for r in stats.get(key, [])]).sum())
                  for key in ("extra", "dagger")}
        counts.update(total=rows.size, original=rows.size-sum(counts.values()))
        save_json(out/"sampling.json", counts)
        print("抽样计划", counts, flush=True)
    losses = []
    first = 0
    if args.resume_dir or args.resume_state:
        contract = resume_contract(args, policy, stats)
    if args.resume_state:
        completed, losses, elapsed = restore_resume(args.resume_state, contract, policy, optimizer, rng, out)
        if args.stop_after is not None and args.stop_after <= completed:
            cli.error("提前暂停步号应大于已完成步数")
        first = completed + 1
        settings["resumed_step"] = completed
        save_json(out/"settings.json", settings)
        start = time.monotonic() - elapsed
        if completed == args.steps:
            # 末步已训练但上次可能在回传期间中断，仅重建导出目录。
            save = out/f"step-{completed}"
            policy.save_pretrained(save)
            save_json(save/"stats.json", stats)
            save_json(save/"validation.json", json.loads((out/"metrics.jsonl").read_text().splitlines()[-1])["validation"])
    warmup = min(60, max(args.steps//10, 1))

    def log(**fields):
        if device == "cuda":
            fields.update(peak_mib=round(torch.cuda.max_memory_reserved()/2**20))
        line = json.dumps(dict(elapsed_s=round(time.monotonic()-start, 2), **fields), allow_nan=False)
        print(line, flush=True)
        with (out/"metrics.jsonl").open("a") as f:
            print(line, file=f)

    for step in range(first, args.steps+1):
        if step:
            rate = min(1, step/warmup)*(.55+.45*math.cos(math.pi*max(0,step-warmup)/max(1,args.steps-warmup)))
            optimizer.param_groups[0]["lr"] = args.lr*rate
            ep, t = plan[step-1].T if plan is not None else sample_frames(rng, stats["ids"]["train"], args.batch, starts)
            images = rgb[ep, t]
            batch = batch_inputs(policy, stats, images[:, 0], images[:, 1], state[ep, t])
            y, pad = windows(normalized, ep, t, valid)
            batch["action"] = torch.as_tensor(y, device=device)
            batch["action_is_pad"] = torch.as_tensor(pad, device=device)
            optimizer.zero_grad(set_to_none=True)
            with precision(device):
                loss, _ = policy(batch)
            loss.backward()
            norm = torch.nn.utils.clip_grad_norm_(params, 10., error_if_nonfinite=True)
            optimizer.step()
            losses.append(float(loss.detach()))
            if step % 20 == 0 or step == args.steps or step == 1:
                log(step=step, loss=float(np.mean(losses)), mean_over=len(losses), lr=args.lr*rate, grad_norm=float(norm))
                losses.clear()
        if step % args.eval_every == 0 or step == args.steps:
            policy.eval()
            metrics = validate(policy, data, min(4, args.batch), out/f"eval-{step}.npz", args.validation_windows)
            log(step=step, validation=metrics)
            if step and (step == args.steps or not args.save_final_only):
                save = out/f"step-{step}"
                policy.save_pretrained(save)
                save_json(save/"stats.json", stats)
                save_json(save/"validation.json", metrics)
            policy.train()
        if args.resume_dir and step and (step % args.resume_every == 0 or step in (args.stop_after, args.steps)):
            save_resume(args.resume_dir, contract, policy, optimizer, rng, step, losses, out, time.monotonic()-start)
        if step == args.stop_after:
            print("已按计划暂停", flush=True)
            return
    print("训练完毕", flush=True)


if __name__ == "__main__":
    main()
