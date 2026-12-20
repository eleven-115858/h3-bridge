# -*- coding: utf-8 -*-
"""对接服务的自测：用临时文件夹、临时端口、假显卡，不碰正在用的数据。用法：py -3.11 自测.py"""
import base64, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
HERE = Path(__file__).resolve().parent
T = Path(tempfile.mkdtemp())
PORT, GPU = 18795, 18796
GO = Path(os.environ.get('GO_AI_STUDIO_DIR', HERE.parent.parent / 'Go-Ai-Studio')) / 'workflows'     # 没有就跳过 Go 那几项


def picture(src):
    return subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', src, '-frames:v', '1', '-f', 'image2pipe', '-c:v', 'png', '-'], capture_output=True, check=True).stdout


store, host = picture('testsrc2=s=720x1280'), picture('smptebars=s=720x1280')
procs, bad = {}, 0


def cfg(**kw):
    (T / 'config.json').write_text(json.dumps({'port': PORT, 'comfyui_url': f'http://127.0.0.1:{GPU}', 'mock_seconds': 0.5, 'gpu_yuan_per_hour': 3, **kw}), encoding='utf-8')


def start(name, *args):
    env = {**os.environ, 'H3_CONFIG': str(T / 'config.json'), 'H3_DATA': str(T / 'data')}
    procs[name] = subprocess.Popen([sys.executable, *map(str, args)], env=env, stdout=open(T / f'{name}.log', 'a', encoding='utf-8'), stderr=subprocess.STDOUT)
    port = PORT if name == 'server' else GPU
    for _ in range(100):
        try:
            return urllib.request.urlopen(f'http://127.0.0.1:{port}/system_stats', timeout=1).read()
        except OSError:
            time.sleep(0.1)
    raise SystemExit(f'{name} 没起来：' + (T / f'{name}.log').read_text(encoding='utf-8'))


def stop(name):
    procs[name].kill()
    procs[name].wait()


def call(path, data=None, headers=None, raw=False):
    body = data if isinstance(data, bytes) or data is None else json.dumps(data).encode()
    try:
        r = urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', data=body, headers=headers or {}), timeout=70)
        b = r.read()
        return b if raw else json.loads(b)
    except urllib.error.HTTPError as e:
        return {'code': e.code, **json.loads(e.read())}


def up(data):
    b = 'xx1'
    return call('/upload/image', f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="a.png"\r\n\r\n'.encode() + data + f'\r\n--{b}--\r\n'.encode(), {'Content-Type': f'multipart/form-data; boundary={b}'})


def ok(name, cond, extra=''):
    global bad
    bad += not cond
    print('通过' if cond else '★没过', name, extra if not cond else '')


def task(tid, until=('completed', 'failed')):
    for _ in range(5):
        r = call(f'/api/v1/tasks/{tid}')
        if r['status'] in until:
            return r
    return r


def note(tid, word, secs=20):
    for _ in range(int(secs * 5)):
        n = next(t['note'] for t in call('/api/status')['tasks'] if t['id'] == tid)
        if word in n:
            return True
        time.sleep(0.2)
    return False


data_url = lambda b: 'data:image/png;base64,' + base64.b64encode(b).decode()
CF = {'model': 'minimax-h3', 'mode': 'image-to-video', 'prompt': 'Slow push-in. 音频方向：画面中的说话人只自然说一遍「欢迎来到测试小馆」，口型同步', 'duration': 6, 'width': 720, 'height': 1280, 'image_url': data_url(store)}
try:
    cfg(backend='mock')
    start('server', HERE.parent / 'server.py')
    a = call('/api/v1/generate', CF)
    b = call('/api/v1/generate', CF)
    ok('重复点不重复出片', a['task_id'] == b['task_id'], (a, b))
    r = task(a['task_id'])
    ok('测试片能出、能下载', r['status'] == 'completed' and call('/files/' + r['video_url'].split('/')[-1], raw=True)[4:8] == b'ftyp', r)
    p = call('/api/status')['tasks'][0]['prompt']
    ok('台词进了 H3 提示词', '<d>[Chinese] 欢迎来到测试小馆。</d>' in p and '音频方向' not in p and 'overall_soundscape:' in p, p)
    ok('模型选错会说清楚', call('/api/v1/generate', {**CF, 'model': 'wan2.2-i2v'}).get('code') == 400)
    ok('没图会说清楚', call('/api/v1/generate', {**CF, 'image_url': ''}).get('code') == 400)
    ok('别的网页提交会被拒', call('/api/v1/generate', CF, {'Origin': 'https://evil.example'}).get('code') == 403)
    ok('不能越权取文件', call('/view?filename=..%2F..%2Fconfig.json').get('code') == 404)
    b1 = 'yy2'
    call('/api/host-image', f'--{b1}\r\nContent-Disposition: form-data; name="image"; filename="h.png"\r\n\r\n'.encode() + host + f'\r\n--{b1}--\r\n'.encode(), {'Content-Type': f'multipart/form-data; boundary={b1}'})
    call('/api/v1/generate', {**CF, 'duration': 7})
    ok('说话镜头自动加博主图', len(call('/api/status')['tasks'][0]['refs']) == 2)
    call('/api/v1/generate', {**CF, 'prompt': '音频方向：旁白只自然说一遍「看这盘菜」'})
    t = call('/api/status')['tasks'][0]
    ok('旁白镜头不加博主图', len(t['refs']) == 1 and 'off-screen presenter' in t['prompt'])
    call('/api/v1/generate', {**CF, 'image_url': data_url(host), 'prompt': '音频方向：旁白只自然说一遍「大家好」'})
    t = call('/api/status')['tasks'][0]
    ok('博主那一镜由博主自己说', len(t['refs']) == 1 and '<Subject 1> (S1) looks into the lens' in t['prompt'])
    mine = picture('rgbtestsrc=s=720x1280')
    call('/api/v1/generate', {**CF, 'seed': 5, 'reference_images': [data_url(mine)], 'reference_roles': ['host']})
    t = call('/api/status')['tasks'][0]
    ok('探店版自带的博主图优先，不再加通用那张', len(t['refs']) == 2 and '<Subject 2> (S1) looks into the lens' in t['prompt'], t)
    say = '今天带你们来一家藏在巷子里的小馆子，测试小馆，跟我走'
    call('/api/v1/generate', {**CF, 'duration': 5, 'prompt': f'运镜：static。场景：{say}。音效：环境音，无人声说话，底噪。光影自然。. 音频方向：旁白只自然说一遍「{say}」；不要音乐。'})
    t = call('/api/status')['tasks'][0]
    ok('台词只出现一次、不打架、时间够念', t['prompt'].count(say) == 1 and '无人声' not in t['prompt'] and '光影自然' not in t['prompt'] and 6 < t['clip_seconds'] < 8, t)
    ok('测试连接能过', call('/api/v1/health') == {'status': 'ok'})
    ok('超长压到 15.1 秒以内', [call('/api/v1/generate', {**CF, 'duration': 99}), call('/api/status')['tasks'][0]['clip_seconds']][1] == 15.08)

    if GO.is_dir():
        q = json.loads((GO / 'b_qwen_Image_edit_subgraphed.json').read_text(encoding='utf-8'))
        q['78']['inputs']['image'], q['120']['inputs']['image'] = up(host)['name'], up(store)['name']
        pid = call('/prompt', {'prompt': q})['prompt_id']
        f = call('/history/' + pid)[pid]['outputs']['60']['images'][0]['filename']
        merged = call('/view?filename=' + f, raw=True)
        v = json.loads((GO / 'video_new_ltx2_3_i2v.json').read_text(encoding='utf-8'))
        v['269']['inputs']['image'] = up(merged)['name']
        v['267:266']['inputs']['value'] = '博主站在门口说「推开木门就到了」\nAudio: 街边环境声'
        v['267:225']['inputs']['value'] = 25 * 11 + 1
        vid = call('/prompt', {'prompt': v})['prompt_id']
        t = next(x for x in call('/api/status')['tasks'] if x['id'] == vid)
        ok('Go 的两张图都交给了 H3', len(t['refs']) == 2 and '<Subject 2> is the fictional presenter' in t['prompt'])
        ok('Go 的时长换算对', t['clip_seconds'] == 10.12, t['clip_seconds'])
        ok('Go 没出完时查不到结果', call('/history/' + vid) == {} or task(vid)['status'] == 'completed')
        task(vid)
        f = call('/history/' + vid)[vid]['outputs']['75']['images'][0]['filename']
        ok('Go 能取到片子', call('/view?filename=' + f, raw=True)[4:8] == b'ftyp')
    else:
        print('跳过 Go-Ai-Studio 那几项：没找到它的 workflows，设环境变量 GO_AI_STUDIO_DIR 指到它的源码文件夹')
    ok('不认识的工作流会拒绝', call('/prompt', {'prompt': {'1': {'class_type': 'KSampler', 'inputs': {}}}}).get('code') == 400)
    while any(x['status'] in ('queued', 'running') for x in call('/api/status')['tasks']):
        time.sleep(0.3)

    sys.path.insert(0, str(HERE.parent))
    import server as S
    real = ('运镜：static。画面动态：画面主体动态醒目、能量感强。场景：今天带你们来一家小馆子，跟我走。整段为连续单镜头拍摄，中途不切镜、不转场。'
            '音效：自然环境音与动作音效贴合画面，无人声说话，环境底噪保持同一空间的延续感。画面稳定流畅，光影自然过渡，无闪烁、无变形、不出现新物体。. '
            '音频方向：旁白只自然说一遍「今天带你们来一家小馆子，跟我走」；保留符合场景的环境声与物体交互声，不要额外说词，不要生成背景音乐。')
    out = re.sub(r'<d>.*?</d>', '', S.h3_prompt(real, ['host'], 'a voice'))
    ok('台词以外没有中文，不会念出说明', not re.search(r'[\u4e00-\u9fff]', out) and 'single take' in out, out)
    out = S.h3_prompt('博主站在门头前，说「跟我走」，镜头推近。She points at the sign. Audio: 街边的声音。', ['scene', 'host'], 'a voice')
    ok('自己写的中文说明不进 H3，英文说明和台词都在', not re.search(r'[\u4e00-\u9fff]', re.sub(r'<d>.*?</d>', '', out)) and 'points at the sign' in out and '跟我走' in out, out)
    out = S.h3_prompt('画面动态：手部演示动作自然连贯。场景：门头。商品的外观、包装、颜色、logo 与文字必须保持完全不变，文字清晰不扭曲变形。', ['scene'], 'a voice')
    ok('带货的固定话去掉了，不会凭空变出商品', 'hands demonstrate' not in out and 'packaging' not in out and 'Everything in view comes from' in out, out)

    cfg(backend='comfyui')
    c = call('/api/v1/generate', {**CF, 'seed': 11})['task_id']
    ok('显卡没开时任务留着等', note(c, '连不上显卡'))
    stop('server')
    start('server', HERE.parent / 'server.py')
    start('gpu', HERE / 'fake_comfy.py', GPU, 1)
    r = task(c)
    t = next(x for x in call('/api/status')['tasks'] if x['id'] == c)
    ok('服务重启、显卡连上后接着跑完', r['status'] == 'completed' and t['has_audio'] and t['backend'] == 'comfyui', r)
    g = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{GPU}/graphs').read())[-1]
    ids = set(g)
    broken = [(k, i) for k, n in g.items() for i, x in n['inputs'].items() if isinstance(x, list) and x[0] not in ids]
    ok('交给显卡的工作流完整', not broken and (g['8']['inputs']['length'] - 5) % 17 == 0 and 'ref_images.ref_image_1' in g['8']['inputs'], broken)
    ok('一堆版本里挑了 32G 装得下的', 'pruned_fp8' in g['1']['inputs']['unet_name'] and 'nvfp4_awq' in g['3']['inputs']['clip_name'],
       (g['1']['inputs'], g['3']['inputs']))
    stop('gpu')
    start('gpu', HERE / 'fake_comfy.py', GPU, 30)
    c = call('/api/v1/generate', {**CF, 'seed': 12, 'duration': 5})['task_id']
    ok('开始出片', note(c, 'H3 正在出片'))
    stop('gpu')
    ok('跑到一半断线，任务不算失败', note(c, '连不上显卡'))
    start('gpu', HERE / 'fake_comfy.py', GPU, 1)
    ok('显卡重启后自动重交并跑完', task(c)['status'] == 'completed')
    stop('gpu')
    start('gpu', HERE / 'fake_comfy.py', GPU, 0.2, 'error')
    r = task(call('/api/v1/generate', {**CF, 'seed': 13})['task_id'])
    ok('显存不够会报出原因', r['status'] == 'failed' and 'out of memory' in r['error'], r)
    if GO.is_dir():
        vid = call('/prompt', {'prompt': v})['prompt_id']
        task(vid)
        f = call('/history/' + vid)[vid]['outputs']['75']['images'][0]['filename']
        ok('Go 失败时不会傻等', call('/view?filename=' + f).get('code') == 404)
    stop('gpu')
    start('gpu', HERE / 'fake_comfy.py', GPU, 0.2, 'broken')
    r = task(call('/api/v1/generate', {**CF, 'seed': 14})['task_id'])
    ok('坏片子会判失败', r['status'] == 'failed' and '打不开' in r['error'], r)
finally:
    for p in procs.values():
        p.kill()
        p.wait()
    if bad:
        print((T / 'server.log').read_text(encoding='utf-8')[-3000:])
    shutil.rmtree(T, ignore_errors=True)
print('全部通过' if not bad else f'有 {bad} 项没过')
sys.exit(bool(bad))
