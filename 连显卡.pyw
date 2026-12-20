# -*- coding: utf-8 -*-
"""连云显卡的小窗口：复制密码 → 点按钮。密码只留在这个窗口的内存里，不存盘，关窗就没了。"""
import json, os, re, subprocess, sys, tempfile, threading, time, tkinter as tk, urllib.request
from tkinter import messagebox
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAVE, CONFIG = HERE / 'gpu.json', HERE / 'config.json'
LOG = HERE / 'data' / '连显卡.log'
SSH = next((p for p in (r'C:\Program Files\Git\usr\bin\ssh.exe', r'C:\Windows\System32\OpenSSH\ssh.exe') if os.path.exists(p)), 'ssh')
LAST = Path(tempfile.gettempdir()) / 'h3_ssh_last.log'          # 最近一次连接的过程，里面没有密码
URL = 'http://127.0.0.1:16006/system_stats'
LOGIN = re.compile(r'ssh\s+-p\s*(\d+)\s+([\w.-]+)@([\w.-]+)')


def note(text):
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open('a', encoding='utf-8') as f:
        f.write(time.strftime('%m-%d %H:%M:%S ') + text + '\n')


def read(p):
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return {}


def alive():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(URL, timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def start_ssh(to, pw):
    ask = Path(tempfile.gettempdir()) / 'h3_askpass.sh'
    ask.write_bytes(b'#!/bin/sh\nprintf \'%s\\n\' "$H3_PW"\n')          # 只从内存里的变量取密码，文件里没有密码
    env = {**os.environ, 'H3_PW': pw, 'SSH_ASKPASS': ask.as_posix(), 'SSH_ASKPASS_REQUIRE': 'force', 'DISPLAY': 'h3'}
    return subprocess.Popen(
        [SSH, '-N', '-v', '-o', 'IPQoS=none', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'PubkeyAuthentication=no', '-o', 'NumberOfPasswordPrompts=1',
         '-o', 'ConnectTimeout=20', '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=20', '-o', 'ServerAliveCountMax=3',
         '-L', f'127.0.0.1:16006:127.0.0.1:{to.get("remote", 6006)}', '-p', str(to['port']), f'{to["user"]}@{to["host"]}'],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=open(LAST, 'wb'), creationflags=subprocess.CREATE_NO_WINDOW)


class App:
    def __init__(self, root):
        self.root, self.proc, self.run_id, self.to = root, None, 0, read(SAVE)
        root.title('连显卡')
        root.geometry('560x330')
        root.attributes('-topmost', True)
        f = ('Microsoft YaHei', 13)
        tk.Label(root, text='1. 在 AutoDL 网页上点 SSH，复制"SSH密码"（不是登录密码）\n2. 回来点下面的按钮，不用粘贴', font=f, justify='left').pack(pady=(18, 10))
        self.btn = tk.Button(root, text='密码复制好了，连接', font=('Microsoft YaHei', 16, 'bold'), bg='#2563eb', fg='white',
                             padx=24, pady=10, command=self.click)
        self.btn.pack()
        self.msg = tk.Label(root, font=('Microsoft YaHei', 14, 'bold'), wraplength=520)
        self.msg.pack(pady=16)
        self.where = tk.Label(root, font=('Microsoft YaHei', 10), fg='#666')
        self.where.pack()
        tk.Label(root, text='换了新机器：先复制"SSH指令"点一次按钮，再复制"SSH密码"点一次。', font=('Microsoft YaHei', 10), fg='#666').pack()
        self.show('等你复制密码', '#444')
        root.protocol('WM_DELETE_WINDOW', self.close)

    def show(self, text, color):
        self.msg.config(text=text, fg=color)
        self.where.config(text=f'要连的机器：{self.to["host"]}:{self.to["port"]}' if self.to else '还没有机器')

    def later(self, rid, text, color):
        self.root.after(0, lambda: rid == self.run_id and self.show(text, color))

    def click(self):
        try:
            clip = self.root.clipboard_get().strip()
        except tk.TclError:
            clip = ''
        m = LOGIN.search(clip)
        if m:
            self.to = {'user': m[2], 'host': m[3], 'port': int(m[1]), 'remote': 6006}
            SAVE.write_text(json.dumps(self.to), encoding='utf-8')
            return self.show('登录指令记下了。再去复制"SSH密码"，然后点按钮', '#2563eb')
        if not self.to:
            return self.show('先复制"SSH指令"，再点按钮', '#c2410c')
        if not clip or len(clip) > 64 or re.search(r'\s', clip):
            return self.show('复制的不像密码，回网页再点一次复制图标', '#c2410c')
        cfg = read(CONFIG)
        cfg.update(backend='comfyui', comfyui_url='http://127.0.0.1:16006')
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
        self.stop()
        self.run_id += 1
        self.show('正在连……', '#2563eb')
        threading.Thread(target=self.keep, args=(self.run_id, dict(self.to), clip), daemon=True).start()

    def keep(self, rid, to, pw):
        ever = False
        while rid == self.run_id:
            p = self.proc = start_ssh(to, pw)
            note(f'开始连 {to["host"]}:{to["port"]}')
            t = time.time()
            while p.poll() is None and rid == self.run_id:
                if alive():
                    if not ever:
                        note('连上了')
                        self.root.after(4000, lambda: rid == self.run_id and self.root.iconify())     # 缩到任务栏，不挡着人
                    ever = True
                    self.later(rid, '✅ 连上了。窗口会自己缩到任务栏，别关它', '#15803d')
                elif time.time() - t > 25:
                    self.later(rid, '线接上了，显卡上的 H3 还没启动好，再等等' if not ever else '显卡暂时没回应，等着', '#c2410c')
                time.sleep(3)
            if rid != self.run_id:
                p.kill()
                return
            err = LAST.read_text(encoding='utf-8', errors='replace')
            said = [x for x in err.splitlines() if x.strip() and not x.startswith(('debug', '**'))]
            note(f'断了，连了 {time.time() - t:.0f} 秒，退出码 {p.returncode}：' + ' | '.join(said[-3:]) + ' || ' + ' | '.join(err.splitlines()[-6:]))
            if 'Permission denied' in err:
                return self.later(rid, '密码不对。回网页重新复制"SSH密码"，再点按钮', '#b91c1c')
            if 'Address already in use' in err or 'cannot listen' in err:
                return self.later(rid, '已经有一个窗口在连了，先关掉那个，再点按钮', '#b91c1c')
            if not ever and time.time() - t < 40:
                return self.later(rid, '连不上：' + (said or ['没给原因'])[-1][:120], '#b91c1c')
            self.later(rid, '断开了，正在自动重连……没做完的任务都留着', '#c2410c')
            time.sleep(5)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    def close(self):
        if self.proc and self.proc.poll() is None and not messagebox.askyesno('连显卡', '关了就和显卡断开了，确定关吗？', parent=self.root):
            return
        note('窗口关了')
        self.run_id += 1
        self.stop()
        self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    App(root)
    root.mainloop()
