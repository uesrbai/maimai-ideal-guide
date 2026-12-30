# 模块说明（maimai_rectify/）

**中文** | [English](README.en.md)

[项目首页](../README.md) · **模块说明** · [交接文档](../docs/HANDOFF.md) · [开发记录](../docs/dev_log_README.md) · [Agent 使用说明](../AGENTS.md)

这里是全部脚本。每个脚本开头的文档字符串写了完整用法；逐版的做法和命令见[开发记录](../docs/dev_log_README.md)。以下命令都在本目录里运行。

## 规范坐标

屏幕圆心为原点，判定环半径 = 1，y 向下；8 个判定点和 8 个按键在 22.5° + 45°·k（从正上方顺时针，k=0 是右上那个）。屏幕显示区边缘 r≈1.125，按键参考点 r≈1.33。`Hcan` = 源视频像素 → 规范坐标的 3×3 单应。高度为 h 的平面：`G_h = G_s + h·w`（G_s = Hcan⁻¹，w 为视差向量，按键高度 h=1）。

## 命令入口（maiig）

| 脚本 | 作用 |
|---|---|
| `cli.py` | `maiig` 命令：不带参数打开交互界面；`run` / `steps` / `check` / `metric` / `mark` / `pack` 子命令 |
| `pipeline.py` | 一条命令的流水线：按顺序以子进程调用下表的脚本，结果缓存在 `<输出目录>/work/`，断点续跑，可选步骤失败时走退路 |
| `tui.py` | 终端交互界面（Textual）：选视频、勾选成品、步骤进度、实时日志、单步执行、版式与蒙版、指标、环境检查 |
| `marker.py` + `marker.html` | 画面框定位器（`maiig mark`）：本机小网页，按住 I / O / D / R 点鼠标标内框（判定环）、外框（按键中心）、判定点、分区，存 `marks/marks.json`，`track.py auto` 优先用它初始化；`maiig pack` 打分析包（标注帧对照图、标注 vs 算法偏差、日志） |
| `kpnet.py` | GPU 路线：关键点网络（16 张热力图，约 1.9M 参数）、预处理 / 解码、设备选择（CUDA / ROCm / MPS / DirectML / CPU）、ONNX Runtime 推理 |
| `kp_data.py` / `kp_train.py` / `kp_detect.py` | 由锁定结果生成训练数据（不用手标）/ 训练并导出 ONNX / 流水线的 detect 步：逐帧 16 个点 → 联合求解 → `work/track2.npz` |
| `kp_refine.py` | GPU / YOLO 路线：以模型位姿为起点逐帧 SIFT 对准参考模板（多核），之后再校准一次 |
| `kp_yolo.py` | YOLO 路线（可选）：训练数据转 YOLO-pose 格式、训练（Ultralytics）、推理（和 kpnet 同样输出 16 个点）；类别预留音符 |
| `web.py` + `web/` | 网页界面（`maiig web`）：任务队列、进度、停止 / 继续、上传、选文件、成品播放（支持拖动）、画面框定位器、打包 / 贡献、更新、停止服务、访问口令 |
| `cvio.py` | 让 `cv2.imread` / `imwrite` 支持中文路径（Windows 上原版会悄悄失败） |
| `parallel.py` | 多核：按帧切段多进程（spawn）/ 线程池，`MAIIG_JOBS` 或 `maiig run -j` 指定核数 |
| `compose.py` + `layouts/*.json` | 版式合成：成品排进画布，焦点蒙版、区域外模糊 / 压暗 / 着色、自定义蒙版、画中画（可套框图）、贴图、左右外部素材槽位（谱面视频按音频自动对时）；单帧预览、流式整段合成 |

## 主流水线（按调用顺序）

| 步骤 | 脚本 | 作用 | 输入 → 输出 |
|---|---|---|---|
| 1 | `autoinit.py`（由 `track.py … auto` 调用） | 自动找机台、挑参考帧、粗定位 | 视频 → 参考帧号 + 8 个判定点 |
| 2 | `track.py` | 以参考帧为模板做 SIFT 跟踪 | 视频 → `track.npz` |
| 3 | `calibrate.py` | 在规范视图中位图上精确找 8 个判定点，修正整段规范坐标 | `track.npz` → `track_cal.npz` |
| 4 | `rescue.py` | 对丢失帧放宽遮罩再找一遍 | → `track2.npz` |
| 5 | `relocalize.py` | 用机台外圈模板找回选歌、结算等段落 | 锁定文件 → `reloc.npz` |
| 6 | `dotlock.py` | 8 个判定点 + 8 个按键亚像素锁定；`--buttons-only` 锁按键层；`--joint` 内外圈联合锁定 | → `lockS.npz` / `lockB.npz` / `lockJ.npz` + `lockJB.npz` |
| 6b | `ringshift.py auto` | 量出按键层的键环偏心并修正（斜拍视差被烤进按键模板，不修外圈按键会变形） | `lockB` → `lockBr.npz` |
| 7 | `jointlock.py` | 屏幕 + 高度 × 视差模型：`analyze` 检查吻合度，`fuse` 融合两层并估视差 | `lockS` + `lockB` → 带 `parallax` 的两层 |
| 8 | `stabilize.py` | 防抖版：保留原视角，平滑相机路径；报告附独立稳定性指标 | 锁定 → `stabilized.mp4`、`compare.mp4` |
| 9 | `render3.py` + `relief.py` | 回正版：按高度取样（屏幕 / 黑边 / 按键面），黑边自动标定，逐帧对称裁切 | 锁定 → `rectified.mp4`、`compare.mp4` |

## 检查与指标

| 脚本 | 作用 |
|---|---|
| `shake_metric.py` | 独立稳定性指标：只看成品画面（KLT + RANSAC），报告高频抖动、局部抖动、慢漂 |
| `verify_output.py` / `verify_buttons_view.py` | 成品里判定点、按键位置是否钉住 |
| `gap_check.py` / `check_disc.py` / `concentric.py` / `evaluate.py` / `shake_report.py` | 四边间距、圆盘缺口、键环同心、逐帧偏移、帧间抖动 |
| `preview_views.py` | 四档取景预览 |

## 辅助工具

| 脚本 | 作用 |
|---|---|
| `audio_sync.py` | 外部音乐与视频对点（自测误差 ≤2.5 ms） |
| `chart.py` | simai `maidata.txt` 解析，音符时刻；overlay 在纯屏幕版上高亮 |
| `export_editors.py` | 剪辑软件导出：AE、FCPXML、FCP7 xmeml、SRT（剪映） |
| `export_yolo.py` | 用锁定结果自动生成 YOLO-pose 训练集 |
| `equirect.py` | 360 全景素材（只做过合成自测） |
| `camera.py` | 由单应估焦距、分解位姿 |
| `edgecrop.py` | 黑边正弦测量（relief 标定复用它的测量函数）；旧渲染的固定对称裁切 |
| `ringshift.py` | 按键层键环偏心修正：`auto` 模式直接从原视频量（流水线的 ringfix 步）；`measure` / `fix` 是旧的、在成品上量的方式 |

## 已弃用 / 实验（保留作参考）

`render.py`、`render2.py`（被 render3 取代）；`poselock.py`（固定内参的物理位姿，iPhone 电子防抖会改内参，未采用）；`radialfix.py`、`ringedge.py`（键环修正的失败尝试）。

## 数据文件字段

- `track*.npz`：`H` (N,3,3)、`inliers`、`rms`、`ref_idx`、`H0`、`fps`；校准后另有 `calib`
- `lock*.npz`：`Hcan` (N,3,3)、`status`（0 跟踪 / 1 插值 / 2 沿用或未锁定）、`far`、`used`、`off_before/after`、`score_before/after`；联合锁定的输出另有 `parallax` (N,3)
- `edgefix.npz`：`lip` = (a,b,c)，r_lip(θ)=a+b·sinθ−c·cosθ；`r_c` 裁切半径
- `assets/`：`radial_profile.npy`、`cabinet_template.png`（由 `../tools/build_assets.py` 从训练集生成）
