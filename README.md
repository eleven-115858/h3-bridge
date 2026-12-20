# h3-bridge：在两个开源软件里用海螺 H3 出视频

[ClipForge](https://github.com/xixihhhh/clipforge) 和 [Go-Ai-Studio](https://github.com/yunper-wang/Go-Ai-Studio) 都能做 AI 探店视频。这个小工具把它们接到你租的显卡上，用 MiniMax H3 出片：**画面和说话声一起生成**。你只在软件里点，两个软件的代码都不用改。

```
软件 → h3-bridge（只有本机能连）→ SSH → 云显卡上的 ComfyUI 跑 H3 → 片子回到软件里
```

> 这里只有对接工具。两个软件由 Docker 从原作者那里下载，本仓库不包含它们的代码。见 [NOTICE](NOTICE)。

## 能做什么
- 没租显卡也能走完整套流程：先出"测试片"，不花钱。
- 显卡断线、服务重启，任务都留着，连上自动接着跑。
- 同一个镜头重复点，不会重复出片。
- 软件自带的中文画面说明会换成英文，免得被 H3 念出来。
- 记下每段出片用了多久、大约多少显卡钱。

## 先装这些（Windows）
1. [Docker Desktop](https://www.docker.com/products/docker-desktop/)
2. [Python](https://www.python.org/downloads/) 3.11 或更新
3. [Git for Windows](https://git-scm.com/download/win)（连显卡要用它带的 ssh）
4. FFmpeg：`winget install Gyan.FFmpeg`，装完重开窗口

## 第一次用
1. 点本页的 **Code → Download ZIP**，解压。
2. 打开 Docker Desktop，等它就绪。
3. 双击 `启动.bat`。第一次要下载和构建，会比较久。
4. 好了会打开状态页 http://127.0.0.1:8795 。黑窗口别关。

两个软件里的项目存在 Docker 里，关机、重启都还在。**别运行 `docker compose down -v`，也别在 Docker Desktop 里删 Volumes，那样会清空。** 做好的片子在软件里点导出，自己存一份。

### ClipForge 里填什么
打开 http://127.0.0.1:3300/settings 。设置存在浏览器里，换浏览器要重填。

| 在哪 | 填什么 |
|---|---|
| 平台 Key → 最下面"本地视频" | `http://192.168.65.254:8795/wangp`，打开右边开关，点"测试连接" |
| 视频模型 → 默认生视频模型 | `WanGP · MiniMax H3 Profile` |
| 脚本模型 | 你自己的写稿模型。要选能看图的 |

再到状态页上传一张出镜博主的图。

### Go-Ai-Studio 里填什么
打开 http://127.0.0.1:8389 。

| 在哪 | 填什么 |
|---|---|
| 系统设置 → ComfyUI API 地址 | `192.168.65.254:8795` |
| LLM 引擎 → 新增引擎 | 你自己的写稿模型 |

写稿模型的例子（谷歌 Gemini，两个软件通用）：地址 `https://generativelanguage.googleapis.com/v1beta/openai`，模型 `gemini-3.8-flash`，密钥在 https://aistudio.google.com/api-keys 建。

## 接真显卡
要一台装好 ComfyUI 和 H3 参考模式模型的云显卡，ComfyUI 开在 6006 端口，能用 SSH 登录。我用的是 AutoDL 的 5090（32G）。

1. 在网站上开机，双击 `连显卡.bat`。
2. 复制网站上的"SSH指令"，点一次按钮。再复制"SSH密码"，点一次按钮。不用粘贴。
3. 变绿就连上了，窗口会缩到任务栏，别关。
4. 先检查，不出片：`py -3 检查显卡.py`。它会说缺哪些模型。
5. **用完去网站关机，不关一直扣钱。**

密码只留在窗口的内存里，不存盘。

实测（2026-12-20，5090，3.08 元/时，20 步不加速）：6 秒片约 3 分钟，约 0.15 元；10 秒片约 6 分钟，约 0.32 元。开机、等待、重跑另算。

想回到测试片：把 `config.json` 里的 `backend` 改成 `mock`。

## 写提示词
动作和镜头写英文，台词用中文放在「」里。例：

```
说「推开木门就到了」。She points at the sign, then pushes the door open. Slow push-in.
```

`「」` 以外的中文不会交给 H3，因为它会念出来，还会打成字幕。

## 现在还不行的
- 只在 Windows + Docker Desktop 上用过。
- 地址 `192.168.65.254` 是 Docker Desktop 的默认值，你改过 Docker 网段就要换。
- Go-Ai-Studio 的"菜品生成"点位用的是另一种模型，接不了 H3。
- 一段最长 15 秒。

## 出问题时
| 看到什么 | 怎么办 |
|---|---|
| 状态页写"连不上显卡，等着" | 看"连显卡"窗口断没断，原因记在 `data/连显卡.log` |
| "显卡上缺模型文件"或"没有 MiniMaxH3ReferenceToVideo 这个节点" | 换一个带 H3 参考模式的镜像 |
| ClipForge 说"轮询超时" | 片子没丢，到任务中心点恢复，不要重新提交 |

## 自测
`py -3 测试\自测.py`，用假显卡跑一遍，不花钱。要连 Go-Ai-Studio 那几项一起测，先把环境变量 `GO_AI_STUDIO_DIR` 指到它的源码文件夹。

## 许可证
[AGPL-3.0](LICENSE)。H3 模型和两个软件各按自己的许可来。
