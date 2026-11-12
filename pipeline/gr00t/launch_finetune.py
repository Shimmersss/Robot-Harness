"""用 NVIDIA 的训练入口运行 Kuavo，并允许为较小显存选择 8 位 AdamW。"""

from pathlib import Path
import runpy
import sys


def main():
    # 平台把工作目录设为 Isaac-GR00T 根目录。
    sys.path.insert(0, str(Path.cwd()))
    from gr00t.experiment import experiment

    optimizer = sys.argv.pop(1)
    if optimizer not in ("adamw_torch", "adamw_bnb_8bit"):
        raise SystemExit("不支持的 AdamW 优化器")
    original_run = experiment.run

    def run_with_optimizer(config):
        config.training.optim = optimizer
        if config.training.max_steps <= 100:
            config.training.logging_steps = 1
        print(f"Kuavo optimizer: {optimizer}", flush=True)
        return original_run(config)

    experiment.run = run_with_optimizer
    runpy.run_module("gr00t.experiment.launch_finetune", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
