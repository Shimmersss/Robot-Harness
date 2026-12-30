# GR00T N1.7 上位机离线推理交接

截至 2026-12-11，方块入盒的 GR00T N1.7 已在 Jetson AGX Orin 上完成断网推理验收。现有三路相机、四步去噪配置的热态客户端请求耗时 **0.61–0.75 秒**，首次请求 **1.86 秒**。下一步是用同一检查点和留出数据，继续优化动作头并量化收益及动作误差。

## 操作范围

- 先读 [AGENTS.md](../AGENTS.md)。这轮只做上位机离线推理，保持宿主 JetPack 5.1.4。所有测试使用录制数据、`--network=none` 容器和容器内 `127.0.0.1`，挂载只读模型、源码与数据。临时实验写入上位机项目 NVMe 目录。
- 本文的命令只做离线推理，不包含任何机器人动作。上真机按[部署顺序](../pipeline/README.md#gr00t-上机部署deploygroot)，授权规则见 [AGENTS.md](../AGENTS.md)。原厂代码和常驻服务保持原样。
- SSH 入口、内网转发路径见 [machines.md](../machines.example.md)。00:32 复查时 Mac mini 中继可登录，上位机转接超时。恢复连接后先只读核对，不据此推断上位机开关机状态。

## 已验收的环境

| 项目 | 已验证的值 |
| --- | --- |
| 上位机 | AGX Orin 64 GB，ARM64，SM 8.7；JetPack 5.1.4 / L4T R35.6.0 |
| NVMe 工作目录 | `/media/data/kuavo_vla-gr00t-jp5-build`，下文记为 `$root` |
| 独立 Docker socket | `$root/run/docker.sock` |
| 推理镜像 | `kuavo-gr00t:jp5-foam-box`，ID `sha256:b773811bbdb13e6eec5390d7b1c3a4a16e4376dc14b96de946a97ad00211404a` |
| 镜像运行时 | Ubuntu 22.04、Python 3.10、CUDA 11.8 兼容库、PyTorch 2.7.1、torchvision 0.22.1、Transformers 4.57.3 |
| GR00T 源码 | `$root/gr00t-source`，验收时只读挂载到 `/opt/isaac-gr00t` |
| 项目源码副本 | `$root/kuavo-source`，验收时只读挂载到 `/opt/kuavo_vla` |
| 检查点 | `$root/weights/foam-box-hold2-8000-b16/checkpoint-8000`，15 个文件在 NVMe 上已通过 SHA-256 核对 |
| 视觉语言基座 | `/media/data/models/nvidia/Cosmos-Reason2-2B`，跑验收时用原脚本的只读挂载路径 |
| 留出数据 | `$root/verification-data`，GR00T v2.1，B2 为 episode `4`，已验收帧为 `16`、`64`、`128` |

`kuavo-gr00t:jp5-foam-box` 提供运行时，策略代码通过只读挂载注入。已将 [policy_server.py](../pipeline/deploy/groot/policy_server.py) 同步到上位机项目源码副本。上位机的 `kuavo-source/offline_foam_box_container.sh` 在启动策略服务时启用 `--linear-vision-patch` 和 `--denoising-steps 4`。命令行开关默认关闭，其他调用者沿用原路径。后续改策略代码可同步到这个工作目录，无需重编 PyTorch 或重做镜像。

镜像的 PyTorch 构建关闭了 cuDNN、FlashAttention 和 memory-efficient attention。原 `Conv3d` 对已经切好的每个 `2 × 16 × 16` 图像块逐个计算。在已验收的路径里，每块只需一个投影，改用同一组权重和偏置做批量线性投影，之后恢复原来的张量形状。这个改动保留三路输入和四步去噪。带 cuDNN 的 PyTorch 尚未做同机对照，重编也未列为下一步。

## 复测流程

登录上位机后，先验证独立 Docker 和目标镜像。重启会中断手动启动的独立 Docker daemon 和后台任务。若 socket 不可用，按独立配置恢复，保留 `$root/docker-data`。此前使用 `$root/docker-config.json`、`$root/run/docker-exec`、`$root/run/dockerd.pid` 和 `nvidia` 容器运行时。继续通过专用 socket 操作。

```bash
root=/media/data/kuavo_vla-gr00t-jp5-build
test "$(findmnt -no SOURCE --mountpoint /media/data)" = /dev/nvme0n1p1
sudo -n docker -H "unix://$root/run/docker.sock" image inspect kuavo-gr00t:jp5-foam-box --format '{{.Id}}'
sudo -n docker -H "unix://$root/run/docker.sock" ps --format '{{.Names}} {{.Status}}'
grep -n -- '--linear-vision-patch' "$root/kuavo-source/offline_foam_box_container.sh"
```

现有 `$root/weights/run_foam_box_offline.sh` 启动断网容器，执行 CUDA 自检和真实录制帧请求。复测时给日志单独建目录，保留原验收证据。下面只改验收脚本的日志挂载，然后执行副本。先确认同名验收容器未运行。

```bash
out=$(mktemp -d "$root/evidence/n17-performance/recheck.XXXXXXXX") || exit 1
sed "s|src=\$root/evidence,dst=/evidence|src=$out,dst=/evidence|" \
  "$root/weights/run_foam_box_offline.sh" > "$out/run.sh" &&
  grep -F "src=$out,dst=/evidence" "$out/run.sh" &&
  bash "$out/run.sh" > "$out/progress.log" 2>&1
```

检查 `progress.log` 的 `PASS`、`OFFLINE_INFERENCE_COMPLETE` 和 `OFFLINE_EXIT=0`。`n17-torch-gpu.json` 应记录 `sm_87`，网络接口仅有 `lo`。三帧均须返回有限的 16 步动作张量，左右臂各 7 维、左右手各 6 维。

验收帧要覆盖抓放。原来的 16、64、128 三帧里手都没动，看不出优化有没有影响抓放。先把 Mac 上的 [groot_server_check.py](../pipeline/eval/groot_server_check.py) 同步到 `$root/kuavo-source`，再在 `offline_foam_box_container.sh` 调用它的地方加 `--hand-events`，B2 会多测 141、149、310、318。分段计时脚本直接写 `--frames 16 64 128 141 149 310 318`。这两处都还没在上位机上做过。

## 性能基线与证据

| 测试 | 结果 |
| --- | --- |
| 原卷积，预热后同帧分段基准 | 11.58–11.84 秒，其中图像块投影 10.93–11.23 秒 |
| 线性投影，预热后同帧分段基准 | 0.55–0.62 秒，投影 0.35–0.60 毫秒，耗时中位数约快 19.3 倍 |
| 线性投影，完整客户端验收 | 1.8627、0.7534、0.6113 秒，首值为冷请求，三帧均通过 |
| 线性投影后的阶段中位数 | 视觉语言骨干 234 毫秒，其中视觉编码 150 毫秒、语言侧 62 毫秒；四步动作头 279 毫秒，其中 DiT 259 毫秒 |
| 固定随机种子的输出对照 | 上述三帧在两种图像块投影下，16 步、26 维输出逐值一致 |

- 本地证据保存在 `runs/`，不会进 Git。优先读 [分段计时](../runs/gr00t-jetpack5/n17-performance/profile.json)、[优化版完整验收](../runs/gr00t-jetpack5/n17-performance/acceptance/n17-foam-box-offline.json)、[断网和 GPU 验证](../runs/gr00t-jetpack5/n17-performance/acceptance/n17-torch-gpu.json)。原镜像和旧推理证据在 [runs/gr00t-jetpack5](../runs/gr00t-jetpack5)，远端副本在 `$root/evidence`，优化对照和验收在 `$root/evidence/n17-performance`。
- [实验分段计时脚本](../runs/gr00t-jetpack5/profile_n17_orin.py) 在本地 `runs/`，远端副本是 `$root/evidence/n17-performance/profile_n17_orin.py`。可在沿用现有验收挂载的断网容器内，通过 `--cases baseline linear_patch --frames 16 64 128 --out ...` 对照。该脚本直接读取录制数据并调用策略，另用现有验收入口核对完整客户端请求时延。
- 已保留最终镜像、安装包、模型、源码和证据。独立 Docker 的构建临时容器和下载缓存已清理。当前工作树有既有改动，交接以现有工作区和上位机 NVMe 为准。

## 接手后的优先顺序

**2026-12-11 起按 [推理优化计划](GR00T-N1.7-推理优化计划.md) 的步骤和达标标准执行**，与下文顺序不同时以计划为准。**其中离线部分已全部完成：请求中位数约 0.41 秒，动作与原版逐值相同。** 下文是优化前的记录。

目标是热态请求稳定低于 0.5 秒。[upper_node.py](../pipeline/deploy/groot/upper_node.py) 的 `--async-inference` 能边执行边推理，10 Hz 下现有延迟已够用，按训练的 15 Hz 连续执行要低于约 0.53 秒。

第 1 项之前，建议先试 `torch.compile` 动作头。[英伟达的 Orin 测试](https://github.com/NVIDIA/Isaac-GR00T/blob/main/scripts/deployment/README.md)只编译动作头，就从 357.9 毫秒降到 224.3 毫秒；对方用两路相机和 JetPack 7.2，数字不能照搬。先确认镜像里有没有 Triton，没有可试 `backend="cudagraphs"`。K/V 缓存粗估只省 15–40 毫秒。两项都没在我们的环境里测过。

1. **做保留四步的动作头优化。** 从当前上位机镜像复测四步基线，然后读远端 `gr00t-source/gr00t/model/gr00t_n1d7/gr00t_n1d7.py` 的 `get_action_with_features` 和 `gr00t-source/gr00t/model/modules/dit.py`。一次请求的视觉语言条件在四轮去噪间一致，可以验证交叉注意力各层对这份条件的 K/V 投影能否只算一次。缓存只在单次请求内复用，各层保持原来的权重、注意力掩码和图像/文本分组。先测实际加速和额外显存，再决定是否保留。**这项缓存已实现并通过离线验收，结果见推理优化计划。**
2. **两步去噪单独作为实验。** 分段计时脚本可用 `--cases linear_patch linear_patch_2steps` 对照，并在实验副本中以四步 `linear_patch` 作为动作参考。用同一检查点、同一批留出帧和每帧固定随机种子，记录耗时、四组动作误差、相对四步输出的偏差。按现有计时估计可能少约 0.13 秒，实际收益和动作误差未测。上次尝试续测时 SSH 连接超时，现有验收配置仍为四步。
3. **再看视觉编码。** 当前骨干里视觉编码约 150 毫秒，语言侧约 62 毫秒。已有一次缩减未使用词表输出的对照，词表层少约 8 毫秒，端到端中位数无稳定改善。后续可以先保持现有输入尺寸和三路相机，评估视觉编码的算子融合。改分辨率或量化前，准备覆盖方块与盒口细节的留出样本。

每个候选方案先在独立断网容器中比较热态和首请求耗时、输出形状及有限性、固定种子下的 26 维逐项差异，再查看相对记录动作的分组误差。只有三帧验证了现有线性投影的逐值一致，进一步的性能和稳定性结论需要扩大留出样本。每次结果写入 [WORKLOG.md](../WORKLOG.md) 顶部，再更新这份交接。
