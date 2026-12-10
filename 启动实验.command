#!/bin/zsh
# 双击即可运行；也可以拖到终端里执行。传入的参数会原样交给 main.py
cd "$(dirname "$0")" || exit 1

PYAPP="/Applications/PsychoPy.app"
if [ ! -x "$PYAPP/Contents/MacOS/python" ]; then
  echo "没找到 PsychoPy.app，请先安装 PsychoPy（放到“应用程序”里）。"
  read -r "?按回车关闭"
  exit 1
fi

export PYTHONPATH="$PYAPP/Contents/Resources/lib/python3.11"
exec "$PYAPP/Contents/MacOS/python" main.py "$@"
