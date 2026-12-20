# -*- coding: utf-8 -*-
"""测试用的假显卡：装成一台跑着 H3 的 ComfyUI。用法：py -3.11 fake_comfy.py 端口 每段几秒 [error|broken]"""
import json, re, subprocess, sys, tempfile, threading, time, urllib.parse, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT, SEC, MODE = int(sys.argv[1]), float(sys.argv[2]), (sys.argv[3] if len(sys.argv) > 3 else '')
T, jobs, graphs = Path(tempfile.mkdtemp()), {}, []
INFO = {
    'UNETLoader': ('unet_name', ['MiniMax/minimax_h3_fl2va_bf16.safetensors', 'MiniMax/minimax_h3_ref2va_bf16.safetensors', 'MiniMax/minimax_h3_ref2va_pruned_bf16.safetensors',
                                 'MiniMax/minimax_h3_ref2va_pruned_fp8_scaled.safetensors']),
    'CLIPLoader': ('clip_name', ['MiniMax/qwen3vl_32b_minimax_h3_bf16.safetensors', 'MiniMax/qwen3vl_32b_minimax_h3_int8_convrot.safetensors',
                                 'MiniMax/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors']),
    'VAELoader': ('vae_name', ['minimax_h3_video_vae_int8_convrot.safetensors', 'minimax_h3_audio_vae_fp32.safetensors']),
    'LoraLoaderModelOnly': ('lora_name', ['minimax_h3_ref2v_turbo_8step.safetensors']),
    'MiniMaxH3ReferenceToVideo': ('prompt', ['STRING']),
}


def work(i, g):
    time.sleep(SEC)
    n, f = g['8']['inputs'], T / f'{i}.mp4'
    d = n['length'] / 24
    if MODE == 'broken':
        f.write_bytes(b'not a video')
    elif MODE != 'error':
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f"testsrc=s={n['width']}x{n['height']}:r=24:d={d}",
                        '-f', 'lavfi', '-i', f'sine=d={d}', '-pix_fmt', 'yuv420p', '-shortest', str(f)])
    jobs[i] = 'done'


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def j(self, o, c=200):
        b = o if isinstance(o, bytes) else json.dumps(o).encode()
        self.send_response(c)
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p, last = u.path, u.path.split('/')[-1]
        if p == '/system_stats':
            return self.j({'devices': [{'name': 'FAKE RTX 5090'}]})
        if p == '/graphs':
            return self.j(graphs)
        if p.startswith('/object_info/'):
            return self.j({last: {'input': {'required': {INFO[last][0]: [INFO[last][1]]}}}} if last in INFO else {})
        if p == '/queue':
            return self.j({'queue_running': [[0, i] for i, s in jobs.items() if s == 'run'], 'queue_pending': []})
        if p.startswith('/history/'):
            if jobs.get(last) != 'done':
                return self.j({})
            if MODE == 'error':
                return self.j({last: {'status': {'status_str': 'error', 'messages': [['execution_error', {'exception_message': 'CUDA out of memory'}]]}, 'outputs': {}}})
            return self.j({last: {'status': {'status_str': 'success'}, 'outputs': {'17': {'images': [{'filename': f'{last}.mp4', 'subfolder': '', 'type': 'output'}]}}}})
        if p == '/view':
            return self.j((T / dict(urllib.parse.parse_qsl(u.query))['filename']).read_bytes())
        self.j({}, 404)

    def do_POST(self):
        b = self.rfile.read(int(self.headers['Content-Length']))
        if self.path == '/upload/image':
            return self.j({'name': re.search(rb'name="image"; filename="([^"]+)"', b)[1].decode(), 'subfolder': '', 'type': 'input'})
        g, i = json.loads(b)['prompt'], str(uuid.uuid4())
        jobs[i] = 'run'
        graphs.append(g)
        threading.Thread(target=work, args=(i, g), daemon=True).start()
        self.j({'prompt_id': i})


ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
