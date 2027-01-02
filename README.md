# maimai-ideal-guide

**中文** | [English](README.en.md)

**项目首页** · [模块说明](maimai_rectify/README.md) · [交接文档](docs/HANDOFF.md) · [开发记录](docs/dev_log_README.md) · [Agent 使用说明](AGENTS.md)

舞萌DX（maimai DX）打歌录像的**防抖**与**正视角还原**工具。手机斜着拍、手抖、站位不一的录像，输出保留原视角只去抖的版本，或转成正对机台、8 个判定点和 8 个按键都钉在固定位置的版本。

- **传统 CV 算法，CPU 就能跑**：OpenCV + NumPy + SciPy，不依赖任何学习型模型。YOLO 等检测器只是可选插件，有 GPU 时用来加速。
- **不用手动标点**：自动找机台、挑参考帧、精确校准 8 个判定点。
- **内外圈同步识别**：屏幕（判定点）和按键是同一个相机下不同高度的两层，一起求解，两层不会互相错位。
- **每次出片都带对比视频**（左原片、右成品）。锁不上的段落显示原画面并淡入淡出，不出现黑屏或“未锁定”占位。

> 本项目是玩家自制的录像处理工具，与 SEGA 及舞萌DX官方无关。

## 能输出什么

| 成品 | 说明 | 脚本 |
|---|---|---|
| 防抖版（推荐默认） | 保留拍摄视角，只去掉手抖 | `stabilize.py` |
| 回正机台版 | 正对机台：屏幕 + 8 键 + 机台外壳 | `render3.py … cabinet` |
| 纯屏幕版 | 只有圆形屏幕，正对、对齐 8 个判定点（谱面/判定识别用） | `render3.py … screen_only` |
| 版式合成版 | 把上面的成品排进横屏 / 竖屏画布：焦点内清晰，焦点外模糊、压暗、着色（不裁画面），可加自定义蒙版、画中画、贴图 | `compose.py` |

辅助工具：外部音乐自动对点（`audio_sync.py`）、simai 谱面解析和叠加（`chart.py`）、剪辑软件工程导出（AE / Premiere / 达芬奇 / Final Cut / 剪映，`export_editors.py`）、YOLO 训练集自动导出（`export_yolo.py`）。

## 原理一句话

所有模块共用一个**规范坐标**：屏幕圆心为原点，判定环半径为 1，8 个判定点和按键在 22.5° + 45°·k。每帧求一个“画面 → 规范坐标”的单应。机台上高度为 h 的点（按键凸出、黑色边沿也凸出）满足

```
画面位置 = G_s·(x, y, 1) + h · w
```

其中 G_s 是屏幕单应，w 是随相机姿态缓慢变化的视差向量。这一个模型同时解释了按键层的偏移、斜拍时黑边“一边多一边少”，以及两层拼接的重影，而且不需要相机内参（iPhone 的电子防抖每帧都会改内参）。

## 安装

**Windows 最简单：** 到 [Releases](https://github.com/uesrbai/maimai-ideal-guide/releases) 下载 `maiig-setup.exe`，双击运行。
安装程序**没有数字签名**，Windows 会提示“无法验证发布者”或“Windows 已保护你的电脑”：点“运行”，或“更多信息 → 仍要运行”即可。
想让解压出来的脚本都不再提示，可以在 PowerShell 里对文件夹运行 `Get-ChildItem -Recurse 文件夹 | Unblock-File`。

**或者用一键启动脚本。** 在 GitHub 页面点 Code → Download ZIP，解压，然后：

| 系统 | 双击 / 运行 |
|---|---|
| Windows | 双击 `maiig.bat` |
| Mac | 双击 `maiig.command`（第一次如果提示“无法验证开发者”：右键 → 打开） |
| Linux | 终端里 `bash maiig.sh` |

脚本先把 Python 3.10+、ffmpeg、maiig 本身和可选的 GPU 组件全部检查一遍，**缺的列成一张清单，只问一次**（全部装 / 只装必需的 / 都不装），你确认了才装（Windows 用 winget，Mac 用 Homebrew，Linux 用系统包管理器）；
maiig 装在单独的环境 `~/.maiig/venv` 里，不影响系统的 Python。检测到 NVIDIA / AMD / Intel 显卡或 Mac M 系列芯片时，还会问要不要装 GPU 路线的推理组件（可选）。
都装好后问你打开**终端界面**还是**网页界面**（输入 `2!` 这样后面加感叹号就记住选择，`maiig ui --default ask` 改回每次都问）；以后每次也是双击它。只想检查不安装：加 `--check`。

**界面语言**：中文 / 日本語 / English，默认跟系统语言。改用 `maiig lang ja`（`zh` / `en`），网页界面右上角下拉框、终端界面 Ctrl+L 也能切换；安装脚本和 bat 也按这个语言显示。

**版本**：终端界面标题栏、网页界面左上角和 `maiig --version` 都显示当前版本（如 `v0.1.0 (296ba8c)`，括号里是提交号）；有更新时会写出能升到哪一版。

**选视频**：点“浏览 / 在这台电脑上选”会打开系统自己的选文件窗口；常见格式都能用（.mov .mp4 .mkv .avi .webm .flv .ts .m2ts .wmv 等）；
也可以直接贴网络视频链接，先下载再处理（视频文件直链直接下；B 站 / YouTube 等网页链接要可选组件 yt-dlp，一键启动会问要不要装；只处理你有权使用的视频）。

**卸载**：`maiig uninstall`（Windows 也可以 `maiig-setup.exe --uninstall`）。删掉 `~/.maiig`（独立环境、模型、设置）和 PATH 里的 maiig 入口；**不删**你出好的成品、ffmpeg 和 Python。

**更新**：启动时（最多每 12 小时一次）检查 GitHub 上有没有新版本和新模型，有就先问你；`maiig update --auto auto` 改成自动更新，`--auto off` 不检查。
随时手动更新：`maiig update`；界面里按 Ctrl+U。程序从 GitHub 的源码包更新（不需要装 git），模型装到 `~/.maiig/models/`。

**熟悉命令行的话：**

```bash
pipx install git+https://github.com/uesrbai/maimai-ideal-guide
```

装好后在任意终端都能用 `maiig` 命令。没有 pipx 也可以用 `pip install git+https://github.com/uesrbai/maimai-ideal-guide`。

- 需要 Python 3.10+ 和 ffmpeg：macOS `brew install ffmpeg`；Windows `winget install Gyan.FFmpeg`；Linux `sudo apt install ffmpeg`。
- 运行 `maiig check` 检查环境。
- 不需要显卡，默认用全部 CPU 核。实测 4 核上三种成品全出约为视频时长的 11 倍（2.4 分钟的真实视频 26 分钟），核越多越快（跟踪等步骤是串行的，提速有上限）。

## 快速开始

在终端输入：

```bash
maiig
```

打开交互界面：选视频 → 勾选要出的成品 → 开始，界面里能看到每一步的进度和日志，跑完点“打开输出目录”。中途停止后再开始，已完成的步骤会自动跳过。

也可以一条命令跑完（适合脚本和 Agent）：

```bash
maiig run IMG_5980.mov                       # 默认三种成品都出，输出到 ./maiig_out/IMG_5980
maiig run IMG_5980.mov -m stab -o out        # 只出防抖版
maiig metric ./maiig_out/IMG_5980            # 对成品跑独立稳定性指标
maiig run IMG_5980.mov -j 8                  # 指定用几个核（默认全部）
maiig run IMG_5980.mov --no-song-screen      # 回正机台版不带上方的歌曲屏（默认带）
maiig --help
```

### 网页界面

```bash
maiig web                                    # 本机打开（地址和端口打印在终端里，一直运行到按 Ctrl+C 或在网页里点“停止服务”）
maiig web --host 0.0.0.0                     # 给手机、局域网、frp / 域名访问：会打印带访问口令的链接
```

浅黄色、左侧导航的网页界面：选视频（这台电脑上直接选，手机或别的电脑上可以上传）→ 勾成品、看预计耗时 → 开始处理；
处理中随时看每一步的进度和日志、打开画面框定位器标点；完成后在网页里直接播放对比视频、下载成品，还能打分析包、生成贡献包。
页面只用相对地址，frp 或反向代理把端口映射到域名就能用；开放给局域网或外网时必须带口令（第一次打开带 `?token=…` 的链接，之后浏览器记住）。
终端界面（`maiig`，或双击 `maiig.bat`）照常能用，两个看到的是同一份成品。

### CPU 路线和 GPU 路线（模型）

| 路线 | 怎么找机台 | 需要 |
|---|---|---|
| CPU（默认） | 传统算法：自动找机台、SIFT 跟踪、校准、找回丢失帧 | 只要上面的安装 |
| GPU | 关键点模型：每帧直接找 8 个判定点和 8 个按键（被手挡住的点也会推出来），再以它为起点逐帧用 SIFT 细化、校准两次 | 训练好的模型 + ONNX Runtime；有显卡时快得多 |
| YOLO（可选） | 同上，只是找点的模型换成 Ultralytics YOLO-pose；类别里预留了 tap / hold / 星星等音符，以后有音符标注就能一起识别 | `pip install ultralytics` + 训练好的 YOLO 模型 |

找到点之后的锁定、内外圈联合求解、防抖、回正、版式几条路线完全一样。交互界面“一键出片”页的“路线”下拉框里可以选。

```bash
maiig run 视频 --backend gpu                 # 用模型（auto：有模型且有 GPU 时自动用）
maiig model check                            # 看有没有 GPU、模型在哪
```

训练模型（在有显卡的电脑上；NVIDIA、AMD、Mac M 系列都行，自动识别）：

```bash
pip install torch onnx onnxruntime          # PyTorch 请按显卡去 pytorch.org 选：CUDA（NVIDIA）/ ROCm（AMD，Linux）/ 默认（Mac）
maiig model data 数据目录 --yolo YOLO训练集 --video ./maiig_out/IMG_5142   # 用已经锁定好的结果生成训练数据，不用手标
maiig model train 数据目录                    # 训练，最后导出 kpnet.onnx
maiig model install maiig_model/kpnet.onnx   # 装到 ~/.maiig/models/，之后 maiig run 自动找到

# YOLO 路线（可选）
pip install ultralytics
maiig model yolo-data 数据目录 yolo数据集         # 同一份训练数据转成 YOLO-pose 格式
maiig model yolo-train yolo数据集                # 训练（会下载 yolo11n-pose 预训练权重）
maiig model install maiig_yolo/yolo/weights/best.pt
maiig run 视频 --backend yolo
```

推理加速：NVIDIA 装 `onnxruntime-gpu`；Windows 上的 AMD / Intel 显卡装 `onnxruntime-directml`；Mac 用默认的 `onnxruntime`（CoreML）。

### 画面框定位器和分析包

自动找机台失败、或者想让定位更准时，可以手动标一下：

```bash
maiig mark IMG_5980.mov                      # 浏览器里打开（只在本机，不联网）
```

- 按住 `I` 点鼠标左键：**内框**（判定环上的点，≥5 个自动拟合椭圆）；按住 `O`：**外框**（按键圈，点在 8 个按键的中心，不是外面的光圈）；
  按住 `D`：判定点（最准，可选）；按住 `R` 连续点：自定义分区（松开起名）。内框、外框每帧各只有一个。
- 删除：`I` / `O` / `D` / `R` + `Delete`；撤销：`Z`；空格播放，方向键逐帧。标注自动保存到 `<输出目录>/marks/marks.json`。
- 之后 `maiig run` 会直接用标注初始化，跳过自动找机台。

想把问题反馈给开发者改进算法：

```bash
maiig pack ./maiig_out/IMG_5980              # 打包：标注 + 标注帧对照图 + 缩略图 + 日志（不含整段视频）
```

分析包里每个标注帧都有一张“你的标注 vs 算法结果”对照图，`summary.json` 里有把标注换到正视坐标后的偏差（圆心偏移、圆不圆）。
包里的图是视频画面，发送前请自己看一眼。交互界面“一键出片”页也有这两个按钮。

愿意让自己的录像帮着改进模型（本项目开源，模型越练越准，大家都受益）：

```bash
maiig contribute ./maiig_out/IMG_5980 --submit   # 抽帧 + 自动生成的 16 点标注，打成训练数据包（≤ 24 MB），并打开预填好的 Issue 页面
```

包只在本机生成，**不会自动上传**：看过里面的画面没问题，把 zip 拖进打开的 Issue 页面提交（界面上是“贡献数据”按钮）。
仓库每天自动审查一次（格式、标注几何是否一致、和已有数据是否重复、画面里有没有人脸），通过的合入公开的训练数据集
（Release `dataset`），结果回复在 Issue 里；检测到人脸的转人工确认。维护者用 `maiig model fetch-data` 下载合并后的数据训练模型，
发布到 Release `models` 后，所有人的客户端会自动拿到新模型。

### 实时模式（测试版，接 OBS）

边拍边出：摄像头 / 采集卡 / 网络流 / 文件进来，防抖或回正后输出给 OBS。声音和画面放在同一个缓冲里一起延迟、一起输出，不会错开。

```bash
maiig live 视频或流地址 --delay 2                          # 默认输出 udp://127.0.0.1:23000
maiig live "video=采集卡名:audio=麦克风名" --device dshow   # Windows 摄像头 / 采集卡（Mac 用 avfoundation，Linux 用 v4l2）
```

- OBS：来源里加“媒体源”，取消“本地文件”，输入 `udp://127.0.0.1:23000`，输入格式填 `mpegts`。声音已经在里面，不用再调同步。也可以 `--out srt://…` / `rtmp://…` 推流，或 `--out 文件.mp4` 录下来。
- `--delay` 整体延迟（秒），可以自己调：0.2 秒只能用过去的画面平滑，会抖；**2 秒（默认）** 平滑已经看全；更长目前没有额外好处。
- `--mode stab`：只防抖，不需要模型。`screen` / `buttons` / `cabinet`：回正，用 mvnet 模型：程序自带一个（`maimai_rectify/assets/mvnet.onnx`，4 段真实视频 + 2 段伪视频训练），`~/.maiig/models/mvnet.onnx` 或 `--model` 可以换成自己训练的；需要 onnxruntime，没装时自动只防抖。
- 识别不可靠的帧用前后帧补，短暂找不到机台保持上一帧，长时间找不到淡出到原画面（不黑屏）；这些地方记在 `*_events.jsonl`，`--mark` 会在右上角用小圆点标出来。
- 回正的精度取决于 mvnet 模型；想用更多视频重新训练（Mac / NVIDIA / AMD，不需要证书）见 [docs/mvnet_train.md](docs/mvnet_train.md)。防抖可以直接用。

### 版式与蒙版

在已出好的成品上排版，不用重跑锁定和渲染：

```bash
maiig layouts                                                  # 内置版式（横屏 / 竖屏 / 画中画 / 带谱面槽位……）
maiig compose ./maiig_out/IMG_5980 -l chart_landscape --chart 谱面.mp4 --right 曲绘.png --preview   # 先出一帧预览
maiig compose ./maiig_out/IMG_5980 -l chart_landscape --chart 谱面.mp4 --right 曲绘.png             # 合成整段（附对比视频）
maiig run IMG_5980.mov -m stab --chart 谱面.mp4 -l chart_portrait                                   # 一条命令里一起出（竖屏）
```

- **谱面示意视频**（`--chart`，放左侧槽位）：外部视频，按音频自动对齐时间线（和主视频的音乐做鼓点互相关），谱面视频时间线外的时段小窗自动淡出。
  对齐是**分段**的：剪辑过的视频（先放高光片段再放完整一遍、中间剪掉一截）每段各自对上，选歌、结算这些没音乐的部分自动跳过。
  同时会找两边的开歌时间和开歌前的节拍声，一起打印出来供核对。不准时在版式里填 `offset` 手动指定。
- **右侧素材**（`--right`）：图片或视频（视频同样自动对时）；不给就保持版式默认（不放）。
- 横屏 `chart_landscape`、竖屏 `chart_portrait` 都带这两个槽位；没给谱面视频时左侧默认放纯屏幕画中画。
- 焦点外和背景默认只模糊、不压暗；相机没拍到的区域由周围画面自动延伸，不再是一块暗色。

自定义：复制 `maimai_rectify/layouts/` 里的 JSON 或 [docs/layout_example/](docs/layout_example/) 改。可以改画布大小、主画面、焦点形状和大小、羽化、区域外的模糊 / 压暗 / 去色 / 着色（或换成纯色、图片），用自己画的蒙版 PNG（白=焦点），加带框图的画中画和 PNG 贴图。字段说明在 `compose.py` 开头。交互界面里的“版式与蒙版”页可以直接调这些参数并预览。

成品在输出目录的 `stab/`、`cabinet/`、`screen/` 里，每种都有成品和左右对比视频 `compare.mp4`。

### 手动逐步运行（开发用）

`maiig run` 内部就是按顺序调用下面这些脚本。原片是 iPhone HDR（HLG）时，先转 SDR + 恒定帧率：

```bash
ffmpeg -i in.mov -vf "fps=30000/1001,zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p" -c:v libx264 -preset ultrafast -crf 14 -c:a copy sdr.mp4
```

以下命令都在 `maimai_rectify/` 目录里运行（每一步的作用见[模块说明](maimai_rectify/README.md)）：

```bash
python track.py sdr.mp4 auto track.npz                                   # 自动找机台、挑参考帧、跟踪
python calibrate.py sdr.mp4 track.npz track_cal.npz --debug cal.jpg      # 中位图上精确校准 8 个判定点
python rescue.py sdr.mp4 track_cal.npz track_cal_template.png track2.npz # 找回丢失帧
python dotlock.py sdr.mp4 track2.npz lockA.npz --eval                    # 第一轮 8 点锁定
python relocalize.py sdr.mp4 lockA.npz reloc.npz                         # 用机台外圈找回选歌/结算等段落

python dotlock.py sdr.mp4 track2.npz lockS.npz --eval --init reloc.npz                    # 屏幕层：8 点锁定
python dotlock.py sdr.mp4 track2.npz lockB.npz --eval --init lockS.npz --buttons-only     # 按键层
python jointlock.py fuse lockS.npz lockB.npz lockSf.npz lockBf.npz                         # 估视差，两层一致
python dotlock.py sdr.mp4 track2.npz lockJ.npz --eval --init lockSf.npz --joint lockBf.npz --joint-buttons lockJB.npz   # 内外圈联合锁定

python stabilize.py sdr.mp4 lockJ.npz out_stab                           # 防抖版（报告里附独立稳定性指标）
python render3.py sdr.mp4 track2.npz out_cab cabinet 720 lockJ.npz lockJB.npz       # 回正机台版（按高度取样）
python render3.py sdr.mp4 track2.npz out_scr screen_only 720 lockJ.npz lockJB.npz   # 纯屏幕版
```

## 检查与回归

```bash
python maimai_rectify/shake_metric.py out_stab/compare.mp4 --half right   # 独立稳定性指标：只看画面，不读锁定文件
python tools/stability_regress.py <YOLO训练集目录>                         # 稳定性回归（合成用例 + 已有成品）
tools/test_autoinit.sh <YOLO训练集目录>                                     # 自动初始化回归
python tools/compare_render.py <YOLO训练集目录> IMG_5980 cmp.jpg            # 回正渲染同帧对比
```

## 文档

| 文档 | 内容 |
|---|---|
| [模块说明](maimai_rectify/README.md) | 每个脚本做什么、主流水线顺序、数据文件字段 |
| [交接文档](docs/HANDOFF.md) | 当前状态、红线、剩余任务和验收标准（权威）；§8 是各轮进展和验收数字 |
| [开发记录](docs/dev_log_README.md) | 原型逐版（v3～v14）的命令和做法 |
| [最初方案](docs/original_design.md) | 12 月初的整体方案（模块拆分、里程碑），方向以交接文档为准 |
| [对比图](docs/images/) | 关键问题的前后对比截图 |
| [版式示例](docs/layout_example/) | 自定义版式 JSON + 蒙版 + 框图 + 贴图，照着改 |
| [Agent 使用说明](AGENTS.md) | 给替用户操作本工具的 LLM / Agent：怎么装、怎么出片，理解和每个操作都要先经用户同意 |
| [开发规范](CLAUDE.md) | 给修改本项目代码的开发者 / AI：约定、验证方法、踩过的坑 |

## 目录

```
maimai_rectify/   主流水线和工具（各脚本开头的文档字符串有用法）
  cli.py / pipeline.py / tui.py   maiig 命令：一条命令流水线、终端交互界面
  compose.py / layouts/           版式合成：画布、焦点蒙版、区域外处理、画中画、贴图
  autoinit.py / calibrate.py      自动初始化（粗定位 + 中位图精校准）
  track.py / rescue.py / relocalize.py
  dotlock.py / jointlock.py       8 点锁定、内外圈联合锁定
  relief.py / render3.py          按高度取样的回正渲染
  stabilize.py / shake_metric.py  防抖、独立稳定性指标
  assets/                         自动初始化用的小资产（由 tools/build_assets.py 生成）
tools/            评估、仿真、合成测试视频、回归脚本
tests/            稳定性回归用例和基线
data/             三段实测素材的锁定结果（不含视频）
docs/             HANDOFF.md（当前状态和验收数字，权威）、开发记录、最初方案、对比图
```

## 当前状态

已完成并在离线数据上验证过（训练集帧、伪视频、仿真）。详细数字见[交接文档 §8](docs/HANDOFF.md#8-进展记录)。

| 模块 | 结果 |
|---|---|
| 自动初始化 | 三段素材留一法，校准后 8 点误差中位 2.0 / 11.1 / 1.4 px（1080 宽）；4861 的手臂长期挡住 3 个点 |
| 独立稳定性指标 | 合成抖动校验与真值相差 ≤6%，噪声底 0.09 px |
| 内外圈联合锁定 | 仿真中判定点被挡时屏幕误差 p95 10.1 → 2.9 px；两层相对抖动消失 |
| 按高度取样渲染 | 与旧两层 + edgecrop 一样干净，无拼缝，黑边自动标定，逐帧对称裁切 |
| `maiig` 命令和界面 | 伪视频上一条命令跑通全部步骤和成品；断点续跑；干净环境安装可用 |
| 版式合成 | 6 个内置版式（横屏 / 竖屏）+ 自定义蒙版 / 画中画框图 / 贴图；外部谱面视频按音频自动对时（合成测试误差 9 ms）；单帧预览不到 1 秒，整段 1080p 约 10 帧/秒 |
| 外圈按键变形 | 自动流水线补上键环偏心修正（ringfix），伪视频上偏心 0.13 → 0.006 环半径 |
| 真机斜拍（IMG_5142） | 整段跑通三种成品；防抖版高频抖动 p95 原片 0.42 → 0.25 px（独立指标）；4 核总耗时约 26 分钟（视频 2.4 分钟） |
| 多核 | 锁定、渲染、防抖逐帧并行，结果和单核逐位一致；4 核整条流程约快 1.8 倍 |
| 实时模式（测试版） | 声音画面同步：闪白 / 哔声测试里输出与输入的偏差逐毫秒相同；4 核 CPU 上只防抖 76 帧/秒、回正 30 帧/秒（刚够 30 帧视频）；只防抖高频抖动 p95 0.15 → 0.04 px；回正（自带模型，延迟 2 秒）和离线锁定差 p50 3.6 / p95 6.2 px |

**还没做**：除 IMG_5142 外的新模块还没在原片上整段验收（IMG_5575 没跑）；音符（tap/hold/star）辅助定位的检测器；锁不上屏幕的段落做全局防抖；动态放大；运动相机镜头去畸变；360 全景素材实测。

## 约定

- 主文档用中文；README 和模块说明另有英文版，两种语言的章节一一对应，改一份时同步另一份。
- 长视频一律流式处理，不整段读进内存。
- 交付文件名只用字母、数字、空格和 `._-`。
- 不能出现黑屏或“未锁定”占位，不能有屏幕重影，不加压画面的黑框。

## 隐私

maiig 在你自己的电脑上处理视频，**不会把视频、画面或任何个人信息发到网上**。只有这几种情况会联网，都是你能控制的：
- **检查更新**：启动时（最多每 12 小时一次）向 GitHub 查询最新版本和模型（`maiig update --auto off` 可关闭）；只发普通的下载请求，不带你的任何信息。
- **下载**：安装 / 更新程序和模型时从 GitHub、PyPI 下载；你贴网络视频链接时下载那个视频。
- **贡献数据 / 分析包**：只有你自己点“直接发给维护者”（或 `--upload`）并确认后，才会把那个包传到项目维护者的服务器（不公开）；
  或者你自己在 GitHub 上提交 Issue（公开）。maiig 不会自动上传。维护者怎么部署接收服务见 [docs/contrib_server.md](docs/contrib_server.md)。
- **匿名使用统计（可选，默认关）**：第一次启动时问你一次，只有你同意了才发。只发版本、系统、语言、用了哪个功能和路线、成功或失败在哪一步、耗时和视频长度 / 分辨率的大概档位、一个随机安装编号（同意后才生成，关掉就删）；
  不发视频和画面、文件名和路径、网址、用户名、电脑名。随时可以关：`maiig config telemetry off` 或网页“环境与更新”页；`maiig config telemetry show` 看会发什么，发过的内容记在 `~/.maiig/telemetry_sent.jsonl`。
  没有设置统计地址时什么都不发，也不会问。
- **网页界面**默认只能本机打开；只有你用 `--host 0.0.0.0` 启动时，局域网里带口令的人才能访问。

## 代码签名

目前发布的 Windows 安装程序没有数字签名（运行时的提示见上面的“安装”）。构建流程已经接好了 SignPath 开源免费签名：
以后要签，只要申请下来后在仓库设置里加上 `SIGNPATH_API_TOKEN` 和 `SIGNPATH_ORGANIZATION_ID`，并把这一节换回 SignPath 要求的“Code signing policy”说明。

## 许可协议

本项目以 [GNU AGPL-3.0](LICENSE) 开源：可以自由使用、修改、再分发；分发修改版、或把修改版作为网络服务提供给别人用时，
要以同样的协议公开源代码。仓库：https://github.com/uesrbai/maimai-ideal-guide
