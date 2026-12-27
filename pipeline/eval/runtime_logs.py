"""只读已归档的上下位机 JSONL。两端时钟和动作边界未经对齐，分别计数。"""

from collections import Counter
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import median


def _number(x):
    return type(x) in (int, float) and isfinite(x)


def _read(path, upper):
    digest = sha256()
    decisions = Counter()
    delays, modes = [], set()
    first = last = None
    valid = invalid = regressed = 0
    with path.open("rb") as stream:
        for line in stream:
            digest.update(line)
            try:
                row = json.loads(line)
                stamp = row.get("t")
                if not _number(stamp):
                    raise ValueError
                if upper:
                    if not isinstance(row.get("chunk"), list) or not row["chunk"]:
                        raise ValueError
                    if _number(row.get("rtt_ms")) and row["rtt_ms"] >= 0:
                        delays.append(row["rtt_ms"])
                else:
                    decision = row.get("decision")
                    if not isinstance(decision, str) or not decision:
                        raise ValueError
                    decisions[decision if decision in ("forward", "hold", "fault") else "other"] += 1
                    if row.get("execute") is False:
                        modes.add("replay")
                    elif row.get("arm_only") is True:
                        modes.add("arm_only")
                    else:
                        modes.add("other")
                if first is None:
                    first = stamp
                if last is not None and stamp < last:
                    regressed += 1
                last = stamp
                valid += 1
            except (ValueError, AttributeError, TypeError, OverflowError):
                invalid += 1
    return dict(
        sha256=digest.hexdigest(),
        rows=valid,
        invalid=invalid,
        regressions=regressed,
        seconds=round(last - first, 3) if valid and not regressed else None,
        median_ms=median(delays) if delays else None,
        decisions=dict(decisions),
        modes=sorted(modes),
    )


def scan(runs):
    base = (Path(runs) / "foam-box").resolve()
    if not base.is_dir() or base.parent != Path(runs).resolve():
        return []
    sources = {}
    for side in ("upper", "lower"):
        for path in sorted(base.rglob(side + "-*.jsonl")):
            if path.is_file() and path.resolve().is_relative_to(base) and not path.is_symlink():
                key = (path.parent.relative_to(base), path.name.split("-", 1)[1])
                sources.setdefault(key, {})[side] = path
    records = []
    for (directory, suffix), files in sorted(sources.items()):
        parts = {k: _read(p, k == "upper") for k, p in files.items()}
        modes = parts.get("lower", {}).get("modes", [])
        mode = modes[0] if len(modes) == 1 else "unknown"
        digest = sha256(json.dumps([str(directory), suffix, parts], sort_keys=True).encode()).hexdigest()
        records.append(
            dict(
                id=digest,
                label=f"{directory.name} / {suffix[:-6]}",
                mode=mode,
                upper=parts.get("upper"),
                lower=parts.get("lower"),
            )
        )
    return records
