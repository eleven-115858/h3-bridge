# -*- coding: utf-8 -*-
"""连上显卡后先跑这个：只查缺什么、会用哪些模型，不出片。"""
import json, sys
import server

sys.stdout.reconfigure(encoding='utf-8')
c = server.Comfy(server.config()['comfyui_url'])
try:
    st = c.call('/system_stats')
    m = c.models()
except (server.Offline, server.Fatal) as e:
    sys.exit(f'不行：{e}')
for d in st.get('devices', []):
    print(f"显卡：{d.get('name')}，显存 {d.get('vram_total', 0) / 2**30:.0f}G，空闲 {d.get('vram_free', 0) / 2**30:.0f}G")
print('ComfyUI：', st.get('system', {}).get('comfyui_version'))
for k, n in (('unet', '主模型'), ('clip', '文字编码器'), ('vae', '画面解码器'), ('avae', '声音解码器'), ('lora', '加速文件')):
    print(f'{n}：{m[k] or ("没有，会跑 20 步，慢" if k == "lora" else "缺！")}')
info = c.node('LoraLoaderModelOnly')['input']['required']['lora_name']
names = info[0] if isinstance(info[0], list) else info[1].get('options', [])
print('这台机器上的 H3 加速文件：', *[x for x in names if 'h3' in x.lower()], sep='\n  ')
