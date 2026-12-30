@echo off
rem maiig 一键启动（Windows）：双击即可。先检查缺什么，一次问完，同意后装好，然后选择打开终端界面还是网页界面。
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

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
  echo ✗ 没找到 Python 3.10 或更新的版本
  echo   请从 https://www.python.org/downloads/ 安装 Python 3.12（安装时勾选 Add python.exe to PATH），再双击本文件
  pause
  exit /b 1
)
set "NEEDFF="
where ffmpeg >nul 2>nul || set "NEEDFF=1"
echo 需要安装下面这些（一次问完，装好后直接启动）：
echo   · [必需] Python 3.12：运行 maiig 要用
if defined NEEDFF echo   · [必需] ffmpeg：读写视频要用
echo   · [必需] maiig 本体和依赖：约 150 MB，装在 %USERPROFILE%\.maiig\venv（不影响系统）
echo      winget install Python.Python.3.12
if defined NEEDFF echo      winget install Gyan.FFmpeg
echo      然后 pip 安装 maiig
set "A=y"
set /p "A=要现在安装吗？[Y/n] "
if /i "!A!"=="n" exit /b 1
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if defined NEEDFF winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
set "EXTRA=--required"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  goto :launch
)
echo   Python 装好后请关掉这个窗口，重新双击 maiig.bat
pause
exit /b 1

:launch
"%PYEXE%" %PYARG% launcher\maiig_setup.py %EXTRA% %*
echo.
pause
