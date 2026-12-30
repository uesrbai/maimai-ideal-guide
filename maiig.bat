@echo off
rem maiig 一键启动（Windows）/ ワンクリック起動 / one-click launcher: 先检查缺什么，一次问完，同意后装好，再选终端界面或网页界面。
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

rem ---- 语言 / 言語 / language: MAIIG_LANG，否则跟 Windows 显示语言
set "L="
if defined MAIIG_LANG set "L=%MAIIG_LANG:~0,2%"
if not defined L for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "(Get-UICulture).TwoLetterISOLanguageName" 2^>nul`) do set "L=%%a"
if /i not "!L!"=="ja" if /i not "!L!"=="en" set "L=zh"
if /i "!L!"=="ja" (
  set "M_NOPY=✗ Python 3.10 以上が見つかりません"
  set "M_GETPY=  https://www.python.org/downloads/ から Python 3.12 を入れてください（Add python.exe to PATH にチェック）。その後もう一度ダブルクリック"
  set "M_NEED=次のものをインストールします（質問は一度だけ、終わったらそのまま起動）："
  set "M_PY=  · [必須] Python 3.12：maiig の実行に必要"
  set "M_FF=  · [必須] ffmpeg：動画の読み書きに必要"
  set "M_MAIIG=  · [必須] maiig 本体と依存パッケージ：約 150 MB、%USERPROFILE%\.maiig\venv に入れます（システムには影響しません）"
  set "M_THEN=     その後 pip で maiig をインストール"
  set "M_ASK=今インストールしますか？[Y/n] "
  set "M_REOPEN=  Python を入れたら、このウィンドウを閉じて maiig.bat をもう一度ダブルクリックしてください"
) else if /i "!L!"=="en" (
  set "M_NOPY=✗ Python 3.10 or newer not found"
  set "M_GETPY=  Install Python 3.12 from https://www.python.org/downloads/ (tick Add python.exe to PATH), then double-click this file again"
  set "M_NEED=These need to be installed (one question, then it starts):"
  set "M_PY=  · [required] Python 3.12: needed to run maiig"
  set "M_FF=  · [required] ffmpeg: needed to read and write video"
  set "M_MAIIG=  · [required] maiig and its dependencies: about 150 MB in %USERPROFILE%\.maiig\venv (system untouched)"
  set "M_THEN=     then pip installs maiig"
  set "M_ASK=Install now? [Y/n] "
  set "M_REOPEN=  After Python is installed, close this window and double-click maiig.bat again"
) else (
  set "M_NOPY=✗ 没找到 Python 3.10 或更新的版本"
  set "M_GETPY=  请从 https://www.python.org/downloads/ 安装 Python 3.12（安装时勾选 Add python.exe to PATH），再双击本文件"
  set "M_NEED=需要安装下面这些（一次问完，装好后直接启动）："
  set "M_PY=  · [必需] Python 3.12：运行 maiig 要用"
  set "M_FF=  · [必需] ffmpeg：读写视频要用"
  set "M_MAIIG=  · [必需] maiig 本体和依赖：约 150 MB，装在 %USERPROFILE%\.maiig\venv（不影响系统）"
  set "M_THEN=     然后 pip 安装 maiig"
  set "M_ASK=要现在安装吗？[Y/n] "
  set "M_REOPEN=  Python 装好后请关掉这个窗口，重新双击 maiig.bat"
)

set "PYEXE="
set "PYARG="
set "EXTRA="
where py >nul 2>nul && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && (set "PYEXE=py" & set "PYARG=-3")
if not defined PYEXE (
  where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PYEXE goto :launch

rem ---- 没有 Python：把要装的东西一次列出来，只问一次
where winget >nul 2>nul
if errorlevel 1 (
  echo !M_NOPY!
  echo !M_GETPY!
  pause
  exit /b 1
)
set "NEEDFF="
where ffmpeg >nul 2>nul || set "NEEDFF=1"
echo !M_NEED!
echo !M_PY!
if defined NEEDFF echo !M_FF!
echo !M_MAIIG!
echo      winget install Python.Python.3.12
if defined NEEDFF echo      winget install Gyan.FFmpeg
echo !M_THEN!
set "A=y"
set /p "A=!M_ASK!"
if /i "!A!"=="n" exit /b 1
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if defined NEEDFF winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
set "EXTRA=--required"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  goto :launch
)
echo !M_REOPEN!
pause
exit /b 1

:launch
"%PYEXE%" %PYARG% launcher\maiig_setup.py %EXTRA% %*
echo.
pause
