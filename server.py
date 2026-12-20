# -*- coding: utf-8 -*-
"""H3 对接服务：让 ClipForge、Go-Ai-Studio 用海螺 H3 出视频。只用 Python 自带的库，只听本机。

软件（Docker 容器）-> 这里 -> 显卡上的 ComfyUI（跑 H3）-> 这里 -> 软件
"""
import base64, hashlib, json, os, queue, random, re, subprocess, sys, threading, time, uuid
import urllib.error, urllib.parse, urllib.request
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get('H3_CONFIG', HERE / 'config.json'))
DATA = Path(os.environ.get('H3_DATA', HERE / 'data'))
TASKS, UPLOADS, PAIRS = DATA / 'tasks', DATA / 'uploads', DATA / 'pairs'
DEFAULTS = {
    'port': 8795,
    'backend': 'mock',                           # mock = 假片测试；comfyui = 真显卡
    'comfyui_url': 'http://127.0.0.1:16006',
    'gpu_yuan_per_hour': 0,                      # 填了就能算每段多少钱
    'steps': 8,
    'lora': '',                         # 指定加速文件名里的一段字；空着就找 ref2v_turbo，找不到就不加速，跑 20 步
    'voice': 'a clear, bright young female voice speaking standard Mandarin at a lively, natural pace',
    'mock_seconds': 5,
    'idle_remind_minutes': 15,
    'go_scene_first': False,                     # Go-Ai-Studio 里"探店参考图生成顺序"改成场景为主时，这里也改成 true
}
MAX_BODY = 200 * 1024 * 1024
ACTIVE = ('queued', 'running')


def config():
    try:
        return {**DEFAULTS, **json.loads(CONFIG.read_text(encoding='utf-8'))}
    except FileNotFoundError:
        return dict(DEFAULTS)


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex[:6]}.tmp')
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
    for n in range(20):                          # Windows 上有人正在读时，替换会短暂失败
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (n + 1))
    os.replace(tmp, path)


def log(msg):
    print(time.strftime('%H:%M:%S'), msg, flush=True)


def frames_for(seconds):
    n = round(min(15.0, max(4.0, float(seconds))) * 24)
    return min(362, n + (5 - n % 17) % 17)       # H3 要 17k+5 帧，最长 362 帧（15.1 秒）


def canvas(w, h):
    w, h = float(w or 9), float(h or 16)
    return (544, 960) if h > w * 1.1 else (960, 544) if w > h * 1.1 else (736, 736)


def image_ext(data):
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png'
    if data[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    raise ValueError('参考图不是 PNG、JPG 或 WebP')


# ---------------- 提示词：套成 H3 全参考模式的六段 ----------------
def split_dialogue(text):
    """取出「台词」，剩下的当画面描述。返回 (描述, [台词], 说话人在不在画面里)。"""
    lines = [x.strip() for x in re.findall(r'「([^」]+)」', text) if x.strip()]
    visible = '旁白只自然说' not in text and 'the voice-over says' not in text
    if not lines:
        m = re.search(r'says exactly once, “([^”]+)”', text)
        if m:
            lines = [m.group(1).strip()]
    body = re.sub(r'[。.\s]*(音频方向：|Audio direction:).*$', '', text, flags=re.S)
    body = re.sub(r'说[：:，]?「[^」]+」', '说出台词', body)               # 台词拿走后别剩半句"说，"
    for x in lines:
        body = re.sub(f'(场景：)?「?{re.escape(x)}」?[。.]?', '', body)     # 台词只留在 <d> 里，别让 H3 念两遍
        body = body.replace('场景：' + x[:60], '')                          # ClipForge 的场景说明只留前 60 个字
    if lines:
        body = re.sub(r'音效：[^。]*无人声[^。]*。', '', body)               # ClipForge 固定会写"无人声说话"，和台词打架
    return body.strip(), lines, visible


ZH_EN = sorted(json.loads((HERE / 'clipforge_中英对照.json').read_text(encoding='utf-8')).items(), key=lambda x: -len(x[0]))
# ClipForge 是带货软件，每镜固定塞这些话。12-20 实测：探店用上它们，H3 会凭空变出一袋商品和一双手
SELLING = ['手部演示动作自然连贯', '商品保持静置不动，仅光影流动与镜头移动，突出材质质感', '商品的外观、包装、颜色、logo 与文字必须保持完全不变，文字清晰不扭曲变形',
           '画面主体动态醒目、能量感强', '主体稳定醒目，画面收束聚焦', '背景里窗帘随气流轻轻晃动', '背景虚化处有人自然走过，不抢主体', '背景一盏灯的光斑有细微的明暗呼吸',
           '桌上一杯热饮冒着若有若无的热气', '窗外光线随云层缓慢变化', '背景绿植的叶片偶尔轻颤']
LABELS = {'运镜：': 'Camera: ', '画面动态：': 'Motion: ', '光线：': 'Lighting: ', '场景：': 'Scene: '}


def directions(body):
    """画面说明换成英文。12-20 实测：说明留着中文，H3 会把它当台词念出来，还打成字幕。返回 (英文说明, 剩下的中文说明)。"""
    for x in SELLING:
        body = re.sub(f'(画面动态：)?{re.escape(x)}[。；]?', '', body)
    for zh, en in ZH_EN:
        body = body.replace(zh, en)
    for zh, en in LABELS.items():
        body = body.replace(zh, en)
    en, zh = [], []
    for x in re.split(r'[。；;\n]+|(?<=[a-z])\.\s*', body):
        x = x.strip(' .，,、')
        if x:
            (zh if re.search(r'[\u4e00-\u9fff]', x) else en).append(x.replace('、', ', ').replace('，', ', '))
    return '. '.join(en) + ('.' if en else ''), '; '.join(zh)


def speaking_seconds(text):
    """把台词从容念完要几秒：一秒约 4.5 个字，前后留一点空。"""
    n = sum(len(re.sub(r'[\W_]', '', x)) for x in split_dialogue(text)[1])
    return n / 4.5 + 1 if n else 0


def h3_prompt(raw, roles, voice):
    body, lines, visible = split_dialogue(raw)
    visible = visible or 'host' in roles          # 这一镜有博主图，就让博主自己开口，不当旁白
    subj, keep, host = [], [], None
    for i, role in enumerate(roles, 1):
        if role == 'host':
            host = f'<Subject {i}>'
            subj.append(f'<Subject {i}> is the fictional presenter shown in <Picture {i}>, with exactly the same face, hairstyle, clothing and accessories.')
            keep.append(f'<Subject {i}> (appears in [Shot 1]): fully_preserved - identity, hairstyle, clothing and accessories.')
        else:
            subj.append(f'<Subject {i}> is the complete view shown in <Picture {i}>, exactly as photographed: the same layout, shapes, colors, lighting and any sign with its exact characters.')
            keep.append(f'<Subject {i}> (appears in [Shot 1]): fully_preserved - shapes, colors, layout, lighting and every written character on signs stay exactly the same.')
    names = ' and '.join(f'<Subject {i}>' for i in range(1, len(roles) + 1))
    speech = ''
    if lines:
        said = ' '.join(f'<d>[Chinese] {x if x[-1] in "。！？.!?" else x + "。"}</d>' for x in lines)
        if visible:
            speech = f'{host or "The visible person"} (S1) looks into the lens and says once, in {voice}, {said} The lips match every syllable, and the mouth closes after the line.'
        else:
            speech = f'An off-screen presenter (S1) says once, in {voice}, {said} Nobody visible in the shot speaks.'
    en, zh = directions(body)
    if zh:
        log(f'中文画面说明没送给 H3（送了会被念出来），请改用英文写：{zh}')
    only = 'The quoted Mandarin line is the only speech heard in the whole clip; no direction is read aloud. ' if lines else 'Nobody speaks. '
    # 12-20 实测：不写取景，博主会被怼成大头；只有一张图时让它照着原图的远近拍
    frame = ('The shot keeps the same framing and camera distance as <Picture 1> from the first frame to the last' +
             (': a waist-up medium shot with space above the head, and the camera never moves in to a close-up. ' if host else
              '. Everything in view comes from <Picture 1>, in the same place and the same amount, like an undisturbed still scene filmed by a phone. '
              'The foreground stays as open as in <Picture 1>, and the only motion is the slight natural movement of what is already there. ')) if len(roles) == 1 else ''
    shot = (f'{names} {"is" if len(roles) == 1 else "are"} clearly visible in the shot. {frame}{en} {speech} {only}'
            'The main subject keeps its shape and color for the whole shot; nothing melts, multiplies or changes. '
            'The picture is raw, clean camera footage straight from the phone; the only writing in view is what is already printed on objects in the reference images.')
    return ('subject_definitions:\n' + '\n'.join(subj) +
            f'\n\nsummary:\n[reference generation] One continuous realistic vlog shot that keeps {names} consistent with the reference images.' +
            '\n\nretention_analysis:\n' + '\n'.join(keep) +
            '\n\ndetailed_description:\nThe target video is realistic handheld smartphone footage with natural colors and soft natural lighting.\n[Shot 1] ' + re.sub(r'\s+', ' ', shot) +
            '\n\noverall_soundscape:\nNatural ambience and object sounds that fit the place, at a low level under the voice.' +
            '\n\nnon_diegetic_music:\nN/A')


# ---------------- 任务 ----------------
class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.tasks, self.wake = {}, queue.Queue()
        for p in sorted(TASKS.glob('*/task.json')):
            try:
                t = json.loads(p.read_text(encoding='utf-8'))
                self.tasks[t['id']] = t
            except Exception as e:
                log(f'任务文件坏了，跳过：{p} {e}')
        for t in self.ordered():
            if t['status'] in ACTIVE:
                self.wake.put(t['id'])

    def ordered(self):
        with self.lock:
            return sorted((dict(t) for t in self.tasks.values()), key=lambda t: t['created'])

    def dir(self, tid):
        return TASKS / tid

    def get(self, tid):
        with self.lock:
            return dict(self.tasks[tid]) if tid in self.tasks else None

    def update(self, tid, **kw):
        with self.changed:
            t = self.tasks[tid]
            t.update(kw)
            write_atomic(self.dir(tid) / 'task.json', json.dumps(t, ensure_ascii=False, indent=1))
            self.changed.notify_all()

    def add(self, source, images, roles, raw, seconds, w, h, seed=None):
        sums = [hashlib.sha256(i).hexdigest() for i in images]
        key = hashlib.sha256(json.dumps([source, raw, seconds, w, h, sums]).encode()).hexdigest()
        with self.lock:
            for t in self.tasks.values():        # 同一段还没出完又点了一次：还给原来那个，不重复出片
                if t['key'] == key and t['status'] in ACTIVE:
                    return t['id']
            tid = time.strftime('%m%d-%H%M%S-') + uuid.uuid4().hex[:4]
            refs = []
            for k, data in enumerate(images):
                name = f'ref{k + 1}{image_ext(data)}'
                write_atomic(self.dir(tid) / name, data)
                refs.append(name)
            cw, ch = canvas(w, h)
            n = frames_for(max(float(seconds), speaking_seconds(raw)))
            self.tasks[tid] = {
                'id': tid, 'key': key, 'source': source, 'status': 'queued', 'note': '排队中', 'created': time.time(),
                'refs': refs, 'roles': roles, 'asked_seconds': seconds, 'frames': n, 'clip_seconds': round(n / 24, 2),
                'width': cw, 'height': ch, 'seed': int(seed) if seed is not None and int(seed) >= 0 else random.randrange(1, 2 ** 31),
                'raw_prompt': raw, 'prompt': h3_prompt(raw, roles, config()['voice'])}
            self.update(tid)
        self.wake.put(tid)
        log(f'收到 {tid}（{source}，{round(n / 24, 1)} 秒，参考图 {len(refs)} 张）')
        return tid

    def wait(self, tid, seconds):
        end = time.time() + seconds
        with self.changed:
            while self.tasks[tid]['status'] in ACTIVE and time.time() < end:
                self.changed.wait(max(0.01, end - time.time()))
            return dict(self.tasks[tid])


class Fatal(Exception):
    """重试也没用的错"""


class Offline(Exception):
    """连不上显卡，等着"""


def ffmpeg(*args):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *map(str, args)],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode:
        raise Fatal('ffmpeg 出错：' + r.stderr[-400:])


def check_clip(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type:format=duration', '-of', 'json', str(path)],
                       capture_output=True, text=True)
    try:
        d = json.loads(r.stdout)
        dur = float(d['format']['duration'])
        kinds = [s['codec_type'] for s in d['streams']]
    except Exception:
        raise Fatal('拿回来的片子打不开')
    if 'video' not in kinds or dur < 1:
        raise Fatal('拿回来的片子不完整')
    return round(dur, 2), 'audio' in kinds


def run_mock(store, t, out):
    store.update(t['id'], note='假显卡在出测试片')
    time.sleep(config()['mock_seconds'])
    w, h, sec = t['width'], t['height'], t['frames'] / 24
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
          "drawtext=fontfile='C\\:/Windows/Fonts/msyh.ttc':text='测试片 不是 H3':fontsize=34:fontcolor=white:"
          "box=1:boxcolor=black@0.6:boxborderw=10:x=(w-tw)/2:y=40,fps=24,format=yuv420p")
    ffmpeg('-loop', 1, '-i', store.dir(t['id']) / t['refs'][0], '-f', 'lavfi', '-i', 'sine=frequency=330:sample_rate=48000',
           '-t', f'{sec:.4f}', '-vf', vf, '-af', 'volume=0.15', '-c:v', 'libx264', '-preset', 'veryfast', '-c:a', 'aac', out)


class Comfy:
    def __init__(self, url):
        self.url = url.rstrip('/')

    def call(self, path, data=None, headers=None, timeout=60, raw=False):
        req = urllib.request.Request(self.url + path, data=data, headers=headers or {})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode('utf-8', 'replace')[:600]
            if e.code in (502, 503, 504):
                raise Offline(f'显卡那边暂时没响应（{e.code}）')
            raise Fatal(f'显卡上的 ComfyUI 报错 {e.code}：{text}')
        except (urllib.error.URLError, OSError) as e:
            raise Offline(f'连不上显卡（{getattr(e, "reason", e)}）')
        if raw:
            return body
        try:
            return json.loads(body or b'{}')
        except ValueError:
            raise Offline('显卡那边返回的内容不对')

    def upload(self, path, name):
        b = uuid.uuid4().hex
        body = (f'--{b}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n'
                f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode() + Path(path).read_bytes() + f'\r\n--{b}--\r\n'.encode()

        def slowly():                             # 12-20 实测：一下子冲 2MB 过去，到云显卡的连接会被掐断
            for i in range(0, len(body), 16384):
                yield body[i:i + 16384]
                time.sleep(0.02)
        r = self.call('/upload/image', slowly(), {'Content-Type': f'multipart/form-data; boundary={b}', 'Content-Length': str(len(body))}, 180)
        return (r['subfolder'] + '/' if r.get('subfolder') else '') + r['name']

    def node(self, name):
        info = self.call('/object_info/' + name).get(name)
        if not info:
            raise Fatal(f'显卡上的 ComfyUI 没有 {name} 这个节点，版本太旧或镜像不对')
        return info

    def pick(self, node, field, *words):
        """按 words 的先后挑文件：前面的最合适，最后一个是兜底。"""
        v = self.node(node).get('input', {}).get('required', {}).get(field, [[]])
        names = v[0] if isinstance(v[0], list) else v[1].get('options', []) if len(v) > 1 and isinstance(v[1], dict) else []
        return next((f for w in words if w for f in names if w.lower() in f.lower()), None)

    def models(self):
        """挑要用的模型。一个镜像里常有十几个版本，原版太大，32G 显存装不下，所以先挑压缩过的。"""
        self.node('MiniMaxH3ReferenceToVideo')
        gpu = ' '.join(str(d.get('name', '')) for d in self.call('/system_stats').get('devices', []))
        small = ['minimax_h3_nvfp4_awq', 'minimax_h3_int8_convrot']       # 50 系和 PRO 6000 认 nvfp4，别的卡先用 int8
        if not re.search(r'RTX (PRO )?(50\d\d|[56]000)', gpu):
            small.reverse()
        return {'unet': self.pick('UNETLoader', 'unet_name', 'h3_ref2va_pruned_fp8_scaled', 'h3_ref2va_pruned_int8_convrot', 'h3_ref2va_pruned', 'h3_ref2va'),
                'clip': self.pick('CLIPLoader', 'clip_name', *small, 'minimax_h3'),
                'vae': self.pick('VAELoader', 'vae_name', 'h3_video_vae_fp16', 'h3_video_vae'),
                'avae': self.pick('VAELoader', 'vae_name', 'h3_audio_vae'),
                'lora': self.pick('LoraLoaderModelOnly', 'lora_name', config()['lora'], 'ref2v_turbo'), 'gpu': gpu}

    def graph(self, t, images):
        m = self.models()
        need = {'unet': '主模型 h3_ref2va', 'clip': '文字编码器 minimax_h3', 'vae': '画面解码器 h3_video_vae', 'avae': '声音解码器 h3_audio_vae'}
        miss = [n for k, n in need.items() if not m[k]]
        if miss:
            raise Fatal('显卡上缺模型文件：' + '、'.join(miss))
        model, steps = (['2', 0], config()['steps']) if m['lora'] else (['1', 0], 20)
        g = {
            '1': {'class_type': 'UNETLoader', 'inputs': {'unet_name': m['unet'], 'weight_dtype': 'default'}},
            '3': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': m['clip'], 'type': 'minimax', 'device': 'default'}},
            '4': {'class_type': 'VAELoader', 'inputs': {'vae_name': m['vae']}},
            '5': {'class_type': 'VAELoader', 'inputs': {'vae_name': m['avae']}},
            '9': {'class_type': 'RandomNoise', 'inputs': {'noise_seed': t['seed']}},
            '10': {'class_type': 'KSamplerSelect', 'inputs': {'sampler_name': 'res_multistep'}},
            '11': {'class_type': 'BasicScheduler', 'inputs': {'model': model, 'scheduler': 'simple', 'steps': steps, 'denoise': 1.0}},
            '12': {'class_type': 'BasicGuider', 'inputs': {'model': model, 'conditioning': ['8', 0]}},
            '13': {'class_type': 'SamplerCustomAdvanced', 'inputs': {'noise': ['9', 0], 'guider': ['12', 0], 'sampler': ['10', 0],
                                                                    'sigmas': ['11', 0], 'latent_image': ['8', 1]}},
            '14': {'class_type': 'VAEDecode', 'inputs': {'samples': ['13', 0], 'vae': ['4', 0]}},
            '15': {'class_type': 'VAEDecodeAudio', 'inputs': {'samples': ['13', 0], 'vae': ['5', 0]}},
            '16': {'class_type': 'CreateVideo', 'inputs': {'images': ['14', 0], 'audio': ['15', 0], 'fps': 24.0}},
            '17': {'class_type': 'SaveVideo', 'inputs': {'video': ['16', 0], 'filename_prefix': f'h3bridge/{t["id"]}', 'format': 'auto', 'codec': 'auto'}},
        }
        if m['lora']:
            g['2'] = {'class_type': 'LoraLoaderModelOnly', 'inputs': {'model': ['1', 0], 'lora_name': m['lora'], 'strength_model': 1.0}}
        ref = {}
        for k, name in enumerate(images):
            g[f'r{k}'] = {'class_type': 'LoadImage', 'inputs': {'image': name}}
            ref[f'ref_images.ref_image_{k}'] = [f'r{k}', 0]
        g['8'] = {'class_type': 'MiniMaxH3ReferenceToVideo', 'inputs': {
            'clip': ['3', 0], 'vae': ['4', 0], 'audio_vae': ['5', 0], 'prompt': t['prompt'],
            'width': t['width'], 'height': t['height'], 'length': t['frames'], 'ref_image_size': 'match', **ref}}
        return g


def run_comfy(store, t, out):
    tid, c = t['id'], Comfy(config()['comfyui_url'])
    if not t.get('remote_id'):
        store.update(tid, note='正在把图传到显卡')
        imgs = []
        for r in t['refs']:
            small = store.dir(tid) / f'small_{Path(r).stem}.jpg'
            if not small.exists():                # 出片才 544×960，原图传过去也用不上
                ffmpeg('-i', store.dir(tid) / r, '-vf', "scale='min(iw,1440)':'min(ih,1440)':force_original_aspect_ratio=decrease", '-frames:v', 1, '-q:v', 3, small)
            imgs.append(c.upload(small, f'h3bridge_{tid}_{small.name}'))
        r = c.call('/prompt', json.dumps({'prompt': c.graph(t, imgs)}).encode(), {'Content-Type': 'application/json'})
        if not r.get('prompt_id'):
            raise Fatal('显卡没接受这个任务')
        store.update(tid, remote_id=r['prompt_id'], submitted=time.time())
        t = store.get(tid)
    store.update(tid, note='H3 正在出片')
    rid, missing = t['remote_id'], 0
    while True:
        h = c.call('/history/' + rid).get(rid)
        if h and h.get('status', {}).get('status_str') == 'error':
            msgs = [m[1].get('exception_message', '') for m in h['status'].get('messages', []) if m and m[0] == 'execution_error']
            raise Fatal('H3 出片时报错：' + (msgs[0][:400] if msgs else '没给原因'))
        if h and h.get('outputs'):
            files = [f for o in h['outputs'].values() for k in ('images', 'videos', 'gifs') for f in o.get(k, [])
                     if str(f.get('filename', '')).lower().endswith(('.mp4', '.webm', '.mov'))]
            if not files:
                raise Fatal('H3 跑完了，但没有视频文件')
            store.update(tid, note='正在取回片子')
            q = urllib.parse.urlencode({k: files[0].get(k, '') for k in ('filename', 'subfolder', 'type')})
            write_atomic(out, c.call('/view?' + q, timeout=600, raw=True))
            return
        if not h:                                 # 显卡重启过的话，队列和历史里都没有它
            missing = 0 if rid in json.dumps(c.call('/queue')) else missing + 1
            if missing >= 3:
                n = t.get('resubmits', 0) + 1
                store.update(tid, remote_id=None, resubmits=n)
                if n > 2:
                    raise Fatal('显卡那边把任务弄丢了三次')
                raise Offline('显卡重启过，重新提交')
        time.sleep(3)


class Worker(threading.Thread):
    def __init__(self, store):
        super().__init__(daemon=True)
        self.store, self.last_busy, self.offline = store, time.time(), ''

    def run(self):
        while True:
            tid = self.store.wake.get()
            t = self.store.get(tid)
            if not t or t['status'] not in ACTIVE:
                continue
            self.store.update(tid, status='running', started=t.get('started') or time.time())
            while not self.attempt(tid):
                time.sleep(5)
            self.last_busy = time.time()

    def attempt(self, tid):
        """返回 True 表示这个任务有结果了，False 表示显卡没连上，过会儿再来。"""
        out, cfg = self.store.dir(tid) / 'out.mp4', config()
        self.last_busy = time.time()
        try:
            run = {'mock': run_mock, 'comfyui': run_comfy}.get(cfg['backend'])
            if not run:
                raise Fatal(f'配置里的 backend 写错了：{cfg["backend"]}')
            run(self.store, self.store.get(tid), out)
            dur, audio = check_clip(out)
            t = self.store.get(tid)
            used = round(time.time() - t.get('submitted', t['started']))
            cost = round(used / 3600 * float(cfg['gpu_yuan_per_hour']), 2) if cfg['backend'] == 'comfyui' else 0
            self.store.update(tid, status='success', note='好了', backend=cfg['backend'], finished=time.time(),
                              used_seconds=used, real_seconds=dur, has_audio=audio, cost_yuan=cost)
            self.offline = ''
            log(f'{tid} 好了：{dur} 秒片，用了 {used} 秒，{"有" if audio else "没有"}声音' + (f'，约 {cost} 元' if cost else ''))
            return True
        except Offline as e:
            if self.offline != str(e):
                log(f'{e}。任务留着，连上就继续。')
            self.offline = str(e)
            self.store.update(tid, note=f'{e}，等着')
            return False
        except Exception as e:
            msg = str(e) if isinstance(e, Fatal) else f'程序出错：{e!r}'
            self.store.update(tid, status='failed', note=msg, error=msg, finished=time.time())
            log(f'{tid} 失败：{msg}')
            return True


class Reminder(threading.Thread):
    def __init__(self, worker):
        super().__init__(daemon=True)
        self.w = worker

    def run(self):
        told = 0
        while True:
            time.sleep(30)
            cfg, idle = config(), (time.time() - self.w.last_busy) / 60
            if cfg['backend'] != 'comfyui' or idle < cfg['idle_remind_minutes'] or time.time() - told < 300:
                continue
            try:
                Comfy(cfg['comfyui_url']).call('/system_stats', timeout=5)
            except Exception:
                continue
            told = time.time()
            log('=' * 46)
            log(f'  显卡还开着，已经空闲 {idle:.0f} 分钟，在扣钱！')
            log('  不用了就去云显卡网站点关机。')
            log('=' * 46)


# ---------------- 网页和接口 ----------------
def host_file():
    return next((p for p in DATA.glob('host.*') if p.suffix in ('.png', '.jpg', '.webp')), None)


def fetch_image(ref):
    if isinstance(ref, str) and ref.startswith('data:'):
        return base64.b64decode(ref.split(',', 1)[1])
    raise ValueError('参考图要用图片内容传过来，不收网址')


def api_task(t, base):
    st = {'queued': 'queued', 'running': 'running', 'success': 'completed', 'failed': 'failed'}[t['status']]
    o = {'task_id': t['id'], 'id': t['id'], 'status': st, 'model': 'wangp/minimax-h3', 'message': t['note']}
    if t['status'] == 'success':
        o['video_url'] = f'{base}/files/{t["id"]}.mp4'
    if t['status'] == 'failed':
        o['error'] = t.get('error') or t['note']
    return o


def nodes_of(g, *names):
    return {k: n for k, n in g.items() if isinstance(n, dict) and n.get('class_type') in names}


def titled(g, title):
    return next((n['inputs'].get('value') for n in g.values() if isinstance(n, dict)
                 and n.get('_meta', {}).get('title') == title and 'value' in n.get('inputs', {})), None)


def image_type(path):
    return 'image/' + path.suffix[1:].replace('jpg', 'jpeg')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    store = None

    def log_message(self, *a):
        pass

    def reply(self, obj, code=200, ctype='application/json; charset=utf-8'):
        body = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if code >= 400:
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, ctype):
        size = path.stat().st_size
        a, b, code = 0, size - 1, 200
        m = re.match(r'bytes=(\d+)-(\d*)$', self.headers.get('Range') or '')
        if m and int(m[1]) < size:
            a, b, code = int(m[1]), min(int(m[2] or size - 1), size - 1), 206
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(b - a + 1))
        if code == 206:
            self.send_header('Content-Range', f'bytes {a}-{b}/{size}')
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(a)
            self.wfile.write(f.read(b - a + 1))

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > MAX_BODY:
            raise ValueError('内容太大')
        return self.rfile.read(n)

    def form_file(self):
        raw = b'Content-Type: ' + self.headers.get('Content-Type', '').encode() + b'\r\n\r\n' + self.body()
        files = [p.get_payload(decode=True) for p in BytesParser().parsebytes(raw).walk() if p.get_filename()]
        if not files:
            raise ValueError('没收到文件')
        return files[0]

    def handle_call(self, fn):
        try:
            fn()
        except ConnectionError:
            self.close_connection = True
        except (ValueError, KeyError, TypeError) as e:
            log(f'请求不对 {self.path[:80]}：{e}')
            self.reply({'error': str(e)}, 400)
        except Exception as e:
            log(f'出错 {self.path[:80]}：{e!r}')
            self.reply({'error': repr(e)}, 500)

    def do_GET(self):
        self.handle_call(self.get)

    def do_POST(self):
        origin = self.headers.get('Origin')       # 别的网页不许偷偷往这里提交
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
            self.handle_call(self.body)           # 先读完再拒绝，不然对方只看到断线
            return self.reply({'error': '不接受别的网页的请求'}, 403)
        self.handle_call(self.post)

    def get(self):
        u = urllib.parse.urlparse(self.path)
        p, s = u.path.rstrip('/') or '/', self.store
        if p == '/':
            return self.reply((HERE / 'page.html').read_bytes(), ctype='text/html; charset=utf-8')
        if p == '/api/status':
            return self.reply(self.status())
        if p == '/api/host-image':
            h = host_file()
            return self.send_file(h, image_type(h)) if h else self.reply({'error': '还没设'}, 404)
        m = re.fullmatch(r'/files/([\w-]+)\.mp4', p)
        if m:
            return self.send_clip(m[1])
        m = re.fullmatch(r'/api/v1/tasks/([\w-]+)', p)      # ClipForge：压着不马上回，免得它 15 分钟就判超时
        if m:
            if not s.get(m[1]):
                return self.reply({'error': '没有这个任务'}, 404)
            return self.reply(api_task(s.wait(m[1], 45), 'http://' + self.headers.get('Host', '127.0.0.1')))
        if p == '/api/v1/health':                           # ClipForge 的"测试连接"
            return self.reply({'status': 'ok'})
        if p in ('/v1/models', '/models'):
            return self.reply({'object': 'list', 'data': [{'id': 'wangp/minimax-h3', 'object': 'model'}]})
        # ---- 下面是装成 ComfyUI 给 Go-Ai-Studio 用的 ----
        if p == '/system_stats':
            return self.reply({'system': {'comfyui_version': 'h3-bridge', 'os': 'bridge'}, 'devices': []})
        if p == '/queue':
            act = s.ordered()
            return self.reply({k: [[0, t['id'], {}, {}, []] for t in act if t['status'] == st]
                               for k, st in (('queue_running', 'running'), ('queue_pending', 'queued'))})
        m = re.fullmatch(r'/history/([\w-]+)', p)
        if m:
            return self.reply(self.history(m[1]))
        if p == '/view':
            n = dict(urllib.parse.parse_qsl(u.query)).get('filename', '')
            if re.fullmatch(r'pair_\w+\.(png|jpg|webp)', n) and (PAIRS / n).exists():
                return self.send_file(PAIRS / n, image_type(PAIRS / n))
            m = re.fullmatch(r'([\w-]+)\.mp4', n)
            return self.send_clip(m[1] if m else '')
        self.reply({'error': '没有这个地址'}, 404)

    def send_clip(self, tid):
        t, f = self.store.get(tid), self.store.dir(tid) / 'out.mp4'
        if t and t['status'] == 'success' and f.exists():
            return self.send_file(f, 'video/mp4')
        self.reply({'error': '没有这个片子'}, 404)

    def history(self, tid):
        if tid.startswith('pair_'):
            f = next((PAIRS / (tid + e) for e in ('.png', '.jpg', '.webp') if (PAIRS / (tid + e)).exists()), None)
            if not f:
                return {}
            return {tid: {'status': {'status_str': 'success', 'completed': True},
                          'outputs': {'60': {'images': [{'filename': f.name, 'subfolder': '', 'type': 'output'}]}}}}
        t = self.store.get(tid)
        if not t or t['status'] in ACTIVE:
            return {}
        ok = t['status'] == 'success'             # 失败时给一个取不到的文件名，Go-Ai-Studio 才会报错，不然它会一直等
        name = f'{tid}.mp4' if ok else f'failed_{tid}.mp4'
        return {tid: {'status': {'status_str': 'success' if ok else 'error', 'completed': ok},
                      'outputs': {'75': {'images': [{'filename': name, 'subfolder': '', 'type': 'output'}]}}}}

    def post(self):
        p = urllib.parse.urlparse(self.path).path.rstrip('/')
        if p == '/api/v1/generate':
            return self.clipforge(json.loads(self.body()))
        if p == '/prompt':
            return self.comfy_prompt(json.loads(self.body())['prompt'])
        if p == '/upload/image':
            data = self.form_file()
            name = hashlib.sha256(data).hexdigest()[:24] + image_ext(data)
            write_atomic(UPLOADS / name, data)
            return self.reply({'name': name, 'subfolder': '', 'type': 'input'})
        if p == '/interrupt':
            return self.reply({})
        if p == '/api/host-image':
            data = self.form_file()
            ext = image_ext(data)
            for old in DATA.glob('host.*'):
                old.unlink()
            write_atomic(DATA / f'host{ext}', data)
            return self.reply({'ok': True})
        self.reply({'error': '没有这个地址'}, 404)

    def clipforge(self, b):
        if 'h3' not in str(b.get('model', '')).lower():
            raise ValueError('这里只出 H3。请在 ClipForge 里把默认生视频模型选成 "WanGP · MiniMax H3 Profile"')
        if not b.get('image_url'):
            raise ValueError('这一镜没有图。先给它传一张图再点转动态')
        raw = str(b.get('prompt') or '').strip()
        images, roles = [fetch_image(b['image_url'])], ['scene']
        marks = b.get('reference_roles') or []            # 探店版会说明哪张是博主图；原版 ClipForge 不带这一项
        for i, r in enumerate((b.get('reference_images') or [])[:7]):
            images.append(fetch_image(r))
            roles.append('host' if marks[i:i + 1] == ['host'] else 'scene')
        _, lines, visible = split_dialogue(raw)
        host = None if 'host' in roles else host_file() and host_file().read_bytes()
        if host and host == images[0]:
            roles[0] = 'host'
        elif host and lines and visible:
            images.append(host)
            roles.append('host')
        tid = self.store.add('ClipForge', images, roles, raw, b.get('duration') or 5, b.get('width'), b.get('height'), b.get('seed'))
        self.reply({'task_id': tid, 'id': tid, 'status': 'queued'})

    def uploaded(self, name):
        f = UPLOADS / os.path.basename(str(name))
        if not f.exists():
            raise ValueError(f'没收到图片 {name}')
        return f.read_bytes()

    def comfy_prompt(self, g):
        loads = {k: n['inputs'].get('image') for k, n in nodes_of(g, 'LoadImage').items()}
        if nodes_of(g, 'TextEncodeQwenImageEditPlus') and {'78', '120'} <= loads.keys():
            # 合图这一步不真合：记住博主图和场景图，把场景图加个记号还回去，出视频时两张都交给 H3
            host, scene = self.uploaded(loads['78']), self.uploaded(loads['120'])
            if config()['go_scene_first']:
                host, scene = scene, host
            pid = 'pair_' + uuid.uuid4().hex[:12]
            write_atomic(PAIRS / f'{pid}.host', host)
            write_atomic(PAIRS / f'{pid}.scene', scene)
            write_atomic(PAIRS / (pid + image_ext(scene)), scene + pid.encode())
            log(f'Go-Ai-Studio 要合图：记下博主图和场景图（{pid}），留给 H3')
            return self.reply({'prompt_id': pid, 'number': 0, 'node_errors': {}})
        if nodes_of(g, 'SaveVideo', 'VHS_VideoCombine') and len(loads) == 1 and titled(g, 'Prompt') is not None and titled(g, 'Length'):
            img = self.uploaded(next(iter(loads.values())))
            m = re.search(rb'pair_[0-9a-f]{12}$', img)
            k = m and m[0].decode()
            if k and (PAIRS / f'{k}.host').exists():
                images, roles = [(PAIRS / f'{k}.scene').read_bytes(), (PAIRS / f'{k}.host').read_bytes()], ['scene', 'host']
            else:
                images, roles = [img], ['scene']
            fps = float(titled(g, 'Frame Rate') or 25)
            seconds = round((float(titled(g, 'Length')) - 1) / fps - 1, 2)       # 它自己多加了 1 秒，减回来
            tid = self.store.add('Go-Ai-Studio', images, roles, str(titled(g, 'Prompt')).strip(), seconds, titled(g, 'Width'), titled(g, 'Height'))
            return self.reply({'prompt_id': tid, 'number': 0, 'node_errors': {}})
        names = sorted({str(n.get('class_type')) for n in g.values() if isinstance(n, dict)})
        raise ValueError('这份工作流不是探店的合图或出视频，H3 对接不支持：' + '、'.join(names)[:300])

    def status(self):
        cfg, gpu = config(), '假显卡（测试用，不是真的 H3）'
        if cfg['backend'] == 'comfyui':
            try:
                d = Comfy(cfg['comfyui_url']).call('/system_stats', timeout=3).get('devices') or [{}]
                gpu = '已连上：' + str(d[0].get('name', '显卡'))
            except Exception as e:
                gpu = f'没连上：{e}'
        keep = ('id', 'source', 'status', 'note', 'created', 'refs', 'clip_seconds', 'real_seconds', 'used_seconds',
                'has_audio', 'cost_yuan', 'backend', 'raw_prompt', 'prompt')
        ts = [{k: t.get(k) for k in keep} for t in self.store.ordered()][::-1][:60]
        return {'backend': cfg['backend'], 'gpu': gpu, 'host_image': bool(host_file()), 'tasks': ts}


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    for d in (TASKS, UPLOADS, PAIRS):
        d.mkdir(parents=True, exist_ok=True)
    if not CONFIG.exists():
        write_atomic(CONFIG, json.dumps(DEFAULTS, ensure_ascii=False, indent=2))
    cfg = config()
    ThreadingHTTPServer.allow_reuse_address = False          # Windows 上防止同时开两个
    ThreadingHTTPServer.daemon_threads = True
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', int(cfg['port'])), Handler)
    except OSError:
        sys.exit(f'{cfg["port"]} 端口被占了，多半是已经开着一个。')
    Handler.store = Store()
    w = Worker(Handler.store)
    w.start()
    Reminder(w).start()
    log(f'H3 对接服务开好了：http://127.0.0.1:{cfg["port"]}  后端：{cfg["backend"]}')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
