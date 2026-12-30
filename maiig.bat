@echo off
rem maiig 一键启动（Windows）：双击即可。检查 Python / ffmpeg / maiig，缺什么先问你，确认后再装，然后打开界面。
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "PYEXE="
set "PYARG="
where py >nul 2>nul && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && (set "PYEXE=py" & set "PYARG=-3")
if not defined PYEXE (
  where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PYEXE goto :run

echo ✗ 没找到 Python 3.10 或更新的版本
where winget >nul 2>nul
if errorlevel 1 (
  echo   请从 https://www.python.org/downloads/ 安装 Python 3.12（安装时勾选 Add python.exe to PATH），再双击本文件
  pause
  exit /b 1
)
set "A=y"
set /p "A=  要现在安装 Python 3.12 吗？将执行：winget install -e --id Python.Python.3.12 [Y/n] "
if /i "!A!"=="n" exit /b 1
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  goto :run
)
echo   Python 装好后请关掉这个窗口，重新双击 maiig.bat
pause
exit /b 1

:run
"%PYEXE%" %PYARG% launcher\maiig_setup.py %*
echo.
pause
