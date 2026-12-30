#!/bin/bash
set -euo pipefail

# 独立启动：所有依赖与虚拟环境都在本项目内，不引用父目录。
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

if [ ! -x ".venv/bin/python" ]; then
  echo "[AD100P2] 首次运行：创建本地 Python 虚拟环境..."
  python3 -m venv .venv || {
    echo "[AD100P2] 创建虚拟环境失败：请安装 Python 3.9+ 后重试。"
    exit 1
  }
fi

if ! .venv/bin/python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1; then
  echo "[AD100P2] 需要 Python 3.9 或更高版本。"
  exit 1
fi

if ! .venv/bin/python -c "import capstone, unicorn, hid" >/dev/null 2>&1; then
  echo "[AD100P2] 安装依赖（capstone / unicorn / hidapi）..."
  .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt || {
    echo "[AD100P2] 依赖安装失败：请确认可访问 PyPI，或手动在项目目录执行："
    echo "  .venv/bin/python -m pip install -r requirements.txt"
    exit 1
  }
fi

echo "[AD100P2] 启动本地服务并打开浏览器..."
exec .venv/bin/python server.py --port 18781 --open
