"""固定 E 组数据和训练前缀，连续训练，比较 1,200 至 20,000 步。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import shutil
import subprocess
import time

import av
import numpy as np
from safetensors import safe_open
import torch

if __package__:
    from . import fit
else:
    import fit

core = fit.core
BASELINE = 1200
CHECKPOINTS = (5000, 10000, 20000)


def rate(step):
    # 前缀完全沿用上轮的预热和余弦退火，之后保持终点学习率。
    x = min(step, BASELINE)
    return 1e-4*min(1, x/60)*(.55+.45*math.cos(math.pi*max(0, x-60)/(BASELINE-60)))


def decode_block(records, plan, workers):
    keys, lookup = np.unique(plan.reshape(-1, 2), axis=0, return_inverse=True)
    rgb = np.empty((len(keys), 2, 256, 256, 3), np.uint8)
    wanted = {}
    for j, (episode, frame) in enumerate(keys):
        wanted.setdefault(int(episode), {})[int(frame)] = j

    def decode(i):
        path, meta = records[i]
        want = wanted[i]
        with av.open(str(path/"views.mp4")) as video:
            stream = video.streams.video[0]
            stream.thread_count = 1
            if stream.frames != meta["steps"]+1:
                raise ValueError(f"帧数异常 {path}")
            for k, frame in enumerate(video.decode(video=0)):
                if k not in want:
                    continue
                if abs(float(frame.pts*frame.time_base) - k/20) > 1e-5:
                    raise ValueError(f"帧时刻异常 {path}")
                j = want.pop(k)
                pair = frame.to_ndarray(format="rgb24")
                rgb[j, 0], rgb[j, 1] = pair[:, :256], pair[:, 256:]
                if not want:
                    break
            if want:
                raise ValueError(f"缺帧 {path}")

    list(workers.map(decode, wanted))
    return rgb, lookup.reshape(plan.shape[:2])


def stream(records, plan, block):
    # 同时最多持有当前和下一段，线程只写独立的画面，不改变批次或随机数。
    with ThreadPoolExecutor(2) as workers, ThreadPoolExecutor(1) as prefetch:
        future = prefetch.submit(decode_block, records, plan[:block], workers)
        for begin in range(0, len(plan), block):
            rgb, lookup = future.result()
            end = begin + len(lookup)
            print("已解码训练批次", begin+1, end, "帧对", len(rgb), flush=True)
            if end < len(plan):
                future = prefetch.submit(decode_block, records, plan[end:end+block], workers)
            for ids in lookup:
                yield rgb[ids]
            del rgb


def wait_for_card(limit):
    while True:
        row = subprocess.check_output(["nvidia-smi", "-i", "0", "--query-gpu=name,memory.free",
                                       "--format=csv,noheader,nounits"], text=True).strip()
        name, free = row.split(",")
        if "4090" not in name:
            raise RuntimeError("不是指定的 4090")
        print("显存检查", row, flush=True)
        if int(free) >= limit+650:
            break
        time.sleep(60)
    free, total = torch.cuda.mem_get_info()
    while free < (limit+300)*2**20:
        time.sleep(60)
        free, total = torch.cuda.mem_get_info()
    torch.cuda.set_per_process_memory_fraction(limit*2**20/total)


def verify_prefix(policy, previous, out):
    weights = policy.state_dict()
    with safe_open(previous/"step-1200"/"model.safetensors", framework="pt", device="cpu") as ref:
        keys = list(ref.keys())
        mismatches = [key for key in keys if not torch.equal(ref.get_tensor(key), weights[key].cpu())]
    name = "eval-1200.npz"
    with np.load(previous/name) as a, np.load(out/name) as b:
        for key in ("truth", "episode", "start"):
            np.testing.assert_array_equal(a[key], b[key])
        diff = float(np.abs(a["pred"] - b["pred"]).max())
    return dict(tensors=len(keys), mismatches=len(mismatches), max_prediction_error=diff,
                identical=bool(keys) and not mismatches and diff == 0)


def save_tail(out, policy, optimizer, rng, step):
    """最后一步留下续训状态，避免下一次再重放整个前缀。"""
    states = optimizer.state_dict()
    folder = out/f"step-{step}"
    path = folder/"training-state.pt"
    tensors = [v for slot in states["state"].values() for v in slot.values() if torch.is_tensor(v)]
    size = sum(t.numel()*t.element_size() for t in tensors)
    while shutil.disk_usage(out).free < size + 512*2**20:
        print("等待保存优化器所需的磁盘空间", flush=True)
        time.sleep(60)
    payload = dict(step=step, optimizer=states, sampling_rng=rng.bit_generator.state,
                   parameter_names=[n for n, p in policy.named_parameters() if p.requires_grad],
                   torch_rng=torch.get_rng_state(), cuda_rng=torch.cuda.get_rng_state())
    torch.save(payload, path)
    check = torch.load(path, weights_only=True, map_location="cpu", mmap=True)
    for key in ("step", "parameter_names", "sampling_rng"):
        assert check[key] == payload[key]
    for key in ("torch_rng", "cuda_rng"):
        assert torch.equal(check[key], payload[key])
    assert check["optimizer"]["param_groups"] == states["param_groups"]
    assert check["optimizer"]["state"].keys() == states["state"].keys()
    for i, slot in states["state"].items():
        for key, tensor in slot.items():
            assert torch.equal(check["optimizer"]["state"][i][key], tensor.cpu())
    print("已回读核对优化器状态", len(states["state"]), path.stat().st_size, flush=True)


def train(args):
    out = args.out
    out.mkdir(parents=True)
    start = time.monotonic()
    core.save_json(out/"settings.json", dict(group=args.group, steps=args.steps, batch=args.batch,
                                            seed=args.seed, base=core.BASE, val=[32, 33, 34, 35],
                                            memory_mib=args.memory_mib, block=args.block,
                                            prefix=BASELINE, tail_lr=rate(BASELINE), saves=CHECKPOINTS))
    rng = np.random.default_rng(args.seed)
    records, _, _, plan, state, action, valid, stats = fit.prepare_arrays(args, rng)
    for name in ("manifest.json", "stats.json"):
        if json.loads((out/name).read_text()) != json.loads((args.previous/name).read_text()):
            raise ValueError(f"与原 E 组不符 {name}")
    with np.load(args.previous/"sampling.npz") as d:
        np.testing.assert_array_equal(plan[:BASELINE], d["plan"])
    for k in (BASELINE, *CHECKPOINTS):
        keys = np.unique(plan[:k].reshape(-1, 2), axis=0)
        print("累计步数、不同起点、不同轨迹", k, len(keys), len(np.unique(keys[:, 0])), flush=True)
    validation = fit.validation_data(args, stats)
    norm = ((action-np.array(stats["action"]["mean"]))/np.array(stats["action"]["std"])).astype(np.float32)
    batches = stream(records, plan, args.block)
    images = next(batches)
    wait_for_card(args.memory_mib)
    torch.manual_seed(args.seed)
    policy = core.load_policy(core.BASE, "cuda")
    params = [p for p in policy.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=1e-4, betas=(.9, .95), weight_decay=1e-10, foreach=False)
    losses = []

    def log(**row):
        row.update(elapsed_s=round(time.monotonic()-start, 2), peak_mib=round(torch.cuda.max_memory_reserved()/2**20))
        with (out/"metrics.jsonl").open("a") as f:
            print(json.dumps(row, allow_nan=False), file=f)
        print(json.dumps(row, allow_nan=False), flush=True)

    try:
        for step in range(args.steps+1):
            if step:
                lr = rate(step)
                optimizer.param_groups[0]["lr"] = lr
                ep, t = plan[step-1].T
                if step > 1:
                    images = next(batches)
                loss, grad = fit.update(policy, optimizer, params, stats, images, state, norm, valid, ep, t)
                losses.append(loss)
                if step == 1 or step % 20 == 0:
                    log(step=step, loss=float(np.mean(losses)), mean_over=len(losses), grad_norm=grad, lr=lr)
                    losses.clear()
            if step in (0, 400, 800, BASELINE) or (step > BASELINE and step % 1000 == 0):
                policy.eval()
                metrics = core.validate(policy, validation, 4, out/f"eval-{step}.npz")
                log(step=step, validation=metrics)
                save = step in CHECKPOINTS
                if step == BASELINE:
                    comparison = verify_prefix(policy, args.previous, out)
                    log(step=step, replay=comparison)
                    core.save_json(out/"replay.json", comparison)
                    save = not comparison["identical"]
                if save:
                    folder = out/f"step-{step}"
                    while shutil.disk_usage(out).free < 1300*2**20:
                        print("保存检查点前等待空间", flush=True)
                        time.sleep(60)
                    policy.save_pretrained(folder)
                    core.save_json(folder/"stats.json", stats)
                    core.save_json(folder/"validation.json", metrics)
                    print("检查点已保存", step, flush=True)
                    if step == args.steps:
                        save_tail(out, policy, optimizer, rng, step)
                policy.train()
    finally:
        batches.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--reference", type=Path, required=True)
    cli.add_argument("--previous", type=Path, required=True)
    cli.add_argument("--data", type=Path, default=Path("set"))
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--memory-mib", type=int, default=3600)
    cli.add_argument("--block", type=int, default=600)
    cli.set_defaults(group="E", steps=CHECKPOINTS[-1], batch=12, seed=42)
    args = cli.parse_args()
    if args.out.exists() or args.block <= 0:
        cli.error("输出目录已存在或解码批次数无效")
    train(args)
