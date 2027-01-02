# CLAUDE.md：开发规范

[项目首页](README.md) · [模块说明](maimai_rectify/README.md) · [交接文档](docs/HANDOFF.md) · [开发记录](docs/dev_log_README.md) · [Agent 使用说明](AGENTS.md)

舞萌DX（maimai DX）打歌录像的防抖与正视角还原工具。本文写给**修改这个项目代码**的 AI 助手。
替用户使用这个工具（出片）的 Agent 请看 [AGENTS.md](AGENTS.md)。

## 开始前先读

1. [docs/HANDOFF.md](docs/HANDOFF.md)：当前状态、红线、剩余任务、验收标准（**权威**）；§8 是各轮进展和数字
2. [maimai_rectify/README.md](maimai_rectify/README.md)：每个脚本做什么、主流水线顺序、数据文件字段
3. [docs/dev_log_README.md](docs/dev_log_README.md)：逐版的命令和做法
4. [docs/images/](docs/images/)：关键问题的前后对比图

## 约定

- 回复和文档用中文。README 和模块说明另有英文版（`*.en.md`），章节一一对应，改一份要同步另一份。
- 两条路线：**CPU 路线 = 传统算法**（默认，必须始终能用，不依赖 PyTorch / ONNX Runtime / 模型文件）；**GPU 路线 = 关键点模型**（`--backend gpu`）。
  模型只替换前端（找机台、跟踪、校准、找回丢失帧 → `kp_detect.py`），输出同样的 `work/track2.npz`，后面的锁定、联合求解、渲染两条路线共用。
  模型相关代码（`kpnet.py`、`kp_*.py`）只在用到时才导入 torch / onnxruntime。GPU 要同时考虑 NVIDIA（CUDA）、AMD（ROCm / DirectML）、Mac（MPS / CoreML）。
- 每次出片默认带对比视频（左原片、右成品）。
- 不能出现黑屏或“未锁定”占位，不能有屏幕重影，不要加压画面的黑框。
- 长视频流式处理，不要整段读进内存。
- 交付文件名只用字母、数字、空格和 `._-`。
- `data/` 里是三段素材的最终锁定结果（不含视频）。原片由用户另外提供。YOLO 训练集（939 帧，半分辨率）也不在仓库里，要用户给路径。
- 有取舍的地方（裁多少、要不要牺牲画面完整）先出对比给用户看，不要自己定死。
- 汇报只说真的跑过的结果；分清“自证”指标（同一份锁定算的）和“独立”指标（`shake_metric.py`、和标注比）；没在原片上验证过的要明说。
- 命令行入口是 `maimai_rectify/cli.py`（安装后的 `maiig`），流水线在 `pipeline.py`，界面在 `tui.py`。新增或改动步骤时三者要一致，并同步 [AGENTS.md](AGENTS.md) 里给用户看的说明。

## 验证方法（改算法后用哪个）

| 要验证什么 | 命令 | 需要什么 |
|---|---|---|
| 自动初始化 | `tools/test_autoinit.sh <训练集>` | 训练集 |
| 稳定性（独立指标） | `python tools/stability_regress.py <训练集>` | 训练集；有原片成品时自动加测 |
| 指标本身 | `python tools/validate_shake_metric.py <训练集>` | 训练集 |
| 联合锁定 | `python tools/sim_jointlock.py data/IMG_5980/lockS3.npz data/IMG_5980/lockB3r2.npz` | 只要 `data/` |
| 回正渲染 | `python tools/compare_render.py <训练集> IMG_5980 cmp.jpg` | 训练集；**要看图，不要只看数字** |
| 一条命令全流程 | `tools/make_fake_video.py <训练集> IMG_5044 fake.mp4 gt.npy` 后 `maiig run fake.mp4` | 训练集 |
| 交互界面 | Textual 的 `App.run_test()` 无头测试（见开发记录 v15） | — |

没有原片时用伪视频（训练集帧拼成）或合成视频（`tools/make_shaky_video.py`）端到端跑，汇报时说明。

## 已经踩过的坑

- `cv2.getPerspectiveTransform` 用 float32：在 `least_squares` 里数值求导时小步长被精度吃掉，求解器一步不动。用 float64 的 4 点解（`jointlock.persp64`、`dotlock.persp64`）。
- NumPy 2 的 `np.cross` 不再支持 2 维向量，要手写叉积。
- Windows 上 `cv2.imread` / `cv2.imwrite` 遇到中文路径会悄悄失败（读回 None、写返回 False 不报错）：用户的输出目录叫“飞书2026…”，模板图没存成，流程中断。
  每个读写图片的脚本在 `import cv2` 后都要 `import cvio`（换成内存编解码 + numpy 读写文件，写失败直接报错）。新脚本别忘了。
- 多进程一律用 spawn（`parallel.map_ranges`）：fork 之后 OpenCV 的线程池会死锁（实测 worker 全部卡在 0% CPU）。worker 函数要放模块顶层。
- 并行改动要和单核结果逐位比对（锁定 `npz` 全字段、成品逐帧）。跟踪（`track.py`）的结果依赖预测路径，分段并行和串行不一致，默认不并行。
- 斜拍时防抖不能逐帧套整张单应：画面四角投到屏幕平面很远，锁定里一点透视噪声会放大成整帧抖动。现在用相似变换 + 高频取自原片特征点（`stabilize.py --model/--hf`）。
- 模型路线不能把模型位姿直接交给锁定：`dotlock` 用初始位姿建模板，模型的系统偏差会被建进模板，锁定修不回来（4861 伪视频卡在 25 px）。
  要先校准去系统偏差，再以模型位姿为起点逐帧 SIFT 细化，细化后再校准一次（9.9 → 4.2 px）。
- 训练集里的按键标注等于屏幕层投影，不含视差；视差要从 `data/` 的锁定取（`tools/frame_poses.py`，帧号可对上）。
- `data/*/edgefix.npz` 是在两层拼接后的成品上量的；按高度渲染的标定要在单平面中位图上重新量（`relief.measure_lip_curve`）。
- IMG_4861 的按键层锁定没做过视差修正，视差约为 0，用它估的黑边高度没有物理意义。
- 黑边顶面内沿在 r≈1.15，不是屏幕边 1.125，中间是斜内壁。
- `calibrate.py` 的自适应 RANSAC 阈值、点少时只解仿射两个开关实测会让 5980 锁错，默认关闭；纹理下限 `GUARD_STD=2.0` 不能再降。
- 约束很少时联合求解会过拟合：按约束数和观测角度覆盖降自由度（`jointlock.pick_model`）。
- 单帧的音符轨道约束只在中等遮挡时有帮助，极端遮挡时变差，默认不用。
- 界面文字有三种语言：网页新文字加进 `web/i18n.js`；终端界面写中文并包 `tr()`，在 `tui_i18n.py` 补日 / 英；流水线里给用户看的进度文字走 `i18n.t`。
- 版本号只改 `maimai_rectify/__init__.py` 的 `__version__`；发布推同名 `v` 标签（工作流会检查两者一致）。SignPath 要求产品名 = `maimai-ideal-guide`、同一次构建版本号一致。
- 中文 / 日文输入法开着时浏览器的 `e.key` 是 `Process`：网页快捷键一律用 `e.code`（物理键位）。
- 处理画面（`livepreview`）只能在“每秒最多一次”的地方画，多进程只让第一个进程画；关着时不能多做任何事。
- 锁定位姿是逐帧独立的，出片前必须过 `posefilter`（以背景量出的相机运动为参照的稳健平滑），否则机位不动时成品比原片还抖，手挡住时还会整体跳。
  `shake_metric` 和这个滤波都看背景，评估时要再加独立检查：滤波后的判定环和“8 个判定点都看到”的锁定帧比（应 p95 < 1.5 px），并看逐帧截图（ffmpeg 用 select 取准确帧，`-ss` 会偏）。
- 低分辨率（短边 < 700，聊天软件压缩过的副本）时判定点太小，CPU 路线明显变差，640×360 基本锁不上。
- `maiig live` 的 `--max-height` 会先缩小输入，位姿在缩小后的画面坐标里；和锁定比之前要乘回 scale（`--dump` 里有）。
- Textual：F1 被自带命令面板占用（界面已关掉命令面板，说明页用 F2）；无头测试时焦点在输入框上，回车会被输入框收走。

## 交付

- 更新 [交接文档 §8](docs/HANDOFF.md#8-进展记录)：做了什么、数字、限制、下一步；在[开发记录](docs/dev_log_README.md)加一节。
- 提交信息用中文。
