"""maimai-ideal-guide：舞萌DX录像防抖与正视角还原。命令行入口见 cli.py（安装后的命令是 maiig）。"""
__version__ = '0.1.0'
REPO_URL = 'https://github.com/uesrbai/maimai-ideal-guide'
# 数据包直传：维护者部署 contrib_server 后把地址（和可选的上传口令）写在这里，随更新发给所有用户；空 = 只能走 GitHub Issue
CONTRIB_URL = ''
CONTRIB_KEY = ''
# 写进成品视频元数据（不出现在画面上）
META = ['-metadata', f'comment=maimai-ideal-guide {__version__} | {REPO_URL}', '-metadata', 'encoder_tool=maiig']
