# Module overview (maimai_rectify/)

[中文](README.md) | **English**

[Home](../README.en.md) · **Modules** · [Handoff notes (Chinese)](../docs/HANDOFF.md) · [Dev log (Chinese)](../docs/dev_log_README.md) · [Agent usage guide (Chinese)](../AGENTS.md)

All the scripts live here. Each script's docstring has its full usage; the per-version approach and commands are in the [dev log](../docs/dev_log_README.md) (Chinese only). Run the commands below from this directory.

## Canonical coordinates

Screen centre at the origin, judgement-ring radius = 1, y pointing down; the 8 judgement dots and 8 buttons sit at 22.5° + 45°·k (clockwise from the top, k=0 is the top-right one). The display edge is at r≈1.125, the button reference point at r≈1.33. `Hcan` = 3×3 homography from source-video pixels to canonical coordinates. A plane at height h: `G_h = G_s + h·w` (G_s = Hcan⁻¹, w is the parallax vector, buttons at h=1).

## Command entry point (maiig)

| Script | What it does |
|---|---|
| `cli.py` | The `maiig` command: no arguments opens the interactive interface; `run` / `steps` / `check` / `metric` / `mark` / `pack` subcommands |
| `pipeline.py` | One-command pipeline: calls the scripts below in order as subprocesses, caches results in `<output dir>/work/`, resumes where it stopped, falls back when an optional step fails |
| `tui.py` | Terminal interface (Textual): pick a video, tick outputs, step progress, live log, single steps, layouts and masks, metrics, environment check |
| `marker.py` + `marker.html` | Frame marker (`maiig mark`): a local web page; hold I / O / D / R and click to mark the inner frame (judgement ring), outer frame (button centres), dots and regions, saved to `marks/marks.json`; `track.py auto` starts from it when present. `maiig pack` builds an analysis pack (comparison images, marks vs algorithm deviation, logs) |
| `kpnet.py` | GPU route: keypoint network (16 heatmaps, about 1.9M parameters), pre-/post-processing, device selection (CUDA / ROCm / MPS / DirectML / CPU), ONNX Runtime inference |
| `kp_data.py` / `kp_train.py` / `kp_detect.py` | Training data from existing locks (no hand labelling) / training and ONNX export / the pipeline's detect step: 16 points per frame → joint solve → `work/track2.npz` |
| `kp_refine.py` | GPU / YOLO routes: per-frame SIFT alignment to the reference template starting from the model pose (multi-core), then a second calibration |
| `kp_yolo.py` | YOLO route (optional): converts training data to YOLO-pose format, trains (Ultralytics), infers (same 16-point output as kpnet); classes reserved for notes |
| `web.py` + `web/` | Web interface (`maiig web`): job queue, progress, stop / resume, upload, file picker, output playback (seekable), frame marker, analysis / contribution packs, updates, stop service, access token |
| `cvio.py` | Makes `cv2.imread` / `imwrite` work with non-ASCII paths (on Windows the originals fail silently) |
| `parallel.py` | Multi-core: frame-range chunks in processes (spawn) / thread pools; `MAIIG_JOBS` or `maiig run -j` sets the core count |
| `compose.py` + `layouts/*.json` | Layout composer: outputs placed on a canvas, focus mask, blurred / dimmed / tinted outside area, custom masks, picture-in-picture (optionally framed), stickers, left/right external media slots (chart video synced by audio); single-frame preview, streamed whole-clip composition |

## Main pipeline (in call order)

| Step | Script | What it does | Input → output |
|---|---|---|---|
| 1 | `autoinit.py` (called by `track.py … auto`) | Finds the cabinet, picks a reference frame, coarse pose | video → reference frame + 8 judgement dots |
| 2 | `track.py` | SIFT tracking against the reference frame as template | video → `track.npz` |
| 3 | `calibrate.py` | Finds the 8 dots precisely on the canonical median view and corrects the whole clip | `track.npz` → `track_cal.npz` |
| 4 | `rescue.py` | Second pass on lost frames with a wider mask | → `track2.npz` |
| 5 | `relocalize.py` | Recovers song-select, result and other segments using the outer cabinet as template | lock file → `reloc.npz` |
| 6 | `dotlock.py` | Sub-pixel lock on 8 judgement dots + 8 buttons; `--buttons-only` locks the button layer; `--joint` locks inner and outer rings together | → `lockS.npz` / `lockB.npz` / `lockJ.npz` + `lockJB.npz` |
| 6b | `ringshift.py auto` | Measures and corrects the key-ring offset of the button layer (oblique-shot parallax gets baked into the button templates; without this the outer buttons are deformed) | `lockB` → `lockBr.npz` |
| 7 | `jointlock.py` | Screen + height × parallax model: `analyze` checks the fit, `fuse` merges the two layers and estimates parallax | `lockS` + `lockB` → both layers with `parallax` |
| 8 | `stabilize.py` | Stabilized version: keeps the camera's viewpoint, smooths the camera path; report includes the independent stability metric | lock → `stabilized.mp4`, `compare.mp4` |
| 9 | `render3.py` + `relief.py` | Front-view version: sampling by height (screen / bezel lip / button panel), automatic lip calibration, per-frame symmetric crop | lock → `rectified.mp4`, `compare.mp4` |

## Checks and metrics

| Script | What it does |
|---|---|
| `shake_metric.py` | Independent stability metric: looks only at the output picture (KLT + RANSAC); reports high-frequency jitter, local jitter and slow drift |
| `verify_output.py` / `verify_buttons_view.py` | Whether judgement dots and buttons stay pinned in the output |
| `gap_check.py` / `check_disc.py` / `concentric.py` / `evaluate.py` / `shake_report.py` | Side gaps, disc gaps, key-ring concentricity, per-frame offset, frame-to-frame shake |
| `preview_views.py` | Preview of the four framings |

## Helper tools

| Script | What it does |
|---|---|
| `audio_sync.py` | Syncs external music to the video (self-test error ≤2.5 ms) |
| `chart.py` | Parses simai `maidata.txt`, note timings; overlay highlights notes on the screen-only version |
| `export_editors.py` | Editor exports: AE, FCPXML, FCP7 xmeml, SRT (CapCut) |
| `export_yolo.py` | Builds a YOLO-pose training set from the locks automatically |
| `equirect.py` | 360° footage (synthetic self-test only) |
| `camera.py` | Focal length from homographies, pose decomposition |
| `edgecrop.py` | Bezel-lip sinusoid measurement (reused by relief calibration); fixed symmetric crop for the old renderer |
| `ringshift.py` | Key-ring offset correction of the button layer: `auto` measures from the source video (the pipeline's ringfix step); `measure` / `fix` are the old way, measured on a rendered output |

## Deprecated / experimental (kept for reference)

`render.py`, `render2.py` (replaced by render3); `poselock.py` (physical pose with fixed intrinsics, not used because iPhone electronic stabilization changes the intrinsics); `radialfix.py`, `ringedge.py` (failed attempts at key-ring correction).

## Data file fields

- `track*.npz`: `H` (N,3,3), `inliers`, `rms`, `ref_idx`, `H0`, `fps`; `calib` after calibration
- `lock*.npz`: `Hcan` (N,3,3), `status` (0 tracked / 1 interpolated / 2 held or not locked), `far`, `used`, `off_before/after`, `score_before/after`; joint-lock outputs also carry `parallax` (N,3)
- `edgefix.npz`: `lip` = (a,b,c), r_lip(θ)=a+b·sinθ−c·cosθ; `r_c` crop radius
- `assets/`: `radial_profile.npy`, `cabinet_template.png` (generated from the training set by `../tools/build_assets.py`)
