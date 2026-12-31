# 声笺 Studio

用一段约十分钟的中文独白，让电脑用你的声音朗读新稿件。可以切换说话方式，给词语加重音，也可以听听同一句话换个地方停顿，意思有什么变化。

[下载 Mac 版](https://github.com/WangYanboLY/Shengjian/releases/latest/download/Shengjian-macOS-arm64.zip) · [下载 Windows 版](https://github.com/WangYanboLY/Shengjian/releases/latest/download/Shengjian-Windows-x64.exe) · [版本说明与校验值](https://github.com/WangYanboLY/Shengjian/releases/latest)

![声笺朗读编辑器，使用示例稿和演示设置](https://raw.githubusercontent.com/WangYanboLY/Shengjian/main/Preview.png)

## 第一次打开

| 系统 | 怎么打开 | 初次准备的组件 |
| --- | --- | --- |
| Apple 芯片 Mac，macOS 15 及以上 | 解压，把「声笺 Studio」拖到应用程序文件夹，双击打开 | 约 4.8 GB，使用 Qwen3-TTS 和 MLX |
| Windows 10 22H2 或 Windows 11，x64 测试版 | 双击 EXE，使用 Edge 独立窗口，或在默认浏览器中打开本机页面 | 约 0.9 GB，使用 ZipVoice 和 CPU |

两个平台的合成模型不同，读音、语气和速度会有差异。Mac 版使用本地签名，尚未经过 Apple 公证。Windows 版尚未签名，也未在真实 Windows 系统上完成整机验证。系统可能提示来源未验证。请从本仓库下载，核对发行页的 SHA-256 校验值。[Apple 的应用安全说明](https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unknown-developer-mh40616/mac)

首次打开会从 GitHub 下载并校验约 23 MB 的 Python 运行环境，无需自行配置 Python。点「准备本机组件」后，再从 GitHub、Hugging Face 和 PyPI 下载上表所列模型与依赖。下载中断可以重试，已校验的文件会复用。准备完成后，建声、试听和导出都能离线使用。

## 把一段录音变成自己的声音

1. 选本人说话的清晰录音。约十分钟连续独白就可以，也可以多选同一个人的短录音。尽量避开背景音乐、回声、通话和他人插话。使用别人的声音前，先取得明确授权。
2. 点「添加录音」，取个名字，选文件并开始分析。支持 WAV、M4A、MP3、AAC、AIFF、FLAC 和 OGG。默认开启低占用分析，识别只用一个计算线程，分析期间可以继续做别的事。
3. 在「管理」里听一遍原声。识别错的字可以手动更正，文字要和录音中实际说的话一致。工具会优先挑选清楚的片段，无法可靠分离混在一起的说话者。
4. 输入新稿，选一种人格，点「生成语音」。切换到上一版可直接比较两次结果，导出的是当前听到的版本。退出前记得保存要保留的 WAV。

### 让它读得更像你

| 想改变什么 | 怎么做 |
| --- | --- |
| 哪个词最重要 | 选中文字，点「重读」。比如「咱们【明天下午】在书店门口见。」再按一次取消。 |
| 句子从哪里分开 | 用「｜」表示短停，「‖」表示长停。试试「我同意他‖不同意你。」和「我同意‖他不同意你。」 |
| 没标点的长句 | 点「试断句」，按口述中常出现停顿的位置给出可编辑建议。停顿也可能来自换气或犹豫，建议需要复听。 |
| 想再讲得慢些 | 在「人格 → 调节」里改语速、音高、语调起伏、停顿和重读力度。自动选音会参考句长、语速、问句和句尾音高，也能固定一段原声。 |
| 保留多种说法 | 从本色、温和、干练、讲故事开始。调好后选择「存为新人格」，不必重新录音。 |

这里的“人格”是一组可调的声音参数和改稿口吻。同一段录音能生成多种说法。软件用短原声和对应转写给预训练模型提供参考，从录音里估计语速、音高和停顿，不更新大模型权重。重读通过定位词语后微调音高、时长和音量来实现。文字里的多音字、数字、英文，以及想强调的真正含义，都值得复听。

## 可选的文字改稿

直接朗读不需要 API 或密钥。需要改稿时，打开「改稿接口」，填入兼容 OpenAI Chat Completions 的基础地址和模型名。远程接口使用 HTTPS，本地服务可以填入 `http://127.0.0.1:端口/v1`，免鉴权时密钥可留空。

只有点「发送文字并改稿」，软件才会把当前原稿、口吻要求、编辑指令和模型名发往指定接口。密钥用于该接口的请求鉴权。不会附带录音、原声转写或其他稿件。服务商可能按其规则收费或留存文字。

改稿要求保留原意和事实。软件会对照原稿提示部分数字、时间、英文名称和否定词的变化。自动检查可能漏掉人名和语义变化，请在采用前自行核实。你可以直接编辑预览，也可以保留原稿。选择「记住密钥」时，macOS 使用钥匙串，Windows 使用当前账户的 DPAPI。

## 本机数据

- Mac 保存在 `~/Library/Application Support/Shengjian`，Windows 保存在 `%LOCALAPPDATA%\Shengjian`。
- 软件通过随机端口在 `127.0.0.1` 提供本机界面。录音导入时在本机临时目录处理。分析完成后保留选中的短片段、它们的转写、节奏统计和设置。原始文件留在原处。
- 「管理 → 移除声音」会删除应用创建的对应声音资料。清除接口配置可以移除保存的密钥。最近两次合成音频仅用于本次会话，正常退出后清理。自行导出的 WAV 由你保管。
- 请勿将声音库、密钥或私人录音放进仓库或公开问题报告。向他人分享合成语音时，请清楚说明合成来源。

## 从源码运行

运行环境为 Python 3.12。使用对应平台的运行环境和仓库中的固定版本清单。安装器在本机应用数据目录内安装组件，不改动全局 Python 环境。

```sh
python3.12 -IBu App/serve.py
```

在本机浏览器中打开终端打印的完整地址。地址含有临时会话令牌，请勿分享。Windows 可以用 `py -3.12` 替换 `python3.12`。如需隔离测试数据，在运行前将 `SHENGJIAN_HOME` 设为独立的本机绝对路径。可以用 `SHENGJIAN_THREADS=1` 限制识别与 CPU 语音引擎的计算线程。

### 测试和构建

```sh
python3.12 -IB Test/offline.py
python3.12 -IB Test/verify.py
```

第一组使用模拟接口和测试数据。第二组需要已准备好运行组件。构建采用明确的源文件清单，发布包不包含模型、录音和用户设置。

在 Apple 芯片 Mac 上安装 Xcode 命令行工具和 Go，将 Go 的可执行文件目录加入 PATH，再运行以下命令。仅构建 Mac 版时使用 `--target mac`，无需 Go 和 rsrc。

```sh
go install github.com/akavel/rsrc@v0.10.2
python3.12 -IB Tools/build.py --output dist
```

## 所用项目

- Mac 合成与词语定位使用 [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)、[MLX Audio](https://github.com/Neywa-Labs/mlx-audio) 和 [Qwen3 Forced Aligner](https://huggingface.co/mlx-community/Qwen3-ForcedAligner-0.6B-8bit)。
- Windows 合成使用 [ZipVoice](https://github.com/k2-fsa/ZipVoice)、[sherpa-onnx](https://k2-fsa.github.io/sherpa/onnx/tts/zipvoice.html) 和 [Vocos](https://github.com/gemelo-ai/vocos)。
- 录音分析使用 [SenseVoiceSmall](https://github.com/QwenAudio/SenseVoice)、[PyAV](https://pyav.org/) 和 [Praat / Parselmouth](https://parselmouth.readthedocs.io/)。
- 运行环境使用 [Python Build Standalone](https://github.com/astral-sh/python-build-standalone)。固定版本、下载地址和文件摘要见源码中的 `Runtime.json`、`assets.json` 和 `windows.json`。各组件和模型依其各自的许可与使用条件提供。
