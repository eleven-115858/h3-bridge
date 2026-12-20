# -*- coding: utf-8 -*-
"""装探店版：下载 ClipForge 原版源码 → 打上 tandian.patch → 用 Docker 构建 → 开起来。用法：py -3 build.py"""
import shutil, subprocess, sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
HERE = Path(__file__).resolve().parent
SRC = HERE / 'clipforge-src'
TAG = 'v0.13.0'


def run(*cmd, **kw):
    if subprocess.run([str(c) for c in cmd], **kw).returncode:
        sys.exit('这一步没成功：' + ' '.join(map(str, cmd)))


for tool in ('git', 'docker'):
    if not shutil.which(tool):
        sys.exit(f'还没装 {tool}，先装好再来')
if SRC.exists():
    sys.exit(f'已经有 {SRC} 了。要重新装，先把它改名或删掉')
print('1/3 下载原版源码')
run('git', '-c', 'core.autocrlf=false', 'clone', '--depth', 1, '--branch', TAG, 'https://github.com/xixihhhh/clipforge.git', SRC)
run('git', 'apply', '--whitespace=nowarn', HERE / 'tandian.patch', cwd=SRC)
print('2/3 构建，第一次要下载不少东西，大约几分钟到十几分钟')
run('docker', 'build', '-t', 'clipforge-tandian:latest', '.', cwd=SRC)
print('3/3 开起来')
subprocess.run(['docker', 'rm', '-f', 'clipforge-tandian'], capture_output=True)     # 只删旧容器，项目存在 tandian-data 里，不受影响
run('docker', 'run', '-d', '--name', 'clipforge-tandian', '--restart', 'unless-stopped', '-p', '127.0.0.1:3301:3000', '-v', 'tandian-data:/data', 'clipforge-tandian:latest')
print('好了，打开 http://127.0.0.1:3301')
