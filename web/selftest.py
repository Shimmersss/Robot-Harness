#!/usr/bin/env python3
"""管线自检：不做任何训练，只按训练日志的格式输出模拟数值，用来验证网站的任务流程。"""
import argparse
import math
import random
import time

parser = argparse.ArgumentParser()
parser.add_argument("--steps", type=int, default=2000)
args = parser.parse_args()

print("【自检】以下是模拟日志，不是真实训练结果。", flush=True)
lines = 100
for i in range(1, lines + 1):
    step = max(1, args.steps * i // lines)
    loss = 0.05 + 1.2 * math.exp(-4.0 * i / lines) + random.uniform(-0.02, 0.02)
    print(f"step:{step} loss:{loss:.4f} lr:1.0e-04", flush=True)
    time.sleep(0.12)
print("【自检】结束。", flush=True)
