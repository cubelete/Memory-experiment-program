@echo off
chcp 65001 >nul
rem ============================================================
rem Windows 版启动器：双击运行；传给本文件的参数原样交给 main.py
rem 需要先在这台电脑上安装 PsychoPy（Windows 版，自带 python.exe）
rem 下载：https://www.psychopy.org/download.html
rem ============================================================
setlocal
cd /d "%~dp0"

rem ---- 自动查找 PsychoPy 自带的 python.exe ----
rem 如果自动找不到（比如装到了 D 盘），用记事本在下面补一行，把路径改成你的：
rem   if exist "D:\PsychoPy\python.exe" set "PSYCHO_PY=D:\PsychoPy\python.exe"
set "PSYCHO_PY="
if exist "%ProgramFiles%\PsychoPy\python.exe" set "PSYCHO_PY=%ProgramFiles%\PsychoPy\python.exe"
if not defined PSYCHO_PY if exist "%ProgramFiles%\PsychoPy3\python.exe" set "PSYCHO_PY=%ProgramFiles%\PsychoPy3\python.exe"
if not defined PSYCHO_PY if exist "%ProgramFiles(x86)%\PsychoPy\python.exe" set "PSYCHO_PY=%ProgramFiles(x86)%\PsychoPy\python.exe"
if not defined PSYCHO_PY if exist "%ProgramFiles(x86)%\PsychoPy3\python.exe" set "PSYCHO_PY=%ProgramFiles(x86)%\PsychoPy3\python.exe"
if not defined PSYCHO_PY if exist "%LOCALAPPDATA%\Programs\PsychoPy\python.exe" set "PSYCHO_PY=%LOCALAPPDATA%\Programs\PsychoPy\python.exe"
if not defined PSYCHO_PY if exist "%LOCALAPPDATA%\PsychoPy\python.exe" set "PSYCHO_PY=%LOCALAPPDATA%\PsychoPy\python.exe"

if not defined PSYCHO_PY (
  echo 没找到 PsychoPy 自带的 python.exe。
  echo 请先安装 PsychoPy 的 Windows 版：https://www.psychopy.org/download.html
  echo 装好后重新双击本文件；若装到了非默认目录，请用记事本打开本文件，
  echo 在 set PSYCHO_PY 那几行后面补一行指向你的 python.exe（文件里有示例）。
  echo.
  pause
  exit /b 1
)

echo 使用 PsychoPy：%PSYCHO_PY%
"%PSYCHO_PY%" main.py %*
if errorlevel 1 (
  echo.
  echo 程序异常结束，请把上面的报错信息截图。
  pause
)
endlocal
