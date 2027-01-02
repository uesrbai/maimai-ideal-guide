# 开发记录（v3～v18）

[项目首页](../README.md) · [模块说明](../maimai_rectify/README.md) · [交接文档](HANDOFF.md) · **开发记录** · [Agent 使用说明](../AGENTS.md)

> 本文只有中文。English: see [README.en.md](../README.en.md) and [module overview](../maimai_rectify/README.en.md).

逐版记录原型的命令和做法：开头是最早的基本流程，之后大致按从新到旧排列。当前状态和验收数字以 [交接文档](HANDOFF.md) 为准。

把手持斜拍的舞萌DX录像还原成正视角。在 IMG_5980（iPhone 17 手持侧拍，147 秒）上验证过。

## 流程

1. 转恒定帧率：`ffmpeg -i in.mov -vf fps=30000/1001 -c:v libx264 -preset ultrafast -crf 14 -c:a copy cfr.mp4`
2. 选一帧清楚的打歌画面，手动标出判定环上的 8 个小圆点（全分辨率像素坐标，从右上那个开始顺时针，看不见的写 `nan,nan`）
3. 跟踪：`python track.py cfr.mp4 <参考帧号> "x1,y1;...;x8,y8" track.npz`
4. 平滑并渲染：`python render.py cfr.mp4 track.npz out 720`，输出 `rectified.mp4`、`compare.mp4`、`quality.csv`
5. 评估：`python evaluate.py out/rectified.mp4 <参考帧号> 5 out/eval.png`

依赖：Python 3.11+、opencv-python（需要 SIFT，4.4 以上自带）、numpy、ffmpeg。

## v21 Issue 贡献 + 每天自动审查合入、客户端自动更新、窄屏界面、YOLO 实测

- 贡献：`kp_data.contribution_pack(max_mb=24)`、`kp_data.open_submit_page`；`.github/ISSUE_TEMPLATE/contribution.yml`。
- 审查：`tools/contrib_review.py 包.zip [--index] [--out] [--report]`；`tools/contrib_bot.py`（`--dry-run --zip` 本地试跑）；`.github/workflows/contrib-review.yml`（每天 UTC 19:17，固定 OpenCV 4.x，YuNet 人脸模型）。
- 数据集：Release `dataset`（`contrib-<Issue号>.zip` + `index.json`）；`maiig model fetch-data 目录`（`kp_fetch.py`）。模型：`tools/publish_model.sh` → Release `models`。
- 更新：`updater.py`（`check` / `update_code` / `update_models` / `startup`），`~/.maiig/installed.json`、`~/.maiig/config.json`；启动脚本 `check_updates()`；界面 `update_check()`、Ctrl+U。
- 界面：所有 `.row` 改 `HorizontalScroll`；成品 / 选项分两行；一键出片页 `VerticalScroll`；“贡献数据”按钮。

## v20 CPU / GPU / YOLO 三条路线；AGPL-3.0；一键启动；歌曲屏；贡献包

- 模型代码：`kpnet.py`（网络、预处理 / 解码、设备选择、ONNX Runtime 推理）、`kp_data.py`（训练数据，`contribution_pack`）、`kp_train.py`（训练、导出 ONNX）、
  `kp_detect.py`（流水线 detect 步，写 `track.npz` + 模板）、`kp_refine.py`（以模型位姿为起点逐帧 SIFT，多核）、`kp_yolo.py`（YOLO-pose 数据 / 训练 / 推理）。
- 流水线：`resolve_backend()`；GPU / YOLO 前端 = detect → calibrate → refine → calibrate2；换路线时除视频转换外全部重做（`state.json` 记路线）；步骤签名 `.sig`（选项变了就重做）。
- 评估：`tools/eval_e2e.py 输出目录 真值.npy`（伪视频各阶段 8 点误差）。
- 渲染：`VIEWS['cabinet_song']`；compose 按画面宽高比认取景（`canon_view`）。
- 成品元数据：`maimai_rectify.META`（ffmpeg `-metadata comment=...`）。
- 启动脚本：`maiig.bat` / `maiig.command` / `maiig.sh` → `launcher/maiig_setup.py`；`.gitattributes` 固定 `.bat` 为 CRLF。

## v19 真机斜拍、防抖（相似变换 + 原片高频）、画面框定位器 / 分析包、多核

- 校准：`wide_ring_prefix` + `scale_prefix` 预校正；`ring_peaks_ordered` 沿环取 16 个候选峰，枚举 8 个的组合，按强度 − 1.5 × 间隔变化挑，编号起点取滚转最小；`calibrate_views` 带 / 不带预校正都试。
- 防抖：`stabilize.py --model similarity`（默认）在规范半径 0.5 / 1.0 / 1.6 的点上用相似变换近似修正；`--hf klt`（默认）锁定先 0.1 s 平滑，高频用 `shake_metric.measure` 在原片上的共同位移（大于 6 px@1080 不信）。
  注意：独立指标也是 KLT 共同位移，高频这部分和修正同源，**不再完全独立**；看对比视频确认。
- 渲染：`render3` 所有取样改 `BORDER_REPLICATE`。
- 定位器：`maiig mark 视频`；页面 `marker.html`，服务 `marker.py`（127.0.0.1，Range 请求播放；非 H.264 时转代理）。`autoinit.from_marks` 用判定点（按角度 + 整体滚转编号）或内框椭圆。`maiig pack 输出目录` → `maiig_pack_*.zip`。
- 多核：`parallel.map_ranges(fn, n, args)`（spawn，fork 会死锁）、`dotlock._measure_range` / `_eval_range`、`render3` / `stabilize` 线程池按序写出、`pipeline` 的 `group='render'` 同时跑并平分 `MAIIG_JOBS`。
- 实测（4 核，IMG_5142）：sdr 15 s、track 325 s、calibrate 41 s、rescue 27 s、lock1 81 s、reloc 247 s、lockS 86 s、lockB 80 s、ringfix 13 s、fuse 12 s、joint 88 s、三种成品同时 560 s；合计 1575 s。

## v18 分段音乐对齐（剪辑过的视频）、开歌时间与开歌前节拍声

用户提供两段真实素材（IMG_5575、IMG_5142：iPhone 竖持斜拍，720×1280，带音轨），并说明：开歌前有节拍声可辅助识别，画面也能直接看出开始；
有时视频会先截出高光片段、再放完整一遍。
- `audio_sync.align_segments(video, ref)`：视频音频切成 8 s 小窗（步长 2 s），每窗在参照音频里做归一化互相关，偏移相同的相邻窗合成一段；
  每段用 3 ms 步长整体精修偏移，再用 1 s 小窗固定偏移从边缘往里扫，找剪辑点。没音乐的部分（选歌、结算）不对。
- `audio_sync.music_start(x)`：开歌时间 = 第一个前面相对安静、之后持续密集的强起拍；开歌前 3 s 内找等间隔的一串弱节拍（count-in）。
  IMG_5575：开歌 7.883 s，前面 6 下节拍间隔 0.346 s（≈173 BPM）；IMG_5142：开歌 10.977 s，节拍声被环境声盖住，没找到。
- 检验（用 IMG_5142 真实录音构造，参照 = 同曲从第 9 s 起）：“高光 15 s + 完整”“完整中间剪掉 10 s”“两段高光 + 完整”三种，
  每段偏移误差 ≤1 ms，剪辑点误差 0.1～0.7 s。`python audio_sync.py segments 视频 参照` 可直接看结果。
- compose 的 `media` 视频改用分段对应（`MediaVideo.segments`），段首段尾淡入淡出；分段没找到时退回整体互相关。
- 画面开始（判定环出现）还没接进对时，目前只用音频。

## v17 外圈按键不变形、没拍到的区域自动延伸、谱面视频槽位（自动对时）、竖屏

用户补充：左侧谱面示意视频要接外部视频并自动对齐时间线；右侧有素材就导入、没有就保持默认；横竖屏都要；拉伸出来的黑边要模糊或自动延伸，不要蒙一层；外圈按键仍有变形。
- **外圈按键变形**：原因是自动流水线缺了 ringshift。按键模板取自屏幕层视图，斜拍视差被“烤”进按键层锁定（伪视频上键环偏心 0.13 环半径），
  估出的视差≈0，黑边标定也退化。`ringshift.py auto`：直接从原视频按按键层取 cabinet 正视中位图，用原有的径向剖面配准量偏心、修正、迭代（3 轮，0.006），
  作为流水线 `ringfix` 步（lockB → lockBr，失败时退路）。修正后黑边标定 h 0.46、平移≈0，与 5044 实测一致。见 `docs/images/12`。
- **没拍到的区域**：render3 原来对从没拍到的区域 inpaint 后乘 0.7（一块暗色），且缩小时混进黑色。改为多尺度归一化卷积延伸（只用有效像素，近细远糊）再轻微模糊，不压暗。见 `docs/images/13`。
  版式合成的背景、焦点外默认 dim=1（只模糊不压暗）。
- **外部素材槽位**：版式新叠加层 `media`（slot left/right，或 x/y/size），视频用 `audio_sync.find_offset` 与原片音频互相关自动对时（缓存在 `compose/sync_cache.json`），
  时间线外淡出；图片直接放；没给素材时左侧默认纯屏幕画中画、右侧不放。`--chart` / `--right`（`maiig run` 和 `maiig compose`，界面“版式与蒙版”页也有）。
  合成测试：谱面视频 1.0 s 起歌、主视频 0.5 s 起歌加噪声，自动对时 −0.491 s（真值 −0.5），可信度 high；画面时间码核对一致。见 `docs/images/14`。
- **竖屏**：新预设 `chart_portrait`（1080×1920，机台占宽、下移，顶部两个槽位），横屏 `chart_landscape`。

## v16 版式合成 compose.py（画布、焦点蒙版、区域外处理、画中画、贴图）

用户参考：第一人称回正机台居中、两侧模糊、角落有画中画和贴图的横屏视频。要求保证画面完整的同时加区域外蒙版、自定义蒙版。
```
maiig layouts
maiig compose 输出目录 -l screen_pip --preview      # 单帧预览（<1 s）
maiig compose 输出目录 -l 我的版式.json             # 整段（流式，附 compare.mp4）
maiig run 视频 -m stab,compose -l landscape_blur    # 一条命令里一起出（自动补出版式需要的成品）
```
- 在已出好的成品上做，不重跑锁定。焦点区域内清晰；焦点外仍是同一画面，只模糊 / 压暗 / 去色 / 着色（或换纯色、图片）；画布多出的部分用放大模糊的主画面（或纯色、图片）。
- 回正版、纯屏幕版的焦点以屏幕圆心为中心、半径用判定环半径的倍数；防抖版用主画面比例。自定义蒙版 PNG 拉伸到画布（白=焦点）。
- 叠加层：画中画（任一成品，圆形 / 圆角矩形，白边、投影，或套带透明洞的框图 PNG）、PNG 贴图。
- 版式 JSON 的长度都用画布高度的比例，换分辨率不用改；相对路径按版式文件目录解析。
- 内置预设 4 个（`layouts/`），示例 `docs/layout_example/`；界面“版式与蒙版”页可调参数、预览、合成、另存。
- 速度：背景在缩小图上模糊、投影预先算好后每帧约 74 ms，整段 1080p（含对比视频）约 10 帧/秒。

## v15 maiig 命令：安装、一条命令流水线、终端交互界面

```
pipx install git+https://github.com/uesrbai/maimai-ideal-guide   # 或 pip install -e .（开发）
maiig                        # 打开交互界面
maiig run 视频.mov [-o 目录] [-m stab,cabinet,screen] [--force] [--only 步骤]
maiig steps / check / metric 输出目录
```
- `pipeline.py`：13 步（sdr → track auto → calibrate → rescue → lock1 → reloc → lockS → lockB → fuse → joint → stab / cabinet / screen），
  每步以子进程运行、输出逐行回传；中间结果在 `<输出目录>/work/`，输出比输入新就跳过；`calibrate`、`reloc` 失败时沿用上一步结果（日志里是 `[退路]`）。
  HDR（HLG/PQ）由 ffprobe 判断，自动色调映射。
- `tui.py`（Textual）：左侧菜单（一键出片 / 单步执行 / 检查与指标 / 环境检查 / 使用说明），选视频弹窗只列文件夹和视频，
  步骤表格 + 实时日志，可停止，完成后打开输出目录。关掉了 Textual 自带的命令面板（它占用 F1），说明页用 F2。
- 验证：5044 伪视频 `maiig run` 跑通 13 步、三种成品（4 核 4 分 10 秒，11 秒视频）；再跑一次全部跳过；
  界面用 `App.run_test()` 无头测试（菜单切换、单步执行、浏览弹窗、环境检查表）；干净 venv 里 `pip install` 后任意目录可用，资产文件已打包。

## v14 按高度取样的回正渲染 relief.py

屏幕 / 黑边 / 按键面按各自高度一次 remap（`G_s·p + h(r)·w`），取代两层拼接 + 径向重排 + EDGE_FIX：
无拼缝无重影，远侧内壁自然消失，近侧遮挡按几何逐帧对称裁切。黑边在单平面中位图上自动标定。
```
python render3.py sdr.mp4 track2.npz out cabinet 720 lockJ.npz lockJB.npz      # lockJB 带 parallax 字段时自动启用
RELIEF=0 python render3.py ...                                                 # 回到旧两层
python ../tools/compare_render.py <YOLO训练集目录> IMG_5980 cmp.jpg             # 同帧对比：单平面 / 旧两层 / 新
```

## v13 内外圈联合锁定 jointlock.py

按键（凸出）和黑色边沿（也凸出）都是“屏幕单应 + 高度 × 视差”：`G_h = G_s + h·v·e3ᵀ`，视差只随相机姿态慢变。
所以每帧屏幕位姿由 8 个判定点 + 8 个按键共同决定，按键层严格等于屏幕层 + 平滑视差（不需要相机内参）。
```
python jointlock.py analyze lockS.npz lockB.npz
python jointlock.py fuse lockS.npz lockB.npz lockSf.npz lockBf.npz
python dotlock.py sdr.mp4 track2.npz lockJ.npz --eval --init lockSf.npz --joint lockBf.npz --joint-buttons lockJB.npz
```
仿真（判定点被手挡时）屏幕误差 p95 10.1 → 2.9 px；两层相对抖动消失。详见 docs/HANDOFF.md §8。

## v12 独立稳定性指标 shake_metric.py

```
python shake_metric.py out_stab/compare.mp4 --half left       # 原片
python shake_metric.py out_stab/compare.mp4 --half right      # 成品
python shake_metric.py out_cab/rectified.mp4 --stationary --exclude 0.5,0.5,0.25   # 回正版：另报慢漂，排除屏幕
python ../tools/stability_regress.py <YOLO训练集目录>          # 回归（合成用例 + 已有的原片成品）
```
只看画面、不用锁定：KLT 跟踪 + RANSAC 主运动剔除音符/手，长轨迹减自身平滑取共模 = 高频抖动（px，1080 宽）。
stabilize.py 出片后自动跑一遍写进 stab_report.txt。合成数据上与真值误差 ≤6%，噪声底 0.09 px（见 docs/HANDOFF.md §8）。

## v11 自动初始化（不再手动标点）autoinit.py + calibrate.py

```
python track.py sdr.mp4 auto track.npz                                  # 自动挑参考帧、粗定位，然后照常跟踪
python calibrate.py sdr.mp4 track.npz track_cal.npz --debug cal.jpg     # 中位图上精确找 8 个判定点，修正整段规范坐标
python rescue.py sdr.mp4 track_cal.npz track_cal_template.png track2.npz
```
- 粗定位（autoinit.py）：霍夫投票找屏幕椭圆 → 径向亮度剖面验证并定尺度 → 整段抽帧取共识挑参考帧。只需大致正对。
- 精校准（calibrate.py）：跟踪后取 80 帧规范视图的 50/75 分位图，45° 折叠 / 沿环找峰 / 亮斑 RANSAC 三路生成假设，
  逐点点对称中心 + RANSAC 单应迭代，8 点一致性防误锁。手动标点的结果也可以跑一遍（`--lock` 模式只量不改跟踪）。
- 离线验收和限制见 docs/HANDOFF.md §8；回归测试：`tools/test_autoinit.sh <YOLO训练集目录>`。

## v8 新增

- **找回更多丢失段**（relocalize.py）：机台外圈模板对不上时（选歌页灯光、屏幕内容和打歌时不同），依次尝试
  “和刚接上的相邻帧直接比对”（同样的灯光和画面，最可靠）和“屏幕圆边校正”；实在接不上的帧显示完整原画面并淡入淡出，
  纯屏幕版也一样，不再出现黑屏或“未锁定”。
- **音乐对点**（audio_sync.py）：`python audio_sync.py align 视频 音乐文件 输出文件夹`
  两边都算“鼓点强度曲线”做互相关，粗对齐后再精细到约 1 毫秒；输出 sync.json（偏移、可信度）、
  对齐好的音乐 music_aligned.wav、以及换上干净音乐的视频（原声按 --mix 比例混入）。
  自测：截取视频自身声音并加噪、改 EQ，三种情况误差都在 2.5 毫秒以内。
- **谱面解析**（chart.py）：读 simai 格式 maidata.txt（BPM 变化、拍子细分、双押、hold、slide、break、EX、touch），
  `python chart.py events maidata.txt 5 sync.json` 输出每个音符在视频里的时刻和轨道；
  `python chart.py overlay 纯屏幕版.mp4 maidata.txt sync.json 输出.mp4` 在每个音符到达判定点的时刻高亮对应的点，肉眼检查对点。

## v7 新增

- **剪辑软件导出**：`python export_editors.py <clip_dir> <原片文件名> <输出文件夹> <view> lockS.npz [lockB.npz]`
  生成 AE 脚本（逐帧边角定位，屏幕层+按键层+羽化圆形遮罩，在 AE 里用原片重建渲染）、
  FCPXML（Final Cut / 达芬奇）、FCP7 XML（Premiere / 达芬奇）、markers.srt（剪映等）、segments.json（选歌/打歌/结算段落）。
- **四边间距检查**（参考方案的判据）：`python gap_check.py <成品.mp4> cabinet [debug.jpg]`
  在整段的中位图上拟合判定环和外圈（外框→按键底座）两个圆，报告左右、上下间距差。
  注意：斜拍时屏幕凹在外框里，近侧能看到外框内壁，会天然造成左右不等，这是拍摄位置决定的，平面矫正改不了。
- **YOLO 训练集导出**：`python export_yolo.py <输出> <步长> dir:lockS.npz:lockB.npz ...`
  两类（内屏、外键）各 8 个关键点，YOLO pose 格式，自动标注、无需人工。
- **全景相机支持**：`equirect.py prep / render / selftest`
  prep：从 360 视频取固定朝向的虚拟镜头画面，现有流程跑在它上面；
  render：每个输出像素回到球面取样，不再有“没拍到的区域”。selftest 用合成球面验证几何（PSNR 38～41 dB）。

## v6 一键流程（推荐）

前提：`sdr.mp4`（HDR 转 SDR、恒定帧率）和 `track2.npz`（track.py + rescue.py 的结果）已经有了，并且做过一轮 8 点锁定（lockC.npz）。

```
python relocalize.py sdr.mp4 lockC.npz reloc.npz                          # 用机台外圈找回准备页/结算页等丢失段
python dotlock.py sdr.mp4 track2.npz lockS.npz --eval --init reloc.npz    # 屏幕层：8 点 + 8 键锁定
python dotlock.py sdr.mp4 track2.npz lockB.npz --eval --init reloc.npz --buttons-only   # 按键层：只用 8 键
python render3.py sdr.mp4 track2.npz out cabinet 720 lockS.npz lockB.npz  # 整机台取景，两层拼接
```

输出：`out/rectified.mp4`（成品）和 `out/compare.mp4`（左原画面、右成品，默认一起交付）。
- relocalize：模板是整段视频合成的机台正面，只用屏幕外圈（半径 1.18～2.25：外框、按键、螺丝、外壳），屏幕内容不参与匹配；从相邻好帧往外逐帧接，起点先验证，锁错的边界帧会被找出来重做。
- 实在锁不上的帧（镜头没对准机台）显示完整原画面，前后 8 帧淡入淡出，不再出现暗屏占位。
- 取景档位：screen / buttons / cabinet / portrait，默认 cabinet（完整画面，聚焦机台）。

## v3 用法

1. HDR 转 SDR，同时转恒定帧率：
   `ffmpeg -i in.mov -vf "fps=30000/1001,zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p" -c:v libx264 -preset ultrafast -crf 14 -c:a copy sdr.mp4`
2. 标一帧参考点 → `python track.py sdr.mp4 <帧号> "<8个点>" track.npz`
3. 找回丢帧：`python rescue.py sdr.mp4 track.npz track_template.png track2.npz`
4. 8 点锁定（主屏稳定性关键步骤，建议迭代 2～3 轮）：
   `python dotlock.py sdr.mp4 track2.npz lockA.npz --eval`
   `python dotlock.py sdr.mp4 track2.npz lockB.npz --eval --init lockA.npz`
   `python dotlock.py sdr.mp4 track2.npz lockC.npz --eval --init lockB.npz`
   渲染：`python render3.py sdr.mp4 track2.npz out <view> 720 lockC.npz`，view 可选 screen / buttons / cabinet / portrait
   成品检查：`python verify_output.py out/rectified.mp4`（screen 档）
5. 按键版两层锁定（推荐给观看用）：
   按键层：`python dotlock.py sdr.mp4 track2.npz lockBtn.npz --eval --init lockC.npz --buttons-only`
   渲染：`python render3.py sdr.mp4 track2.npz out buttons 720 lockC.npz lockBtn.npz`
   屏幕层用 8 点锁定（lockC），按键层用 8 个按键锁定（lockBtn），两层在外框处（半径 1.10～1.20）平滑拼接。
   成品检查：`python verify_buttons_view.py out/rectified.mp4`（同时测按键和点）
   相机/视差工具：camera.py（焦距估计、位姿分解），poselock.py（物理位姿实验，未采用）
5. 预览四档取景：`python preview_views.py sdr.mp4 track2.npz <帧号> views.jpg`

render3 包含：不再出黑屏（插值、短时沿用、长时显示 NOT LOCKED 背景）、按皮肤自动选参考带做左右亮度和偏色校正（弱通道保护）、远侧锐化、未拍到区域用背景补全或渐隐。

## 原理

- 规范坐标：屏幕圆心为原点，判定环半径为 1，8 个圆点在 22.5° + 45°·k（从正上方顺时针）。
- 参考帧按手动标点还原成正视角，取判定环到外圈边框的环形区域作为模板。
- 每帧先用上一帧的单应把画面拉成正视角，再在环形区域里用 SIFT 和模板匹配，RANSAC 求修正量。每帧都对齐同一个模板，所以误差不会累积。
- 每帧走两轮迭代；匹配内点少于 12 个或残差大于 2.5 px 时判为丢失，下一帧继续从最近的好位姿预测。
- 渲染：匹配点少（少于 25 个）且和前后帧差距超过 8 个输出像素的帧当作锁错剔除；20 帧以内的空缺做线性插值；再按匹配点数量加权做高斯平滑；最后一次性重映射到 720×720（Lanczos）。

## IMG_5980 结果

- 4396 帧：跟踪成功 3878 帧，插值 209 帧，未锁定 309 帧（主要是开头约 5 秒镜头移动，以及结尾转去拍上方屏幕）
- 还原后判定环相对参考帧的偏移（输出 720）：中位数 0.58 px，90% 的帧不超过 1.1 px，99% 的帧不超过 3.9 px，最大 11.4 px
- 速度：2 核 CPU，跟踪约 9 分钟，渲染约 5 分钟

## 已知限制 / 下一步

- 起始仍要手动标一帧 8 个点 → M2 用判定环检测（圆环 + 小圆点）自动初始化
- 只在打歌界面有判定环；菜单和结算界面要靠按键和外框
- 手臂挡住大半个环时匹配点少，偶尔锁错；可以加 KLT 帧间跟踪作为第二信号
- 素材是 HDR（HLG），没做色调映射，所以画面偏灰
- 还没做镜头畸变校正（iPhone 主摄畸变小，影响不大；运动相机必须做）

## v9 键环同心校正（斜拍"左大右小"）

斜拍时按键层锁定会带着模板建立时的视差偏移：键环整体相对屏幕偏一截，一侧按键离屏幕远、显得大，另一侧贴着屏幕、显得小。

```
python ringshift.py measure out_cab/rectified.mp4 [polar.jpg]   # 量：键环中心相对屏幕中心偏多少（环半径单位）
python ringshift.py fix out_cab/rectified.mp4 lockB.npz lockBr.npz  # 改按键层锁定（平移，平面一致）
python render3.py sdr.mp4 track2.npz out_cab2 cabinet 720 lockS.npz lockBr.npz
```

做法：中位图上每个键 ±12° 的径向亮度剖面（墙、键面、灯头、外圈光）与 8 键中位剖面做径向平移配准，得每键偏移 δk；
圆心偏 d 的环满足 δ(u)=d·u+常数，加权最小二乘（剔除相关 <0.4 的被遮挡键）求 d。比亮斑质心稳（亮斑会被点亮的键和反光带偏）。
radialfix.py 是不平移、只在键环内做径向挤压的化妆式修正，仅作备选。
限制：真正的 3D 侧壁（斜拍时一侧能看到碗形内壁和按键侧面）不是平面变换能去掉的。

### v9.1 屏幕边缘不再重影（按键层内缘钉到屏幕边）
两层渲染时按键层和屏幕层的平面不同，屏幕边缘（顶部信息条、花边）会在按键层里再出现一次，出现双层。
现在默认（LAYER_ANCHOR=1）每帧算出"屏幕边缘在按键层里的位置"曲线 ρ(θ)，把按键层沿径向重新排布：
屏幕边 → 正好接在 r=1.125，r≥2.0 的外圈机台不动，中间线性拉伸/压缩。拼缝改为 1.125–1.17，从屏幕边开始。
因此屏幕内容只出现一次，也不会留缝。LAYER_ANCHOR=0 可回到旧行为。

### v9.2 屏幕边沿对称裁切（斜拍"一边缺一边多"）
斜拍时屏幕外的黑色边沿：近侧挡住一条屏幕，远侧露出黑色内壁。在矫正后的极坐标里，这道边沿是一条正弦曲线 r_lip(θ)=a+b·sinθ−c·cosθ。
```
python edgecrop.py measure out_cab/rectified.mp4 edgefix.npz [polar.jpg]   # 量边沿曲线和裁切半径
EDGE_FIX=edgefix.npz python render3.py ... cabinet ...      # 机台版
EDGE_FIX=edgefix.npz python render3.py ... screen_only ...  # 纯屏幕版
```
- 测量：优先找远侧"从屏幕边开始的暗带"（内壁）外缘；暗带不够暗时，改用屏幕边外 1.135–1.24 的暗→亮台阶。
- 拟合：RANSAC 正弦，要求偏心 ≥0.03，且远侧要越过屏幕边。达不到就视为正面拍，不裁。
- 合成（每段固定）：r<r_c 用屏幕（r_c = 边沿最小半径 − 0.012）；外面的按键层沿径向重排，让边沿（或屏幕边）直接从 r_c 开始，远侧内壁消失；r≥1.75 不动。默认不画黑框，因为用户反馈黑框会压住画面和手臂；需要时用 EDGE_RING_W=0.035 打开。
- 纯屏幕版：圆盘半径改为 r_c。
- 手臂跨过屏幕边时，两层之间仍可能有几像素的错位（两层平面不同）。

## v10 防抖模式（保留原视角，只去抖）stabilize.py
不做正面回正：用屏幕锁定（8 个判定点 + 屏幕边，每帧 Hcan）得到相机相对屏幕的运动，
画面四角在屏幕平面上的轨迹做高斯平滑（默认 0.6s，保留慢的移动和转向），再把每帧映射到平滑轨迹上，最后自动放大一点（97 分位，上限 1.25）盖住移动的边。
校正量只有几个百分点，所以回正视角时那些 3D 问题（侧壁、按键层错位、边沿遮挡）基本看不出来。
没锁定的段落用原画，进出各 12 帧渐变。--mode tripod 是三脚架模式，屏幕钉死不动，需要的放大更多。
纯 OpenCV/numpy，CPU 实时级，不需要模型。YOLO 检测模型可以替代锁定作为 Hcan 的来源，GPU 只用来加速。
```
python stabilize.py sdr.mp4 lockS.npz out_stab [--mode smooth|tripod] [--sigma 0.6] [--zoom auto]
```

## v22：三种语言

- `maiig lang zh|ja|en`；网页右上角下拉框；终端界面 Ctrl+L。默认跟系统语言。
- 新增 `maimai_rectify/i18n.py`、`maimai_rectify/tui_i18n.py`、`maimai_rectify/web/i18n.js`；安装脚本和三个启动脚本都按语言显示。
- 加新界面文字时：网页加到 `web/i18n.js` 三种语言；终端界面写中文、外面包 `tr()`，在 `tui_i18n.py` 补日 / 英。

## v23：版式与蒙版（网页版）、不压暗

- 网页“版式与蒙版”页：预设（中文名 + 示意图）、画布、画面中心（拖动）、蒙版、套图、组件（画中画 / 谱面视频 / 图片 / 文字）、预览一帧、合成整段。
- 接口：`GET /api/layouts`；`POST /api/jobs/<id>/layout/preview`、`/layout/compose`（版式 = 预设 + 页面改动，见 `web.layout_from`）。
- `compose.py` 新组件 `text`、`template`；`render3.py` 不压暗、纯屏幕版缺口模糊延伸。

## v24：签名准备、版本号、选视频、实时处理画面

- 发布：改 `maimai_rectify/__init__.py` 的 `__version__` → 提交 → 推同名标签 `v版本号` → GitHub Actions 构建 `maiig-setup.exe`（配了 SignPath 就签名）并发布到 Releases。
- 新模块：`uninstall.py`、`pickers.py`、`fetch.py`、`browsers.py`、`livepreview.py`；工具：`tools/make_version_file.py`。
- 新命令：`maiig uninstall`；`maiig run` 接受网络链接。

## v25：出片前的位姿时间滤波、低分辨率提示

- `posefilter.py`：render3 读锁定位姿后自动滤波（`POSE_FILTER=0` 关）。日志里 `pose filter: … outliers replaced … change p95 …`。
- 短边 < 700 的视频：预估和运行日志提示“多半是压缩过的副本，用原片”。

## v26：以相机运动为参照的位姿滤波；数据包直传

- 出片前：量原片背景的相机运动 → 位姿换到“扣掉相机运动”的坐标里稳健平滑 → 放回。`POSE_FILTER_CAM=0` / `POSE_FILTER=0` 关闭。
- `maiig contrib-server`、`--upload`、`maiig config contrib-url`（见 docs/contrib_server.md）。

## v27：新视觉模型 mvnet、实时模式（测试版）

- `maimai_rectify/mvnet/`：多帧输入（当前 + 前 2 帧），出 16 点、可见度、画面类型、按键在画面比例、整帧可靠度；由完整流程的输出自动生成训练片段；CUDA / ROCm / MPS / CPU 训练；ONNX 推理。
- `maiig live 输入 [--delay 2] [--mode stab|screen|buttons|cabinet] [--out udp://127.0.0.1:23000]`：声画同一缓冲一起延迟；识别和渲染两线程；以相机运动为参照的平滑；补过的地方记录到 `*_events.jsonl`。
- 声画同步测试：`ffmpeg lavfi` 生成每 2 秒闪白 + 哔声的视频，`maiig live ... --fast --out x.mp4` 后比较闪白帧和哔声起点。

## v28：mvnet 正式训练并随代码发布、匿名使用统计

- mvnet 用 6 段视频训练 88 分钟（CPU），IMG_5142 留作验证：判定点 p50 1.6 / p90 4.9 px；实时回正和离线锁定差 p50 3.6 / p95 6.2 px。模型放在 `maimai_rectify/assets/mvnet.onnx`。
- `maiig model mv-data / mv-train / mv-install`；在自己电脑训练见 docs/mvnet_train.md。
- 匿名使用统计：`telemetry.py` + 服务端 `/api/t`、`/admin/stats`；`maiig config telemetry on|off|show`。
- 有退路的步骤退出码 2 时不再重试。
