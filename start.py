# -*- coding: utf-8 -*-
"""启动.bat 调用这个：查要装的东西 → 打开两个软件 → 开对接服务。"""
import shutil, subprocess, sys, threading, webbrowser
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
HERE = Path(__file__).resolve().parent


def ran(*args, **kw):
    return subprocess.run(args, cwd=HERE, **kw).returncode == 0


if not shutil.which('ffmpeg'):
    sys.exit('没装 FFmpeg，看 README 的"先装这些"。')
if not shutil.which('docker') or not ran('docker', 'info', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
    sys.exit('Docker Desktop 没开，先打开它，等它就绪再来。')
print('正在打开两个软件。第一次要下载和构建，会比较久，别关窗口。', flush=True)
if not ran('docker', 'compose', 'up', '-d'):
    sys.exit('两个软件没起来，看上面的报错。')

import server                                        # 放在检查后面，缺东西时先说人话
if '--no-browser' not in sys.argv:
    threading.Timer(2, webbrowser.open, [f'http://127.0.0.1:{server.config()["port"]}']).start()
server.main()
