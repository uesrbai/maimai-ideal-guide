"""界面语言：中文（zh）/ 日本語（ja）/ English（en）。

用哪种：环境变量 MAIIG_LANG > 设置（~/.maiig/config.json 的 lang，`maiig lang en` 或界面里改）> 系统语言 > 中文。
t('key', **kw) 取文字；step_title / step_desc 给流程每一步的名称和说明。
各脚本自己打印的技术日志不翻译（多为英文 / 中文混合）。
"""
import json, locale, os

LANGS = {'zh': '中文', 'ja': '日本語', 'en': 'English'}
_CFG = os.path.join(os.path.expanduser('~'), '.maiig', 'config.json')


def system_lang():
    cands = [os.environ.get(k, '') for k in ('LC_ALL', 'LC_MESSAGES', 'LANG')]
    try:
        cands.append(locale.getlocale()[0] or '')
    except Exception:
        pass
    if os.name == 'nt':
        try:
            import ctypes
            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            cands.insert(0, locale.windows_locale.get(lcid, ''))
        except Exception:
            pass
    for c in cands:
        c = (c or '').lower()
        if c.startswith('ja') or 'japan' in c:
            return 'ja'
        if c.startswith('zh') or 'chinese' in c:
            return 'zh'
        if c.startswith('en') or 'english' in c:
            return 'en'
    return 'zh'


def get_lang():
    v = os.environ.get('MAIIG_LANG', '').lower()[:2]
    if v in LANGS:
        return v
    try:
        v = json.load(open(_CFG, encoding='utf-8')).get('lang', '')
        if v in LANGS:
            return v
    except Exception:
        pass
    return system_lang()


def set_lang(lang):
    if lang not in LANGS:
        raise ValueError(lang)
    os.makedirs(os.path.dirname(_CFG), exist_ok=True)
    try:
        c = json.load(open(_CFG, encoding='utf-8'))
    except Exception:
        c = {}
    c['lang'] = lang
    json.dump(c, open(_CFG, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.environ['MAIIG_LANG'] = lang


# ---------------------------------------------------------------- 流程每一步

STEP_TITLES = {
    'sdr': ('转换视频（HDR→SDR、恒定帧率）', '動画を変換（HDR→SDR・固定フレームレート）', 'Convert video (HDR→SDR, constant frame rate)'),
    'track': ('自动找机台并跟踪', '筐体を自動検出して追跡', 'Find the cabinet and track it'),
    'calibrate': ('精确校准 8 个判定点', '判定点 8 個を精密キャリブレーション', 'Calibrate the 8 judgement dots'),
    'rescue': ('找回丢失帧', '見失ったフレームを回復', 'Recover lost frames'),
    'lock1': ('第一轮 8 点锁定', '8 点ロック（1 回目）', '8-dot lock, first pass'),
    'reloc': ('找回选歌/结算等段落', '選曲・リザルト区間を回復', 'Recover song-select / result segments'),
    'lockS': ('屏幕层锁定', '画面レイヤーのロック', 'Lock the screen layer'),
    'lockB': ('按键层锁定', 'ボタンレイヤーのロック', 'Lock the button layer'),
    'ringfix': ('修正键环偏心（外圈按键不变形）', 'ボタン環の偏心補正（外周ボタンを歪ませない）', 'Fix button-ring offset (no distorted outer buttons)'),
    'fuse': ('估计视差、两层一致', '視差を推定して 2 層をそろえる', 'Estimate parallax, align the two layers'),
    'joint': ('内外圈联合锁定', '内周・外周の同時ロック', 'Joint inner / outer ring lock'),
    'stab': ('出片：防抖版', '出力：手ぶれ補正版', 'Output: stabilized'),
    'cabinet': ('出片：回正机台版', '出力：正面補正（筐体）版', 'Output: rectified cabinet'),
    'screen': ('出片：纯屏幕版', '出力：画面のみ版', 'Output: screen only'),
    'compose': ('出片：版式合成版', '出力：レイアウト合成版', 'Output: layout composite'),
    'detect': ('模型逐帧找判定点和按键', 'モデルで毎フレーム判定点とボタンを検出', 'Model finds dots and buttons in every frame'),
    'refine': ('逐帧 SIFT 细化（多核）', 'フレームごとに SIFT で精密化（マルチコア）', 'Per-frame SIFT refinement (multi-core)'),
    'calibrate2': ('再校准一次（细化后更准）', '再キャリブレーション（精密化後）', 'Calibrate again (after refinement)'),
}
STEP_DESCS = {
    'sdr': ('把视频转成统一格式（HDR 转普通色彩、固定 29.97 帧/秒），后面每一步都读它',
            '動画を共通形式に変換（HDR を通常色に、29.97 fps 固定）。以降の全ステップがこれを読みます',
            'Converts the video to one format (HDR to normal colour, 29.97 fps); every later step reads it'),
    'track': ('在画面里找到机台的判定环，再一帧一帧跟住它（只能用一个核）', '画面内で筐体の判定リングを見つけ、1 フレームずつ追跡します（1 コアのみ）',
              'Finds the judgement ring and follows it frame by frame (single core)'),
    'calibrate': ('把几十帧叠在一起，精确找出 8 个判定点，修正跟踪的整体偏差', '数十フレームを重ねて判定点 8 個を正確に求め、追跡全体のずれを補正します',
                  'Stacks dozens of frames to find the 8 dots precisely and remove the tracking bias'),
    'rescue': ('把跟踪丢掉的帧（手挡住、画面糊）找回来', '追跡が外れたフレーム（手で隠れた・ブレた）を取り戻します', 'Recovers frames the tracker lost (hands in the way, blur)'),
    'lock1': ('每帧对准 8 个判定点，把位置锁到亚像素精度（多核）', '毎フレーム判定点 8 個に合わせ、サブピクセル精度でロック（マルチコア）',
              'Aligns the 8 dots in every frame to sub-pixel accuracy (multi-core)'),
    'reloc': ('找回选歌、结算这些看不到判定环的段落', '判定リングが見えない選曲・リザルト区間を取り戻します', 'Recovers song-select and result segments where the ring is not visible'),
    'lockS': ('屏幕层再锁一遍（多核）', '画面レイヤーをもう一度ロック（マルチコア）', 'Locks the screen layer again (multi-core)'),
    'lockB': ('按键层单独锁定：按键比屏幕凸出来，位置有视差（多核）', 'ボタンレイヤーを別にロック：ボタンは画面より手前にあり視差があります（マルチコア）',
              'Locks the button layer separately: buttons stand out from the screen, so they have parallax (multi-core)'),
    'ringfix': ('修正按键圈的偏心，避免外圈按键变形', 'ボタン環の中心ずれを補正し、外周ボタンの歪みを防ぎます', 'Corrects the button-ring offset so outer buttons are not distorted'),
    'fuse': ('估计按键层和屏幕层之间的视差，让两层一致', 'ボタン層と画面層の視差を推定し、2 層をそろえます', 'Estimates the parallax between button and screen layers to align them'),
    'joint': ('判定点和按键一起解每帧的位姿，手挡住一部分也稳（多核）', '判定点とボタンから毎フレームの姿勢を同時に解きます。一部が手で隠れても安定（マルチコア）',
              'Solves each frame from dots and buttons together, stable even when hands cover some (multi-core)'),
    'stab': ('出片：防抖版（保留原视角，只去掉手抖）', '出力：手ぶれ補正版（元のアングルのまま揺れだけ除去）', 'Output: stabilized (keeps the angle, removes shake)'),
    'cabinet': ('出片：回正机台版（转成正面视角）', '出力：正面補正版（正面から見た映像に変換）', 'Output: rectified cabinet (front-on view)'),
    'screen': ('出片：纯屏幕版（只保留圆形屏幕）', '出力：画面のみ版（円形画面だけ）', 'Output: screen only (just the round screen)'),
    'compose': ('出片：版式合成版（画布、蒙版、画中画、谱面视频）', '出力：レイアウト合成版（キャンバス・マスク・ワイプ・譜面動画）', 'Output: layout composite (canvas, mask, picture-in-picture, chart video)'),
    'detect': ('模型逐帧找 8 个判定点和 8 个按键（有显卡会快很多）', 'モデルが毎フレーム判定点 8 個とボタン 8 個を検出（GPU があると大幅に高速）',
               'The model finds the 8 dots and 8 buttons in every frame (much faster with a GPU)'),
    'refine': ('以模型结果为起点，每帧用特征点精确对准（多核）', 'モデルの結果を起点に、毎フレーム特徴点で精密に合わせます（マルチコア）',
               'Starting from the model, aligns every frame precisely with feature points (multi-core)'),
    'calibrate2': ('细化后再校准一次，去掉剩下的整体偏差', '精密化後にもう一度キャリブレーションし、残りのずれを除きます', 'Calibrates again after refinement to remove the remaining bias'),
}
_IDX = {'zh': 0, 'ja': 1, 'en': 2}


def step_title(key, default=None, lang=None):
    v = STEP_TITLES.get(key)
    return v[_IDX[lang or get_lang()]] if v else (default or key)


def step_desc(key, lang=None):
    v = STEP_DESCS.get(key)
    return v[_IDX[lang or get_lang()]] if v else ''


# ---------------------------------------------------------------- 其他文字

S = {
    'sec': ('{n} 秒', '{n} 秒', '{n}s'),
    'min_sec': ('{m} 分 {s:02d} 秒', '{m} 分 {s:02d} 秒', '{m}m {s:02d}s'),
    'min': ('{m} 分钟', '{m} 分', '{m} min'),
    'hour_min': ('{h} 小时 {m} 分', '{h} 時間 {m} 分', '{h}h {m}m'),
    'about': ('约 {x}', '約 {x}', 'about {x}'),
    'est': ('预计 约 {x}', '予想 約 {x}', 'est. {x}'),
    'prog': ('{pct}% · 已用 {el} · 剩约 {left}', '{pct}% · 経過 {el} · 残り約 {left}', '{pct}% · {el} elapsed · ~{left} left'),
    'running': ('进行中：{names} · 总共已用 {el} · 全部剩约 {left}', '処理中：{names} · 合計経過 {el} · 全体の残り約 {left}',
                'Running: {names} · {el} elapsed · ~{left} left overall'),
    'took': ('用时 {x}', '所要 {x}', 'took {x}'),
    'skip': ('已完成，跳过', '完了済み、スキップ', 'done, skipped'),
    'retry_now': ('失败，{w} 秒后自动重试（第 {a}/{n} 次）', '失敗、{w} 秒後に自動で再試行（{a}/{n} 回目）', 'failed, retrying in {w}s ({a}/{n})'),
    'plan_total': ('预计共约 {x}', '予想合計 約 {x}', 'about {x} in total'),
    # 选界面
    'choose_title': ('maiig：舞萌DX录像防抖 / 正视角还原', 'maiig：maimai DX 録画の手ぶれ補正 / 正面補正', 'maiig: maimai DX video stabilization / front-view rectification'),
    'choose_1': ('  1. 终端界面：就在这个窗口里操作（键盘、鼠标都能用）', '  1. ターミナル画面：このウィンドウで操作（キーボード・マウス対応）',
                 '  1. Terminal interface: work right in this window (keyboard and mouse)'),
    'choose_2': ('  2. 网页界面：在浏览器里打开，界面更直观（maiig web --host 0.0.0.0 还能给手机、局域网用）',
                 '  2. Web 画面：ブラウザで開く、より見やすい画面（maiig web --host 0.0.0.0 でスマホや LAN からも）',
                 '  2. Web interface: opens in your browser, easier to use (maiig web --host 0.0.0.0 for phones / LAN)'),
    'choose_ask': ('选哪个？输入 1 或 2，直接回车 = 1；后面加 ! 以后都用它（例如 2!）：', 'どちらにしますか？ 1 か 2 を入力、Enter のみ = 1。! を付けると次回から固定（例：2!）：',
                   'Which one? Type 1 or 2, Enter = 1; add ! to remember (e.g. 2!): '),
    'choose_saved': ('记住了：以后直接打开{x}（改回每次都问：maiig ui --default ask）', '保存しました：次回から{x}を直接開きます（毎回聞く設定に戻す：maiig ui --default ask）',
                     'Saved: {x} opens directly from now on (ask again each time: maiig ui --default ask)'),
    'ui_web': ('网页界面', 'Web 画面', 'the web interface'),
    'ui_tui': ('终端界面', 'ターミナル画面', 'the terminal interface'),
    'be_cpu': ('CPU 路线（传统算法）', 'CPU ルート（従来アルゴリズム）', 'CPU route (classical algorithm)'),
    'be_yolo_noul': ('YOLO 路线需要 ultralytics（pip install ultralytics），改用 CPU 路线', 'YOLO ルートには ultralytics が必要です（pip install ultralytics）。CPU ルートを使います',
                     'The YOLO route needs ultralytics (pip install ultralytics); using the CPU route'),
    'be_yolo_nomodel': ('YOLO 路线的模型不存在（先 maiig model yolo-train），改用 CPU 路线', 'YOLO モデルがありません（maiig model yolo-train）。CPU ルートを使います',
                        'No YOLO model (run maiig model yolo-train); using the CPU route'),
    'be_yolo': ('YOLO 路线（{x}）', 'YOLO ルート（{x}）', 'YOLO route ({x})'),
    'be_gpu_nomodel': ('GPU 路线要求的关键点模型不存在，改用 CPU 路线（先 maiig model train）', 'GPU ルートのモデルがありません。CPU ルートを使います（maiig model train）',
                       'No keypoint model for the GPU route; using the CPU route (run maiig model train)'),
    'be_gpu': ('GPU 路线（关键点模型 {x}）', 'GPU ルート（キーポイントモデル {x}）', 'GPU route (keypoint model {x})'),
    'be_cpu_nomodel': ('CPU 路线（传统算法；没有关键点模型）', 'CPU ルート（従来アルゴリズム。キーポイントモデルなし）', 'CPU route (classical algorithm; no keypoint model)'),
    'be_cpu_nogpu': ('CPU 路线（传统算法；有模型但没检测到 GPU，--backend gpu 可强制用模型）', 'CPU ルート（モデルはあるが GPU 未検出。--backend gpu でモデルを強制）',
                     'CPU route (a model exists but no GPU was found; --backend gpu forces the model)'),
    'be_gpu_prov': ('GPU 路线（关键点模型，{x}）', 'GPU ルート（キーポイントモデル、{x}）', 'GPU route (keypoint model, {x})'),
    'plan_note': ('视频 {dur}（约 {nf} 帧，{w}×{h}），{j} 核，{why}：{tail}', '動画 {dur}（約 {nf} フレーム、{w}×{h}）、{j} コア、{why}：{tail}',
                  'Video {dur} (about {nf} frames, {w}×{h}), {j} cores, {why}: {tail}'),
    'plan_run': ('要跑 {n} 步，预计共约 {x}', '{n} ステップ、予想合計 約 {x}', '{n} steps, about {x} in total'),
    'plan_all_done': ('全部已完成', 'すべて完了済み', 'everything is already done'),
    'br_title': ('用哪个浏览器打开网页界面？', 'どのブラウザで Web 画面を開きますか？', 'Open the web interface in which browser?'),
    'br_default': ('系统默认浏览器', '既定のブラウザ', 'System default browser'),
    'br_none': ('不打开（我自己复制地址）', '開かない（アドレスを自分でコピー）', "Don't open (I'll copy the address)"),
    'br_ask': ('输入数字，直接回车 = 1：', '番号を入力（Enter のみ = 1）：', 'Enter a number (Enter = 1): '),
    'br_copy': ('没有打开浏览器。把这个地址复制到浏览器里：{url}', 'ブラウザは開きません。このアドレスをブラウザに貼り付けてください：{url}',
                'Not opening a browser. Paste this address into one: {url}'),
    'dl_title': ('下载网络视频', 'ネット動画をダウンロード', 'Download the web video'),
    'dl_desc': ('先把链接里的视频下载到本机（视频网站的链接要用 yt-dlp）', 'リンクの動画をまず PC にダウンロード（動画サイトは yt-dlp を使用）',
                'Downloads the linked video first (video-site links use yt-dlp)'),
    'dl_note': ('网络链接：先下载，下载完才能估算耗时', 'ネットのリンク：ダウンロード後に所要時間を見積もります', 'Web link: the time estimate comes after the download'),
    'lowres': ('视频只有 {w}×{h}，分辨率偏低（多半是微信 / 飞书 / QQ 传过、被压缩过的副本）：判定点太小，定位和回正会明显变差、更抖。尽量用手机相册里的原片。',
               '動画が {w}×{h} と低解像度です（チャットアプリで圧縮されたコピーの可能性）：判定点が小さく、位置合わせが不安定になります。スマホのアルバムにある元の動画を使ってください。',
               'The video is only {w}×{h} (probably a copy compressed by a chat app): the judgement dots are tiny, so positioning gets noticeably worse and shakier. Use the original from your phone if you can.'),
    'live_noinput': ('读不到输入：{x}', '入力を読めません：{x}', 'Cannot read the input: {x}'),
    'live_nomodel': ('没有 mvnet 模型（~/.maiig/models/mvnet.onnx），回正用不了，先只防抖', 'mvnet モデルがないため補正は使えません。手ぶれ補正のみ行います',
                     'No mvnet model (~/.maiig/models/mvnet.onnx): rectification is unavailable, stabilizing only'),
    'tel_ask_title': ('要分享匿名使用统计吗？（帮作者知道哪些功能有人用、哪里常出错）', '匿名の利用統計を共有しますか？（どの機能が使われ、どこで失敗しやすいかを作者が知るため）',
                      'Share anonymous usage statistics? (helps the author see which features are used and where things fail)'),
    'tel_ask_body': ('只发：版本、系统、语言、用了哪个功能和路线、成功或失败在哪一步、耗时和视频长度 / 分辨率的大概档位、一个随机安装编号。\n'
                     '不发：视频和画面、文件名和路径、网址、用户名、电脑名。随时可以关：maiig config telemetry off',
                     '送るのは：バージョン、OS、言語、使った機能とルート、成功 / 失敗したステップ、所要時間と動画の長さ / 解像度のおおまかな区分、ランダムなインストール番号だけ。\n'
                     '送らないもの：動画と映像、ファイル名とパス、URL、ユーザー名、PC 名。いつでもオフにできます：maiig config telemetry off',
                     'Sent: version, OS, language, which feature and route, success or the failing step, rough ranges of time taken and video length / resolution, a random install ID.\n'
                     'Never sent: videos or frames, file names or paths, URLs, user or computer names. Turn off any time: maiig config telemetry off'),
    'tel_ask_prompt': ('分享吗？输入 y 同意，直接回车 = 不分享：', '共有しますか？ y で同意、Enter のみ = 共有しない：', 'Share? Type y to agree, Enter = no: '),
    'tel_on': ('已开启匿名使用统计，谢谢！（关掉：maiig config telemetry off）', '匿名の利用統計をオンにしました。ありがとうございます！（オフ：maiig config telemetry off）',
               'Anonymous usage statistics on, thank you! (turn off: maiig config telemetry off)'),
    'tel_off': ('不分享使用统计（以后想开：maiig config telemetry on）', '利用統計は共有しません（オンにする：maiig config telemetry on）',
                'Not sharing usage statistics (to turn on later: maiig config telemetry on)'),
    'tel_status': ('匿名使用统计：{x}；发到 {url}', '匿名の利用統計：{x}；送信先 {url}', 'Anonymous usage statistics: {x}; sent to {url}'),
    'tel_st_on': ('开', 'オン', 'on'), 'tel_st_off': ('关', 'オフ', 'off'), 'tel_st_unset': ('还没问过（关）', '未確認（オフ）', 'not asked yet (off)'),
    'tel_no_url': ('（没有设置统计地址，什么都不会发）', '（送信先が未設定のため何も送信されません）', '(no address set, nothing is sent)'),
    'tel_what': ('一次出片会发送的内容，例如：', '動画を 1 本処理したときに送る内容の例：', 'What one run sends, for example:'),
    'tel_sent_log': ('已经发过的内容（最近 200 条）：{p}', '送信済みの内容（最新 200 件）：{p}', 'What has been sent (last 200): {p}'),
    'live_noort': ('回正要 onnxruntime（pip install onnxruntime），先只防抖', '補正には onnxruntime が必要です（pip install onnxruntime）。手ぶれ補正のみ行います',
                   'Rectification needs onnxruntime (pip install onnxruntime); stabilizing only'),
    'live_mode_stab': ('只防抖', '手ぶれ補正のみ', 'stabilize only'),
    'live_mode_screen': ('回正（屏幕）', '正面補正（画面）', 'rectify (screen)'),
    'live_mode_buttons': ('回正（屏幕 + 按键）', '正面補正（画面＋ボタン）', 'rectify (screen + buttons)'),
    'live_mode_cabinet': ('回正（整台机台）', '正面補正（筐体全体）', 'rectify (whole cabinet)'),
    'live_start': ('实时模式：{inp}（{w}×{h}，{fps} 帧/秒）\n  模式 {mode}，整体延迟 {d} 秒（声音和画面一样晚），识别用 {dev}\n  输出 {out}（按 Ctrl+C 停止）',
                   'リアルタイム：{inp}（{w}×{h}、{fps} fps）\n  モード {mode}、全体の遅延 {d} 秒（音声も同じだけ遅延）、認識 {dev}\n  出力 {out}（Ctrl+C で停止）',
                   'Live: {inp} ({w}×{h}, {fps} fps)\n  mode {mode}, overall delay {d} s (audio delayed the same), recognition on {dev}\n  output {out} (Ctrl+C to stop)'),
    'live_obs': ('OBS：来源里加“媒体源”，取消“本地文件”，输入 {out}，输入格式填 mpegts。声音已经在里面，不用再调同步。',
                 'OBS：ソースに「メディアソース」を追加し「ローカルファイル」を外して {out} を入力、フォーマットは mpegts。音声も含まれるので同期調整は不要です。',
                 'OBS: add a Media Source, untick "Local File", enter {out}, input format mpegts. Audio is included, no sync offset needed.'),
    'live_av': ('声音和画面在同一个缓冲里一起延迟、一起输出', '音声と映像は同じバッファで一緒に遅延・出力されます', 'Audio and video are delayed and sent out together from one buffer'),
    'live_status': ('已处理 {t} 秒，实际延迟 {d} 秒，处理速度 {p} 帧/秒（实时要 {need}），补过的地方 {ev} 处',
                    '{t} 秒処理、実際の遅延 {d} 秒、処理速度 {p} fps（必要 {need}）、補完箇所 {ev}',
                    '{t} s processed, actual delay {d} s, speed {p} fps (need {need}), {ev} patched spots'),
    'live_slow': ('处理速度跟不上实时：试试 --max-height 720、--mode stab，或用有显卡的电脑', '処理が追いつきません：--max-height 720、--mode stab、または GPU のある PC を試してください',
                  'Processing is slower than real time: try --max-height 720, --mode stab, or a machine with a GPU'),
    'live_stop': ('已停止', '停止しました', 'Stopped'),
    'live_done': ('结束：输出 {n} 帧（{t} 秒），处理速度 {p} 帧/秒，实际延迟中位 {d} 秒；补过的地方 {ev} 处，记录在 {path}',
                  '終了：{n} フレーム（{t} 秒）出力、処理速度 {p} fps、実際の遅延の中央値 {d} 秒；補完 {ev} 箇所（{path}）',
                  'Done: {n} frames ({t} s) out, {p} fps processing, median actual delay {d} s; {ev} patched spots, logged to {path}'),
    'live_audio_gap': ('有 {s} 秒声音没按时到，用静音补上了（画面和声音仍然对齐）；延迟设长一点可以避免', '{s} 秒分の音声が間に合わず無音で補いました（同期は保たれています）。遅延を長くすると防げます',
                       '{s} s of audio arrived late and was filled with silence (still in sync); a longer delay avoids this'),
    'live_ev_interp': ('这几帧识别不可靠，用前后帧补', '認識が不確かなフレームを前後から補完', 'unreliable frames, filled from neighbours'),
    'live_ev_hold': ('短暂找不到机台，保持上一帧的位置', '一時的に筐体を見失い、直前の位置を保持', 'cabinet briefly lost, last position held'),
    'live_ev_fallback': ('长时间找不到机台，淡出到原画面', '長く筐体を見失い、元の映像にフェード', 'cabinet lost for a while, faded to the original'),
    'live_ev_cam': ('背景太少，这几帧没量到相机运动', '背景が少なくカメラの動きを測れなかったフレーム', 'too little background to measure camera motion'),
    'lang_set': ('界面语言已改为：{x}', '表示言語を変更しました：{x}', 'Interface language set to: {x}'),
}


def t(key, **kw):
    v = S.get(key)
    if v is None:
        return key
    s = v[_IDX[get_lang()]]
    return s.format(**kw) if kw else s
