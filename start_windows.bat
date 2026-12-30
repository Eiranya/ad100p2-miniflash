@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
set "VENV_PY=.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
  echo [AD100P2] 首次运行：创建本地 Python 虚拟环境...
  where py >nul 2>nul
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
  if errorlevel 1 goto :fail
)

"%VENV_PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 (
  echo [AD100P2] 需要 Python 3.9 或更高版本，请先安装 64 位 Python 3.9+。
  goto :fail
)

"%VENV_PY%" -c "import capstone, unicorn, hid" >nul 2>nul
if errorlevel 1 (
  echo [AD100P2] 安装依赖（capstone / unicorn / hidapi）...
  "%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto :fail
)

echo [AD100P2] 启动本地服务并打开浏览器...
"%VENV_PY%" server.py --port 18781 --open
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo [AD100P2] 启动失败。请确认已安装 64 位 Python 3.9+，并且能访问 PyPI。
echo 如需手动启动，在项目目录执行：
echo   py -3 -m venv .venv
echo   .venv\Scripts\python -m pip install -r requirements.txt
echo   .venv\Scripts\python server.py --port 18781 --open
pause
exit /b 1
