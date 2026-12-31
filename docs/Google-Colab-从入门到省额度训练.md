# Google Colab 从入门到省额度训练

第一次用 Colab，先用 CPU 训练一个小模型，保存到 Google Drive，换一台云端机器接着跑。学会这一步，再用 GPU 训练 SmolVLA。

| 你手上有什么 | 从哪里开始 |
| --- | --- |
| 只有这篇教程、浏览器和 Google 账号 | 第 1～3 节。代码可以直接复制，不需要显卡、项目文件或自己的数据集 |
| 拿到了 SmolVLA 的笔记本和仿真数据 | 第 4 节。直接用网页版，Windows 和 Mac 都可以 |
| Mac 已经装好 Kuavo 训练台 | 第 5 节。双击提交，不必每次重新填写参数 |

**最省额度的习惯是先备齐文件，再连接 GPU。** 任务结束后确认结果已保存，立即释放运行时。关掉网页不能证明计费已经停止。

## 1. 先认识三个地方

打开 [Google Colab](https://colab.research.google.com/)，登录自己的 Google 账号，点「新建笔记本」。把笔记本改名为「第一次训练」，确认已保存到自己的云端硬盘。

| 名称 | 里面放什么 | 下次还能用吗 |
| --- | --- | --- |
| 笔记本 `.ipynb` | 文字、代码和保存下来的输出 | 保存后能重新打开，代码要重新执行 |
| 运行时，通常以 `/content` 为工作目录 | 正在工作的云端机器、安装的库、内存里的变量和临时文件 | 删除运行时后会丢失。切换 CPU 和 GPU 时也要按换机器准备 |
| [Google Drive](https://drive.google.com/) | 主动写进去的数据集、模型、训练断点 | 同一账号下重新挂载后可以读取 |

**保存笔记本不会自动保存训练进度。** 要从上次的进度继续训练，还得把模型参数、优化器状态和已完成的步数一起保存。这份文件叫「断点」。[Google 官方常见问题](https://research.google.com/colaboratory/faq.html?hl=zh-cn)介绍了运行时和云端硬盘的区别。

## 2. 第一次练习，用 CPU 学会断点续训

在菜单「运行时 → 更改运行时类型」中选 Python 3，硬件加速器选「无」或 CPU，点保存。部分中文界面把「运行时」译作「代码执行程序」。

每段代码放进一个独立的代码单元格。点「+ 代码」新增，点左侧 ▶ 或按 **Shift + Enter** 执行。等上一个单元格跑完再运行下一个。

### 第一个单元格，检查拿到了什么机器

```python
import shutil
import torch

print("PyTorch 版本", torch.__version__)
print("计算设备", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU")
print("临时盘可用空间", round(shutil.disk_usage("/content").free / 2**30, 1), "GiB")
if torch.cuda.is_available():
    print("显存", round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1), "GiB")
```

本次练习看到 `CPU` 就对了。如果显示了显卡型号，先删除这个运行时，改选 CPU 后再连接。以后选了 GPU 也能用这段代码核对实际型号。**临时盘空间和显存是两回事**，临时盘再大也不能代替显存。

### 第二个单元格，连接自己的 Google Drive

```python
from google.colab import drive
drive.mount("/content/drive")
```

按提示选择账号并授权。挂载后，笔记本里的代码可以读写你的云端硬盘。只给你信任并了解用途的笔记本授权，不要把密码或验证码写进代码。

### 第三个单元格，跑前 50 步

让模型从五组数字里找出规律 `y = 2x + 1`。输入 3 时，正确答案是 7。下面的代码会自己生成训练数据。

```python
from pathlib import Path
import torch

目标步数 = 50
根目录 = Path("/content/drive/MyDrive")
if not 根目录.is_dir():
    raise RuntimeError("请先运行第二个单元格挂载 Drive")
目录 = 根目录 / "Colab入门练习"
目录.mkdir(exist_ok=True)
断点 = 目录 / "linear-v1.pt"

torch.manual_seed(7)
x = torch.arange(-2, 3, dtype=torch.float32).reshape(-1, 1)
y = 2 * x + 1
模型 = torch.nn.Linear(1, 1)
优化器 = torch.optim.SGD(模型.parameters(), lr=0.1, momentum=0.5)
已完成 = 0

if 断点.is_file():
    状态 = torch.load(断点, map_location="cpu", weights_only=True)
    模型.load_state_dict(状态["model"])
    优化器.load_state_dict(状态["optimizer"])
    已完成 = 状态["step"]

print("上次已完成", 已完成, "步")
for 步数 in range(已完成 + 1, 目标步数 + 1):
    损失 = (模型(x) - y).square().mean()
    优化器.zero_grad()
    损失.backward()
    优化器.step()
    if 步数 % 25 == 0 or 步数 == 目标步数:
        临时文件 = 断点.with_suffix(".tmp")
        torch.save({"step": 步数, "model": 模型.state_dict(),
                    "optimizer": 优化器.state_dict()}, 临时文件)
        临时文件.replace(断点)
        print("已保存第", 步数, "步，损失", 损失.item())

print("输入 3，预测值", 模型(torch.tensor([[3.0]])).item())
```

第一次运行应看到上次已完成 0 步，随后保存第 25、50 步，预测值接近 7。打开 Drive 的「我的云端硬盘 → Colab入门练习」，应能看到 `linear-v1.pt`。断点的保存方法可参考 [PyTorch 官方教程](https://docs.pytorch.org/tutorials/beginner/saving_loading_models.html)。

### 第四个单元格，同步文件，再释放机器

```python
from google.colab import drive
drive.flush_and_unmount()
```

等它完成后，点「运行时 → 断开连接并删除运行时」。再进入「管理会话」，确认刚才那台机器已消失。**如果提示同步失败，先把重要文件下载到电脑，再删除运行时。**

### 验收，换一台 CPU 继续到 100 步

重新打开刚才保存的笔记本，仍选 CPU。依次运行第一、第二个单元格，把第三个单元格中的 `目标步数 = 50` 改成 `目标步数 = 100`，再运行它。

- 看到「上次已完成 50 步」，随后保存第 75、100 步，说明换机器续训成功。
- 如果显示 0 步，先核对账号和文件路径。如果已经显示 100 步，再运行不会多训 100 步。
- 练习结束后，重复第四个单元格和释放操作。

## 3. 什么时候值得开 GPU

第 2 节的小练习始终用 CPU 计算。自己写 PyTorch 训练代码时，即使申请到了 GPU，也要把模型和输入放到 GPU 上才能加速。第 4 节的 L4 笔记本已经处理好了这一步。

Colab 用 **CU（计算单元）** 表示额度。申请前在「更改运行时类型」查看可选卡型，连接后点右上角的内存或磁盘用量条，打开「资源」面板，核对剩余额度和当前费率。可用型号和供应量会变化，付费账号也可能暂时分不到指定显卡。

**预计用量 ≈ 每小时费率 × 实例占用分钟数 ÷ 60**。例如页面显示 2.73 CU/小时，占用 10 分钟约用掉 0.455 CU。要把授权、安装、下载、训练和保存结果的时间都算进去。CPU 在部分账号上也会消耗 CU。

下面是一次 SmolVLA 仿真对照，批量 12，取同一个 1,200 步计划的前 200 步，精度设置一致。数据仅供估算。

| 当次实测 | T4 | L4 |
| --- | ---: | ---: |
| 当时费率 | 1.32 CU/小时 | 2.73 CU/小时 |
| 纯训练 200 步 | 186.33 秒 | 38.40 秒 |
| 纯训练估算用量 | 0.0683 CU | 0.0291 CU |

这次 L4 每小时更贵，但完成同样的训练步数更省。**那次成功的 L4 会话从准备到释放约 5 分钟，估算共用 0.23 CU**。把之前安装失败的尝试和随后短暂重连也算上，合计约 0.41 CU。短任务尤其要留意准备时间。下节的笔记本把总步数直接设成 200，不能用这组历史成绩预测每次的用量。

## 4. 实战，用网页跑 SmolVLA 仿真

这部分需要配套文件。SmolVLA 在这个例子里学习模拟机械臂的抓放动作，使用 32 条训练示范和 4 条验证示范，不连接真机。

### 开 GPU 前，先查文件

| 文件 | 什么时候用 |
| --- | --- |
| `LIBERO-SmolVLA-CPU.ipynb` | 可选。用 CPU 先验证环境、数据和模型 |
| `SmolVLA-L4-200-train.ipynb` | 从基座开始，训练到第 200 步 |
| `SmolVLA-L4-200-resume.ipynb` | 中断后，从同一计划的最近断点继续 |
| `colab-data.zip` | 自己的 Drive 还没有这套仿真数据时，按笔记本提示上传 |

笔记本内含训练脚本，**没有附带数据集**。新账号不会自动获得别人的 Drive 缓存。缺少数据包时，先向提供教程的人确认能否取得授权副本。脚本按固定版本从 Hugging Face 获取 `lerobot/smolvla_base` 和 `HuggingFaceTB/SmolVLM2-500M-Video-Instruct`，也能从自己的 Drive 恢复，无需手动下载权重。

### 按顺序操作

1. 在 [Colab 首页](https://colab.research.google.com/) 点「上传笔记本」。如果已打开别的笔记本，用「文件 → 上传笔记本」。选 `.ipynb` 文件，数据 ZIP 稍后再传。
2. **可选的无卡检查**。打开 CPU 版，选 CPU，勾选 `prepare_only` 和 `auto_release`，点一次 ▶。授权 Drive，按提示上传数据 ZIP。看到「准备完成」后确认已释放。首次 L4 仍需安装 CUDA 专用依赖，CPU 上的虚拟环境不会整套搬过去。
3. **正式训练**。打开 L4 的 `train` 版，在「更改运行时类型」里选 L4。取消勾选 `prepare_only`，保留 `auto_release`，点一次 ▶。若没有 L4 可选，先别运行这个版本，它会核对实际卡型。
4. **看进度**。首次运行需要准备环境和模型。日志里的 `loss` 是训练误差，`saved_step` 是已经保存的步号。这份笔记本会在第 100 和第 200 步保存断点。看到「训练完成」后，在「管理会话」确认实例已释放。不要为查看结果再次点击运行。
5. **中断后续训**。举例来说，第 137 步中断，最近一次保存是第 100 步。用同一账号打开 `resume` 版，保持批量 12、总步数 200 和全部 64 个验证窗口，看到 `resumed_step` 为 100 后会从第 101 步接着跑。首次断点写入前中断且没有旧断点，才需要重新开始。

**注意不要选错文件。** `train` 版会从头开始，第一次成功保存会替换同配置的旧断点。想保留旧实验时，先在 Drive 另存一份断点。

### 去哪里看结果

打开「我的云端硬盘 → KuavoTraining → LIBERO-SmolVLA」。

| 目录 | 内容 |
| --- | --- |
| `datasets/`、`packages/`、`models/` | 仿真示范、依赖安装包、基座模型缓存。可跨实例复用 |
| `checkpoints/` | 每组配置最近一次保存的 `latest.pt`，用于续训 |
| `runs/` | 网页版指标压缩包。打开 `setup.json` 看准备耗时与来源，打开 `metrics.jsonl` 看训练和验证记录 |

指标包不含完整末步模型。若要下载完整权重，在运行前取消勾选 `auto_release`。训练结束后按日志里的「工作目录」，从左侧文件栏进入对应的 `result/step-200/`，下载其中的模型和配套配置文件。再用第 2 节第四个单元格同步 Drive，手动释放。**保留实例等待下载的时间也会计入占用。**

### 遇到问题先查这三项

| 现象 | 怎么处理 |
| --- | --- |
| 只看到「准备完成」，没有训练步号 | 检查是否勾选了 `prepare_only`。正式训练用 L4 版，取消勾选后再运行 |
| 换了机器又在安装或下载 | 新机器需要重新装库。查看 `setup.json` 判断是否复用了安装包和模型。准备耗时不含 Drive 授权、数据查找及补传 |
| 提示找不到匹配的断点 | 先确认旧实例已释放，再核对 Drive 账号、数据、总步数、批量、验证设置和 `latest.pt`。恢复成功前别直接改用从头训练版 |

## 5. 已有 Mac 训练台，如何一键调用

这一节只适用于装好项目环境、Google Colab CLI 并具备本项目数据的 Mac。第一次使用时在终端执行 `colab usage`，按 Google 提示授权。只看本机设置可在项目根目录运行 `./Colab一键训练.command --check`，不会申请实例。

| 想做什么 | 双击项目根目录文件 | 或点训练台「新建训练」顶部按钮 |
| --- | --- | --- |
| 从基座开始 | `Colab一键训练.command` | 申请 Colab L4 并训练 |
| 接着上次跑 | `Colab断点续训.command` | 断点续训 |

这两个入口都会直接提交 L4 任务。保持 Mac 联网和唤醒，按提示授权 Drive，再回 Mac 弹窗点「继续」。在「训练任务 → 本机」查看日志。任务完成后会尝试回收权重、同步并释放本次创建的实例。

若 CLI 明确拒绝分配且已确认没有活动实例，训练台会打开网页版。看到首页就上传访达选中的笔记本，看到笔记本就核对硬件后点运行。网页任务在 Colab 中查看，别同时再提交一份本机任务。

### 给带练的人

在有原始仿真数据的项目根目录执行以下命令，仅生成本地文件，不启动训练。最后一条命令要求目标文件尚不存在。

```bash
./Colab一键训练.command --export
./Colab断点续训.command --export
.venv/bin/python -B -m pipeline.libero_smol.colab_notebook --dataset-zip runs/libero/colab-data.zip
```

两个 L4 笔记本位于 `runs/.platform/colab-l4/`。需要 CPU 版时，在训练台「新建训练」选 Google Colab、CPU，保持 Drive 开启，点「下载网页版笔记本」。只转发有权分享的示范。分享前清除单元格输出，检查是否有账号、私有链接或本机信息。无需提供自己的 Google 账号或登录凭据。

## 6. 下课前检查

- [ ] 重要结果已经出现在自己的 Drive 或电脑里，能找到最新的步号。
- [ ] 在「管理会话」里确认本次运行时已消失。若仍在，确认保存后手动断开并删除。
- [ ] 已安装 [Google 官方 CLI](https://github.com/googlecolab/google-colab-cli) 的人还可以在本机终端运行 `colab sessions` 和 `colab usage`。如果没有别的任务，活动实例数和每小时用量都应为 0。
