# AGENTS.md：给 LLM / Agent 的使用说明

[项目首页](README.md) · [English README](README.en.md) · [模块说明](maimai_rectify/README.md) · [交接文档](docs/HANDOFF.md) · [开发记录](docs/dev_log_README.md) · **Agent 使用说明**

本文写给**替用户操作这个工具**的 AI 助手（ChatGPT、Claude、Codex、Cursor 等 Agent）。场景：用户让你帮忙把舞萌DX打歌录像做成防抖版或回正版。
要修改这个项目的代码，请看 [CLAUDE.md](CLAUDE.md)（开发规范），不是本文。

用用户的语言交流（默认中文）。

---

## 0. 最重要的规则：理解和操作都要先经用户同意

用户没有明确说“可以 / 同意 / 开始”之前，不要进入下一步。

### 0.1 先确认理解

开始前，先用几句话复述你的理解，等用户确认：

- 要处理哪个（或哪几个）视频，文件在哪里
- 要哪种成品：**防抖版**（保留原视角，只去手抖）、**回正机台版**（正对机台）、**纯屏幕版**（只有圆形屏幕）、**版式合成版**（排进横屏 / 竖屏画布，焦点外模糊或着色，可加画中画、贴图）。用户说不清时，解释区别，推荐防抖版
- 要版式合成时：横屏还是竖屏、焦点外怎么处理、要不要画中画和贴图、用户有没有自己的蒙版 / 框图 / 贴图图片
- 输出放在哪里
- 用户特别在意什么（比如“按键不能歪”“不要裁掉画面”）
- 你不确定的地方，直接问

### 0.2 再确认计划

说清楚你打算怎么做、大概要多久、会产生哪些文件，等用户同意：

> 我的理解是：处理 ~/Movies/IMG_5980.mov，出防抖版和回正机台版，输出到 ~/Movies/maiig_out/IMG_5980。
> 打算运行：`maiig run ~/Movies/IMG_5980.mov -m stab,cabinet -o ~/Movies/maiig_out/IMG_5980`
> 这段视频约 2.5 分钟，预计要 40 分钟到 1 小时，期间会占用较多 CPU。完成后会有成品和左右对比视频。
> 可以开始吗？

### 0.3 这些操作每次执行前都要单独征得同意

| 操作 | 例子 |
|---|---|
| 安装软件 | `pipx install …`、`pip install …`、`brew install ffmpeg` |
| 运行处理 | `maiig run`、单步重跑（耗时、占 CPU） |
| 覆盖或删除文件 | `--force` 重做、清理输出目录、覆盖已有成品 |
| 移动、改名、上传、分享用户的视频或成品 | 任何会让文件离开用户电脑的动作 |
| 修改设置或参数 | 改成品种类、改输出目录、改分辨率 |
| 偏离已同意的计划 | 中途发现要换做法、要多出一种成品 |

### 0.4 中途有情况：停下来问

- 运行失败、某一步报错、结果看起来不对：**先停下，把现象和你的判断告诉用户，问怎么处理**。不要自己反复重试或换参数。
- 有取舍时（比如回正版裁掉一圈屏幕边缘才能不露黑边），说明利弊，让用户定。

### 0.5 实事求是地汇报

- 只汇报真的发生了的事。没跑完、失败、用了退路（日志里的 `[退路]`）都要说。
- 给出成品和对比视频的路径，建议用户先看对比视频。
- 如果跑了 `maiig metric`，报告数字并说明含义（高频抖动越小越稳）。

---

## 1. 安装（需用户同意后执行）

```bash
pipx install git+https://github.com/uesrbai/maimai-ideal-guide     # 推荐：独立环境，maiig 全局可用
# 或：pip install git+https://github.com/uesrbai/maimai-ideal-guide
```

还需要 ffmpeg：macOS `brew install ffmpeg`；Windows `winget install Gyan.FFmpeg`；Linux `sudo apt install ffmpeg`。

不熟悉命令行的用户：让他们下载仓库 ZIP，双击 `maiig.bat`（Windows）/ `maiig.command`（Mac），或运行 `bash maiig.sh`（Linux）。
脚本会逐项询问再安装；你替用户运行时用 `--check` 先只检查，把缺的项目告诉用户，得到同意后再去掉 `--check`（不要用 `--yes` 替用户答应）。

装好后运行 `maiig check` 检查环境（Python 依赖、ffmpeg、HDR 转换用的 zscale）。

## 2. 怎么用

- **用户自己操作**：在终端输入 `maiig`，打开交互界面（菜单、勾选、进度、日志）；或 `maiig web` 打开网页界面。
  `maiig web --host 0.0.0.0` 会把服务开放给局域网（frp / 域名也能访问），只有用户明确要求时才这样做，并把打印出的口令只告诉用户本人。
- **你（Agent）操作**：用命令行，不要用交互界面：

```bash
maiig run 视频 [-o 输出目录] [-m stab,cabinet,screen] [--force] [--only 步骤]
maiig steps                 # 列出全部步骤
maiig check                 # 环境检查
maiig metric 输出目录        # 对成品跑独立稳定性指标
maiig mark 视频             # 画面框定位器（用户自己在浏览器里标）
maiig pack 输出目录          # 分析包（含视频画面，打包和发送都要用户同意）
```

- 路线：`--backend cpu`（传统算法，默认能用）/ `gpu`（关键点模型）/ `yolo`（YOLO-pose，可选）/ `auto`（默认：有模型且有 GPU 时用模型）。
- 回正机台版默认带上方的歌曲屏；用户不要时加 `--no-song-screen`。
- 每次跑完日志末尾会打印仓库地址，成品视频的元数据里也写了仓库地址；汇报时可以附上：https://github.com/uesrbai/maimai-ideal-guide`maiig model check` 看用户的 GPU 和模型。
  训练模型（`maiig model data` / `maiig model train`）要装 PyTorch、占用显卡很久，**执行前要征得同意**，并说明大概要多久。
- `-m` 的可选值：`stab`（防抖版）、`cabinet`（回正机台版）、`screen`（纯屏幕版）、`compose`（版式合成版，`-l` 指定版式，自动补出需要的底层成品），默认出前三个。
- 外部素材：`--chart 谱面视频` 放左侧槽位，按音频自动对时；`--right 图片或视频` 放右侧槽位。对时是分段的，会打印每段“主视频几秒～几秒 -> 素材几秒～几秒”、两边的开歌时间和节拍声，以及可信度（high / medium / low）。**把分段结果告诉用户核对（尤其是剪辑过的视频）；可信度低或失败时要说明**，并建议手动填偏移。用户的谱面视频、曲绘只在本机使用，不要上传。
- 版式合成：`maiig layouts` 列出内置版式；`maiig compose 输出目录 -l 版式 --preview` 先出一帧预览给用户确认，用户同意后再去掉 `--preview` 合成整段。自定义版式照 `docs/layout_example/` 改 JSON（改之前把要改的内容告诉用户）。
- 实时模式（测试版）：`maiig live 输入 [--delay 2] [--mode stab|screen|buttons|cabinet] [--out udp://127.0.0.1:23000]`，给 OBS 用。
  会一直占着摄像头 / 采集卡和 CPU，直到 Ctrl+C，**开始前要征得同意**；延迟让用户自己定（推荐 2 秒）；`--out` 推到 rtmp / srt 等外部地址属于对外发布，要用户明确给出地址。
  回正需要 mvnet 模型，目前只有试训版，精度不够，要如实告诉用户；只防抖（`--mode stab`）可以直接用。
- 匿名使用统计：第一次交互启动时 maiig 会问用户要不要分享（默认不分享）。**这个问题只能用户自己回答**，你不要替用户回答、不要替用户运行 `maiig config telemetry on`；
  用户问起收什么时，可以运行 `maiig config telemetry show` 给他看。你用命令行跑 `maiig run` 等不会弹出这个问题。
- 默认输出目录是 `./maiig_out/<视频名>`。
- 中途中断后再跑同一条命令，已完成的步骤会自动跳过（断点续跑）。`--force` 会全部重做，执行前要征得同意（见 0.3）。

## 3. 输出在哪里

```
<输出目录>/
  stab/stabilized.mp4      防抖版         stab/compare.mp4      左原片、右成品
  cabinet/rectified.mp4    回正机台版     cabinet/compare.mp4
  screen/rectified.mp4     纯屏幕版       screen/compare.mp4
  compose/composed.mp4     版式合成版     compose/compare.mp4     compose/preview_*.png（预览）
  work/                    中间结果（可删，删了下次要重跑）
```

## 4. 需要提前告诉用户的事

- **耗时**：默认用全部 CPU 核。实测 4 核上三种成品全出约为视频时长的 11 倍（2.4 分钟的真实视频 26 分钟）；核越多越快，但跟踪等步骤是串行的，提速有上限。只出一种会快一些。`-j N` 可以限制核数（让电脑还能干别的）。处理全在本机 CPU 上，不需要显卡，不联网。
- **iPhone HDR 视频**会自动转成 SDR，颜色会和手机上看到的略有不同。
- **锁不上的段落**（镜头没对着机台、屏幕出画）会显示原画面并淡入淡出，不会黑屏。
- **回正版**斜拍时会对称地裁掉一圈屏幕边缘（被黑边挡住的那部分），这是为了两边对称、不露黑边内壁。
- **防抖版**会略微放大画面，用来盖住晃动的边缘。
- 素材里手臂长时间挡住判定环时，回正版的定位会差一些。
- 运动相机（鱼眼）和 360 全景素材还没有经过验证。

## 5. 常见问题

| 现象 | 怎么办（先告诉用户，再征得同意） |
|---|---|
| `maiig check` 显示没有 ffmpeg | 按第 1 节安装 ffmpeg |
| 缺 zscale | ffmpeg 不带 libzimg，HDR 视频无法转换；换一个完整版 ffmpeg（如 Homebrew 的） |
| `自动找机台并跟踪` 失败 | 视频里可能找不到机台（拍得太偏、太暗、机台不完整）。请用户确认视频内容 |
| 日志出现 `[退路]` | 某个可选步骤没成功，用了较保守的结果，成品照常输出；汇报给用户 |
| 自动找机台失败、或用户说定位不准 | 建议用户运行 `maiig mark 视频`（浏览器里手动标内框 / 外框），标完再跑 `maiig run`。标注要用户自己做，你不要替用户点 |
| 用户想反馈问题 | `maiig pack 输出目录` 生成分析包。**包里有视频画面**：打包前征得同意，打包后请用户自己看一眼再决定发不发；不要替用户上传 |
| 用户想帮着改进模型 | `maiig contribute 输出目录 --submit` 生成训练数据包（含视频画面）并打开预填好的 Issue 页面。生成前征得同意；把 zip 拖进去提交要用户自己做，不要替用户上传 |
| 用户问怎么更新 | `maiig update`（先检查、再问）。`maiig update --auto auto` 会让它以后自动更新：改这个设置前征得同意 |
| 成品看起来歪或抖 | 把对比视频和 `maiig metric` 的结果给用户看，问是否要换成品种类或反馈问题 |
