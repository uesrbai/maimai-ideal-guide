# maimai-ideal-guide

[中文](README.md) | **English**

**Home** · [Modules](maimai_rectify/README.en.md) · [Handoff notes (Chinese)](docs/HANDOFF.md) · [Dev log (Chinese)](docs/dev_log_README.md) · [Agent usage guide (Chinese)](AGENTS.md)

A **stabilization** and **front-view rectification** tool for maimai DX gameplay videos. Phone footage shot at an angle, with shaky hands and varying distance, becomes either a stabilized version that keeps the original viewpoint, or a front-on view of the cabinet with the 8 judgement dots and 8 buttons pinned in fixed positions.

- **Classical CV, runs on CPU**: OpenCV + NumPy + SciPy, no learned model required. Detectors such as YOLO are optional plug-ins that only speed things up when a GPU is available.
- **No manual point picking**: finds the cabinet, picks a reference frame and calibrates the 8 judgement dots automatically.
- **Inner and outer rings tracked together**: the screen (judgement dots) and the buttons are two layers at different heights seen by the same camera; they are solved together, so they never slide against each other.
- **Every render comes with a comparison video** (original on the left, result on the right). Segments that cannot be locked show the original picture with a cross-fade: no black frames and no "not locked" placeholders.

> This is a fan-made video processing tool, not affiliated with SEGA or the official maimai DX.

## Outputs

| Output | Description | Script |
|---|---|---|
| Stabilized (recommended default) | Keeps the camera's viewpoint, removes hand shake only | `stabilize.py` |
| Front-view cabinet | Facing the cabinet: screen + 8 buttons + cabinet body | `render3.py … cabinet` |
| Screen only | Just the round screen, front-on, aligned to the 8 judgement dots (for chart/judgement recognition) | `render3.py … screen_only` |
| Composed layout | Places the outputs above on a landscape / portrait canvas: sharp inside the focus area, blurred / dimmed / tinted outside it (nothing is cropped), with custom masks, picture-in-picture and stickers | `compose.py` |

Helper tools: automatic sync of external music (`audio_sync.py`), simai chart parsing and overlay (`chart.py`), editor project export (AE / Premiere / DaVinci Resolve / Final Cut / CapCut, `export_editors.py`), automatic YOLO training-set export (`export_yolo.py`).

## The idea in one line

All modules share one **canonical frame**: screen centre at the origin, judgement-ring radius 1, the 8 judgement dots and buttons at 22.5° + 45°·k. Each frame gets one "picture → canonical" homography. A point at height h on the cabinet (buttons stand out, and so does the black bezel lip) satisfies

```
picture position = G_s·(x, y, 1) + h · w
```

where G_s is the screen homography and w is a parallax vector that changes only slowly with the camera pose. This single model explains the offset of the button layer, the "more on one side, less on the other" bezel in oblique shots, and the ghosting of two-layer stitching, and it needs no camera intrinsics (iPhone electronic stabilization changes them every frame).

## Installation

**Easiest on Windows:** download `maiig-setup.exe` from [Releases](https://github.com/uesrbai/maimai-ideal-guide/releases) and double-click it.
The installer is **not digitally signed**, so Windows says the publisher cannot be verified or "Windows protected your PC": click Run, or More info → Run anyway.
To stop the prompts for unzipped scripts, run `Get-ChildItem -Recurse <folder> | Unblock-File` in PowerShell.

**Or use the one-click launcher scripts.** On the GitHub page click Code → Download ZIP, unzip, then:

| System | Double-click / run |
|---|---|
| Windows | double-click `maiig.bat` |
| Mac | double-click `maiig.command` (if macOS says the developer cannot be verified the first time: right-click → Open) |
| Linux | `bash maiig.sh` in a terminal |

The script first checks Python 3.10+, ffmpeg, maiig itself and the optional GPU component, then **lists everything missing and asks once** (install all / required only / none) before installing (winget on Windows, Homebrew on Mac, the system package manager on Linux).
maiig goes into its own environment `~/.maiig/venv` and does not touch your system Python. If it finds an NVIDIA / AMD / Intel graphics card or an Apple M-series chip, it also offers the optional GPU-route inference component.
When everything is in place it asks whether to open the **terminal interface** or the **web interface** (add `!`, e.g. `2!`, to remember the choice; `maiig ui --default ask` asks again every time); double-click it again any time. To check without installing, add `--check`.

**Interface language**: Chinese / Japanese / English, following the system language by default. Change it with `maiig lang en` (`zh` / `ja`), the drop-down at the top right of the web interface, or Ctrl+L in the terminal interface; the installer and the .bat use it too.

**Version**: the terminal interface title bar, the top left of the web interface and `maiig --version` show the current version (e.g. `v0.1.0 (296ba8c)`, the commit in brackets); when an update exists they say which version you can move to.

**Choosing a video**: "Browse / Pick on this computer" opens your system's own file dialog; common formats work (.mov .mp4 .mkv .avi .webm .flv .ts .m2ts .wmv and more);
you can also paste a web video link and it is downloaded first (direct file links download as is; YouTube / bilibili page links need the optional yt-dlp component, which the launcher offers; only process videos you may use).

**Uninstall**: `maiig uninstall` (on Windows also `maiig-setup.exe --uninstall`). Removes `~/.maiig` (its own environment, models, settings) and the maiig entry in PATH; your outputs, ffmpeg and Python are **kept**.

**Updates**: at start (at most every 12 hours) it checks GitHub for a new version and new models and asks before installing; `maiig update --auto auto` makes it automatic, `--auto off` disables the check.
Update by hand any time with `maiig update`, or Ctrl+U in the interface. The program updates from GitHub's source archive (no git needed); models go to `~/.maiig/models/`.

**If you are comfortable with the command line:**

```bash
pipx install git+https://github.com/uesrbai/maimai-ideal-guide
```

After that the `maiig` command works in any terminal. Without pipx you can use `pip install git+https://github.com/uesrbai/maimai-ideal-guide`.

- Requires Python 3.10+ and ffmpeg: macOS `brew install ffmpeg`; Windows `winget install Gyan.FFmpeg`; Linux `sudo apt install ffmpeg`.
- Run `maiig check` to check the environment.
- No GPU needed; all CPU cores are used by default. Measured on 4 cores, all three outputs take about 11× the video length (26 minutes for a 2.4-minute real clip); more cores are faster (tracking and a few other steps are serial, so the gain levels off).

## Quick start

In a terminal, type:

```bash
maiig
```

This opens the interactive interface: pick a video → tick the outputs you want → Start. Each step's progress and log show in the interface; when it finishes, click "打开输出目录" (open output folder). If you stop and start again, finished steps are skipped automatically.

Or run everything with one command (for scripts and agents):

```bash
maiig run IMG_5980.mov                       # all three outputs by default, into ./maiig_out/IMG_5980
maiig run IMG_5980.mov -m stab -o out        # stabilized version only
maiig metric ./maiig_out/IMG_5980            # independent stability metric on the outputs
maiig run IMG_5980.mov -j 8                  # number of CPU cores to use (default: all)
maiig run IMG_5980.mov --no-song-screen      # cabinet version without the song screen above (included by default)
maiig --help
```

### Web interface

```bash
maiig web                                    # local only (address and port printed in the terminal; runs until Ctrl+C or "Stop service" in the page)
maiig web --host 0.0.0.0                     # for phones, the LAN, frp / a domain: prints links with an access token
```

A light-yellow web interface with a side menu: pick a video (on this computer, or upload from a phone or another computer) → tick outputs, see the time estimate → start;
while it runs, follow each step's progress and the log and open the frame marker; when done, play the compare video in the page, download outputs, make analysis or contribution packs.
The page uses relative addresses only, so frp or a reverse proxy can map the port to a domain; when open to the LAN or the internet a token is required (open the `?token=…` link once, the browser remembers it).
The terminal interface (`maiig`, or double-click `maiig.bat`) still works; both see the same outputs.

### CPU route and GPU route (model)

| Route | How the cabinet is found | Needs |
|---|---|---|
| CPU (default) | Classical algorithm: auto-detect, SIFT tracking, calibration, rescue of lost frames | Only the installation above |
| GPU | Keypoint model: finds the 8 judgement dots and 8 buttons in every frame (inferring the ones covered by hands), then each frame is refined with SIFT from that start and calibrated twice | A trained model + ONNX Runtime; much faster with a graphics card |
| YOLO (optional) | Same, with Ultralytics YOLO-pose as the point finder; classes for notes (tap / hold / star …) are reserved, so notes can be recognised once note labels exist | `pip install ultralytics` + a trained YOLO model |

After the points are found, locking, the joint inner/outer solve, stabilization, rectification and layouts are identical for all routes. Pick one in the "Route" drop-down on the Run page of the interface.

```bash
maiig run video --backend gpu                # use the model (auto: used automatically when a model and a GPU exist)
maiig model check                            # GPU and model status
```

Training a model (on a machine with a graphics card; NVIDIA, AMD and Apple M-series are detected automatically):

```bash
pip install torch onnx onnxruntime          # pick the PyTorch build for your GPU at pytorch.org: CUDA (NVIDIA) / ROCm (AMD, Linux) / default (Mac)
maiig model data data_dir --yolo YOLO_DATASET --video ./maiig_out/IMG_5142   # training data from existing locks, no hand labelling
maiig model train data_dir                   # train, then export kpnet.onnx
maiig model install maiig_model/kpnet.onnx   # install to ~/.maiig/models/; maiig run finds it from then on

# YOLO route (optional)
pip install ultralytics
maiig model yolo-data data_dir yolo_dataset    # the same training data in YOLO-pose format
maiig model yolo-train yolo_dataset            # train (downloads yolo11n-pose pretrained weights)
maiig model install maiig_yolo/yolo/weights/best.pt
maiig run video --backend yolo
```

Inference acceleration: `onnxruntime-gpu` for NVIDIA; `onnxruntime-directml` for AMD / Intel GPUs on Windows; the default `onnxruntime` on Mac (CoreML).

### Frame marker and analysis pack

If automatic cabinet detection fails, or you want a more accurate start, mark it by hand:

```bash
maiig mark IMG_5980.mov                      # opens in your browser (local only, no network)
```

- Hold `I` and left-click: **inner frame** (points on the judgement ring, an ellipse is fitted from 5+); hold `O`: **outer frame** (the button ring: click the centres of the 8 buttons, not the outer light ring);
  hold `D`: judgement dots (most accurate, optional); hold `R` and click: a custom region (named when you release R). One inner and one outer frame per frame.
- Delete: `I` / `O` / `D` / `R` + `Delete`; undo: `Z`; space plays, arrow keys step frames. Marks are saved automatically to `<output>/marks/marks.json`.
- The next `maiig run` starts from the marks instead of detecting the cabinet automatically.

To send feedback to the developers:

```bash
maiig pack ./maiig_out/IMG_5980              # marks + per-mark comparison images + contact sheet + logs (no full video)
```

Each marked frame gets a "your marks vs the algorithm" image; `summary.json` lists the deviation after mapping your marks to the front view (centre offset, roundness).
The images are frames from your video: look at them before sending. The "Run" page of the interactive UI has buttons for both.

If you want your footage to help improve the model (the project is open source, so a better model helps everyone):

```bash
maiig contribute ./maiig_out/IMG_5980 --submit   # sampled frames + automatic 16-point labels as a training pack (≤ 24 MB), then opens a pre-filled issue
```

The pack is only created on your computer and **never uploaded automatically**: look through the images, then drag the zip into the issue page that opens (the interface has a "Contribute" button).
The repository reviews submissions automatically once a day (format, label geometry, duplicates against existing data, faces in the frames); accepted ones join the public training dataset
(release `dataset`) and the result is posted in the issue; packs with faces go to a human. Maintainers fetch the merged data with `maiig model fetch-data`, train, and publish to the
release `models`; everyone's client then picks up the new model automatically.


### Live mode (beta, for OBS)

Process while you play: camera / capture card / network stream / file in, stabilized or rectified out to OBS. Audio and video sit in the same buffer and are delayed and sent out together, so they never drift apart.

```bash
maiig live video-or-stream-url --delay 2                              # default output udp://127.0.0.1:23000
maiig live "video=Capture Card:audio=Microphone" --device dshow       # Windows camera / capture card (avfoundation on Mac, v4l2 on Linux)
```

- OBS: add a Media Source, untick "Local File", enter `udp://127.0.0.1:23000`, input format `mpegts`. Audio is included, no sync offset needed. You can also push with `--out srt://…` / `rtmp://…`, or record with `--out file.mp4`.
- `--delay` is the overall delay in seconds and is yours to choose: 0.2 s can only smooth with past frames and shakes; **2 s (default)** already gives the smoothing its full window; longer brings nothing extra yet.
- `--mode stab`: stabilize only, no model needed. `screen` / `buttons` / `cabinet`: rectify with the mvnet model: one ships with the program (`maimai_rectify/assets/mvnet.onnx`, trained on 4 real and 2 pseudo videos); `~/.maiig/models/mvnet.onnx` or `--model` swaps in your own; needs onnxruntime, otherwise it stabilizes only.
- Unreliable frames are filled from their neighbours, a briefly lost cabinet holds the last position, a long loss fades to the original picture (never black). These spots are logged in `*_events.jsonl`; `--mark` shows a small dot in the top-right corner.
- Rectification accuracy depends on the mvnet model; to train it on your own machine (Mac / NVIDIA / AMD, no certificate needed) see [docs/mvnet_train.md](docs/mvnet_train.md) (Chinese). Stabilization is ready to use.

### Layouts and masks

Lays out outputs that are already rendered, without re-running the locks or renders:

```bash
maiig layouts                                                  # built-in layouts (landscape / portrait / picture-in-picture / chart slots …)
maiig compose ./maiig_out/IMG_5980 -l chart_landscape --chart chart.mp4 --right jacket.png --preview   # preview one frame first
maiig compose ./maiig_out/IMG_5980 -l chart_landscape --chart chart.mp4 --right jacket.png             # compose the whole clip (with comparison video)
maiig run IMG_5980.mov -m stab --chart chart.mp4 -l chart_portrait                                     # or in the same run (portrait)
```

- **Chart preview video** (`--chart`, left slot): an external video, aligned to the timeline automatically by audio (beat cross-correlation with the gameplay video's music); outside the chart video's time range the window fades out.
  Alignment is **piecewise**: in edited videos (a highlight clip first and then the full play, or a cut in the middle) each piece is matched on its own, and parts without music (song select, results) are skipped.
  The music start of both sides and the count-in beats before it are detected and printed for checking. If it is off, set `offset` in the layout by hand.
- **Right-side media** (`--right`): an image or a video (videos are synced the same way); without it the layout default applies (nothing).
- Both slots exist in the landscape `chart_landscape` and portrait `chart_portrait` layouts; without a chart video the left slot shows the screen-only picture-in-picture.
- The outside area and background are only blurred by default, not dimmed; areas the camera never saw are extended from the surrounding picture instead of being a dark patch.

To customize, copy a JSON from `maimai_rectify/layouts/` or [docs/layout_example/](docs/layout_example/) and edit it. You can change the canvas size, main layer, focus shape and size, feathering, the outside treatment (blur / dim / desaturate / tint, or a solid colour or image), use your own mask PNG (white = focus), and add picture-in-picture with a frame image and PNG stickers. The fields are documented at the top of `compose.py`. The "版式与蒙版" (layout and mask) page of the interactive interface edits these settings with a preview.

The outputs are in the `stab/`, `cabinet/` and `screen/` folders of the output directory, each with the result and a side-by-side `compare.mp4`.

### Running the steps by hand (for development)

`maiig run` calls these scripts in order. If the source is iPhone HDR (HLG), convert it to SDR at a constant frame rate first:

```bash
ffmpeg -i in.mov -vf "fps=30000/1001,zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p" -c:v libx264 -preset ultrafast -crf 14 -c:a copy sdr.mp4
```

Run the following from the `maimai_rectify/` directory (what each step does: see [Modules](maimai_rectify/README.en.md)):

```bash
python track.py sdr.mp4 auto track.npz                                   # find the cabinet, pick a reference frame, track
python calibrate.py sdr.mp4 track.npz track_cal.npz --debug cal.jpg      # calibrate the 8 judgement dots on the median view
python rescue.py sdr.mp4 track_cal.npz track_cal_template.png track2.npz # recover lost frames
python dotlock.py sdr.mp4 track2.npz lockA.npz --eval                    # first 8-dot lock
python relocalize.py sdr.mp4 lockA.npz reloc.npz                         # recover song-select / result segments from the outer cabinet

python dotlock.py sdr.mp4 track2.npz lockS.npz --eval --init reloc.npz                    # screen layer: 8-dot lock
python dotlock.py sdr.mp4 track2.npz lockB.npz --eval --init lockS.npz --buttons-only     # button layer
python jointlock.py fuse lockS.npz lockB.npz lockSf.npz lockBf.npz                         # estimate parallax, make both layers consistent
python dotlock.py sdr.mp4 track2.npz lockJ.npz --eval --init lockSf.npz --joint lockBf.npz --joint-buttons lockJB.npz   # joint inner/outer lock

python stabilize.py sdr.mp4 lockJ.npz out_stab                           # stabilized version (report includes the independent stability metric)
python render3.py sdr.mp4 track2.npz out_cab cabinet 720 lockJ.npz lockJB.npz       # front-view cabinet (sampling by height)
python render3.py sdr.mp4 track2.npz out_scr screen_only 720 lockJ.npz lockJB.npz   # screen only
```

## Checks and regression

```bash
python maimai_rectify/shake_metric.py out_stab/compare.mp4 --half right   # independent stability metric: picture only, no lock files
python tools/stability_regress.py <YOLO dataset dir>                       # stability regression (synthetic cases + existing outputs)
tools/test_autoinit.sh <YOLO dataset dir>                                   # auto-initialization regression
python tools/compare_render.py <YOLO dataset dir> IMG_5980 cmp.jpg          # same-frame comparison of front-view renderers
```

## Documents

| Document | Contents |
|---|---|
| [Modules](maimai_rectify/README.en.md) | What each script does, pipeline order, data file fields |
| [Handoff notes](docs/HANDOFF.md) (Chinese) | Current status, hard requirements, remaining tasks and acceptance criteria (authoritative); §8 holds each round's progress and numbers |
| [Dev log](docs/dev_log_README.md) (Chinese) | Commands and approach of each prototype version (v3–v14) |
| [Original design](docs/original_design.md) (Chinese) | The overall plan from early December (module split, milestones); the handoff notes take precedence |
| [Comparison images](docs/images/) | Before/after screenshots of the key problems |
| [Layout example](docs/layout_example/) | A custom layout JSON with mask, frame and sticker images to start from |
| [Agent usage guide](AGENTS.md) (Chinese) | For LLMs / agents operating this tool for a user: installing, producing outputs; understanding and every action need the user's approval first |
| [Development guide](CLAUDE.md) (Chinese) | For developers / AI changing this project's code: conventions, validation, known pitfalls |

## Layout

```
maimai_rectify/   main pipeline and tools (each script's docstring has its usage)
  cli.py / pipeline.py / tui.py   the maiig command: one-command pipeline, terminal interface
  compose.py / layouts/           layout composer: canvas, focus mask, outside treatment, picture-in-picture, stickers
  autoinit.py / calibrate.py      auto-initialization (coarse pose + median-view calibration)
  track.py / rescue.py / relocalize.py
  dotlock.py / jointlock.py       8-dot lock, joint inner/outer lock
  relief.py / render3.py          front-view rendering by height
  stabilize.py / shake_metric.py  stabilization, independent stability metric
  assets/                         small assets for auto-initialization (generated by tools/build_assets.py)
tools/            evaluation, simulation, synthetic test videos, regression scripts
tests/            stability regression cases and baseline
data/             lock results of the three test clips (no video)
docs/             HANDOFF.md (current status and numbers, authoritative), dev log, original design, comparison images
```

## Current status

Done and validated on offline data (training-set frames, pseudo-videos, simulation). Detailed numbers: [handoff notes §8](docs/HANDOFF.md#8-进展记录).

| Module | Result |
|---|---|
| Auto-initialization | Leave-one-clip-out on three clips: median 8-dot error after calibration 2.0 / 11.1 / 1.4 px (1080 wide); in 4861 the player's arm hides 3 dots most of the time |
| Independent stability metric | Within 6% of ground truth on synthetic shake; noise floor 0.09 px |
| Joint inner/outer lock | In simulation with hidden judgement dots, screen error p95 10.1 → 2.9 px; relative jitter between the two layers is gone |
| Rendering by height | As clean as the old two-layer + edgecrop, no seam, automatic lip calibration, per-frame symmetric crop |
| `maiig` command and interface | One command runs all steps and outputs on a pseudo-video; resumes where it stopped; works from a clean install |
| Layout composer | 6 built-in layouts (landscape / portrait) + custom masks / framed picture-in-picture / stickers; external chart video synced by audio automatically (9 ms error on a synthetic test); single-frame preview under 1 s, whole-clip 1080p at about 10 frames/s |
| Outer buttons deformed | The automatic pipeline now corrects the key-ring offset (ringfix); on the pseudo-video the offset went from 0.13 to 0.006 ring radii |
| Real oblique video (IMG_5142) | All three outputs on the full clip; stabilized high-frequency shake p95 0.42 → 0.25 px (independent metric); about 26 minutes on 4 cores for a 2.4-minute clip |
| Multi-core | Locking, rendering and stabilization run frame-parallel, bit-identical to single-core; about 1.8× faster end to end on 4 cores |
| Live mode (beta) | Audio/video sync: in a flash + beep test the output offsets match the input to the millisecond; on a 4-core CPU stabilize-only runs at 76 fps and rectify at 30 fps (just enough for 30 fps video); stabilize-only high-frequency shake p95 0.15 → 0.04 px; rectify (bundled model, 2 s delay) differs from the offline lock by p50 3.6 / p95 6.2 px |

**Not done yet**: full-length acceptance on original clips other than IMG_5142 (IMG_5575 not run yet); a note (tap/hold/star) detector for positioning aid; global stabilization for segments where the screen cannot be locked; dynamic zoom; lens undistortion for action cameras; real 360° footage.

## Conventions

- The main documents are in Chinese; the README and the module overview also have English versions with matching sections. Change one, update the other.
- Long videos are always streamed, never loaded whole into memory.
- Delivered file names use only letters, digits, spaces and `._-`.
- No black frames or "not locked" placeholders, no doubled screen, no black frame drawn over the picture.

## Privacy

maiig processes videos on your own computer and **does not send videos, frames or any personal information anywhere**. It only goes online in these cases, all under your control:
- **Update checks**: at start-up (at most every 12 hours) it asks GitHub for the latest version and models (turn off with `maiig update --auto off`); a plain download request with none of your information.
- **Downloads**: installing / updating the program and models from GitHub and PyPI, and downloading a web video when you paste its link.
- **Contributions / analysis packs**: a pack is sent only when you click "Send to the maintainer" (or use `--upload`) and confirm; it goes to the project maintainer's server (not public).
  Or you submit it in a GitHub issue yourself (public). maiig never uploads automatically. How the maintainer runs the inbox: [docs/contrib_server.md](docs/contrib_server.md) (Chinese).
- **Anonymous usage statistics (optional, off by default)**: you are asked once at first start, and nothing is sent unless you agree. Only version, OS, language, which feature and route, success or the failing step, rough ranges of time taken and video length / resolution, and a random install ID (created only after you agree, deleted when you turn it off) are sent;
  never videos or frames, file names or paths, URLs, user or computer names. Turn it off any time: `maiig config telemetry off` or the web page "Environment & updates"; `maiig config telemetry show` shows what is sent, and what has been sent is kept in `~/.maiig/telemetry_sent.jsonl`.
  With no statistics address configured nothing is sent and nobody is asked.
- **The web interface** only opens on this computer by default; only when you start it with `--host 0.0.0.0` can people on your network with the token reach it.

## Code signing

The Windows installer is currently released unsigned (see Installation for the prompt). The build is already wired for SignPath's free open-source signing:
to sign later, add `SIGNPATH_API_TOKEN` and `SIGNPATH_ORGANIZATION_ID` in the repository settings once approved, and put back the "Code signing policy" text SignPath requires.

## License

This project is open source under the [GNU AGPL-3.0](LICENSE): you may use, modify and redistribute it; if you distribute
a modified version, or offer one to others as a network service, you must publish its source under the same license.
Repository: https://github.com/uesrbai/maimai-ideal-guide
