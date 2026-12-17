<div align="center">

<a href="https://aralem.dev/arslan/">
  <img src="docs/assets/readme/banner.jpg" alt="Arslan——干活，先问再动手。Mac 刘海里的 Arslan Island 正在等你批准移动文件。" width="100%">
</a>

<br/><br/>

**一个住在你 Mac 上的开源 AI agent——也听你 iPhone 的。**<br/>
**它能用你的终端、操作你的 app，你聊天的时候它在后台接着干。**<br/>
**凡是以你的名义做的事，都要等*你*点头。**

<br/>

[![Release](https://img.shields.io/github/v/release/mirzatghayrat/arslan?style=flat-square&color=34d399&label=release)](https://github.com/mirzatghayrat/arslan/releases/latest)
[![License](https://img.shields.io/badge/license-Apache--2.0-4c72e0?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/macOS_11+-Apple_Silicon-111?style=flat-square)](README.md#status--honest-about-whats-proven)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-2ea44f?style=flat-square)](CONTRIBUTING.md)

<br/>

<a href="https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg"><img src="docs/assets/btn/zh-download.png" alt="下载 macOS 版" height="28"></a>&nbsp;&nbsp;<a href="https://aralem.dev/arslan/"><img src="docs/assets/btn/zh-website.png" alt="官网" height="28"></a>&nbsp;&nbsp;<a href="docs/QUICKSTART.md"><img src="docs/assets/btn/zh-quickstart.png" alt="快速上手" height="28"></a>&nbsp;&nbsp;<a href="SECURITY.md"><img src="docs/assets/btn/zh-security.png" alt="安全" height="28"></a>&nbsp;&nbsp;<a href="CONTRIBUTING.md"><img src="docs/assets/btn/zh-contributing.png" alt="参与贡献" height="28"></a>

<a href="README.md"><a href="https://aralem.dev/arslan/docs/zh/"><b>📖 技术文档</b></a> <sub>(中文 · <a href="https://aralem.dev/arslan/docs/">English</a>)</sub>

<img src="docs/assets/btn/lang-en.png" alt="English" height="22"></a>&nbsp;<img src="docs/assets/btn/lang-zh-on.png" alt="简体中文" height="22">&nbsp;<a href="README.de.md"><img src="docs/assets/btn/lang-de.png" alt="Deutsch" height="22"></a>&nbsp;<a href="README.ja.md"><img src="docs/assets/btn/lang-ja.png" alt="日本語" height="22"></a>&nbsp;<a href="README.es.md"><img src="docs/assets/btn/lang-es.png" alt="Español" height="22"></a>&nbsp;<a href="README.tr.md"><img src="docs/assets/btn/lang-tr.png" alt="Türkçe" height="22"></a>

</div>

---

<div align="center">
  <img src="docs/assets/readme/island.gif" alt="Arslan——干活，先问再动手。Mac 刘海里的 Arslan Island 正在等你批准移动文件。" width="760">
  <br/>
  <sub>后台任务实时显示在刘海里：它在干活，移动你的文件之前<b>停下来问你</b>，做完告诉你发现了什么。</sub>
</div>

## 你可以这样问它

> *“把今年的发票从下载文件夹整理到一个文件夹里，告诉我缺了哪几个月。”*<br/>
> *“下载文件夹里有多少重复文件？把副本移到废纸篓，保留最新的。”*<br/>
> *“把 sales_q3.csv 做成一页带图表的报告。”*<br/>
> *“在备忘录里新建一条笔记，写下这次会议的三个要点。”*<br/>
> *“每天早上 9 点看一下这个网页，价格变了就告诉我。”*

它干活的时候你可以接着聊。凡是发送、发布、安装能力或操作其他 app 的事，**都会先问你**——在 Mac 上或 iPhone 上。删除工作文件夹以外的东西则根本不会运行：Arslan 会列出这些路径，由你自己删除。

## 一分钟上手

1. **[下载 macOS 版 Arslan](https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg)**（Apple Silicon，macOS 11+）——已签名、已公证，会自动更新。
2. 把它拖进 **应用程序** 并打开。
3. 在设置里粘贴一个模型 API key——OpenAI、Anthropic、Gemini、DeepSeek、通义千问、Kimi、OpenRouter 等等——或者通过 **Ollama** 接本地模型。

就这样。不用注册账号，也没有 Arslan 服务器。

## 0.1.66 新功能：沙箱就是边界、Claude Code 的默认做法、工具结果和图片跨轮保留

0.1.66 改变了 Arslan 发问的方式。在沙箱里，命令能做什么由 macOS 自己把住，Arslan 便遵循 Claude Code 的默认做法，问得更少：长命令转到后台继续运行，而不是被停掉；命令可以运行开发服务器；在你的工作文件夹里写文件，只要撤回能覆盖，就不弹卡片；“完全访问”只为它的同意兜不住的事而问。离开沙箱要逐条命令地问，卡片开头先说明这条命令做什么。工具按 Claude Code 的方式调用，工具返回的内容和你粘贴的图片会留到之后的轮次，撤回默认只还原这一轮确定写过的东西。删除工作文件夹以外的东西不会运行：这一步会逐个列出路径，由你自己删除。卡片停在对话里发问的那一步，而且只有在卡片完整显示的地方才能批准。几项安全修复让服务器的密钥、废纸篓、每次运行的临时文件夹和每个工作文件夹的下载缓存都不让其他命令碰到，Arslan 的 SSH 密钥也从不写到磁盘上。你的记忆现在存在同一个存储里。仍未补上的缺口：命令留下仍在运行的进程，可能在命令的检查之后才动作；沙箱里的命令可以访问本机程序监听的任何端口。[完整发布说明 →](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.66)

最近几版：
- **[0.1.65](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.65)**——在 0.1.64 之上的一次热修复：又有一种让程序去运行另一个程序的选项被当作命令来读；更多启动器写法背后的永不执行清单（**forbid**）命令会被拒绝；要求添加 MCP 服务、技能或插件时会被引到安装卡片；定时任务触发时如果对话正忙，会等到下一次检查。
- **[0.1.64](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.64)**——只在要紧时才问：“只在有风险时问”重新成为默认；每个对话有自己的模式（计划、每一步都问、只在有风险时问、完全访问）；终端命令、Python 和 Arslan 安装的 MCP 服务在默认拒绝的沙箱里运行，沙箱唯一的网络是 Arslan 自己的代理；定时任务重新运行命令，在沙箱内；新增旁聊、子会话、来自 iPhone 的快速提问和“定时任务”页面；收件箱和晨间简报已移除；目标模式随版本提供，默认关闭。

<div align="center">
  <img src="docs/assets/readme/devices.jpg" alt="Mac 上的 Arslan 正在后台整理发票；iPhone 上的 Arslan 显示一条待批准" width="100%">
</div>

<p align="center"><sub>Mac 画面：取自 0.1.52 发布片，界面按源码重建，场景为摆拍。iPhone 画面：真实录屏。 <a href="https://aralem.dev/arslan/#film">▶ 60 秒看完整个系统</a></sub></p>

## 为什么是 Arslan

| | |
|---|---|
| **一条回路，每个动作都在闸门后面** | 一条消息进入一条原生工具调用回路。模型只负责提议；每条 shell 命令运行前，由一个固定的策略函数——不是另一个模型——给出 **run**、**ask** 或 **forbid**。返回结果一律当作不可信数据包裹，网页里藏的指令只会被读，不会被执行。 |
| **你聊天，它接着干** | 长任务变成后台任务，这一轮对话随即结束。任务的结局只有 **done**、**partial**、**blocked**、**stopped** 四种——从不悄悄放弃。定时任务最短间隔 15 分钟（最多 10 个），Mac 睡着时错过的不会补跑。 |
| **状态就在刘海里** | **Arslan Island** 显示它在做什么、需要你时来问、做完了告诉你。还有菜单栏、按住说话，以及随时可按的 Stop。 |
| **Hands：先问，不擅自** | 通过 Arslan Hands 操作 Mac app、Arslan 自己的浏览器、你的快捷指令、AppleScript。从不在密码框里打字，也从不碰钥匙串访问、密码管理器、系统设置、macOS 安全提示、通知中心和它自己。 |
| **你的 Mac，装进口袋** | Arslan for iPhone（即将上架 App Store）通过**你自己的私有 iCloud** 与 Mac 通信，端到端加密。同一张批准卡同时出现在两端，谁先点算谁的。自 0.1.66 起，只有在卡片完整显示的地方才能批准：iPhone 只能批准那一行就是完整命令的命令卡片，其他卡片在 iPhone 上只能查看。无人回应的卡会等 30 分钟，时间到了也不算拒绝（0.1.61 起；更早的版本在 300 秒后自动拒绝）。 |
| **本地优先，自带 key** | 记忆存在你 Mac 上的 SQLite 里；模型服务商只看到你发出的那几轮，用的是你的 key。**Arslan 不运营任何服务器。** 纠正它一次，它就记住这个做法——还能撤销。 |
| <img src="docs/assets/icons/shield-check.svg" width="16"> **凭据始终归你** | Arslan 从不获取或注入你的账号凭据。需要凭据的连接器（如 App Store Connect）仍保持禁用，直到隔离的凭据代理通过安全验收——见 [W11](docs/companion/W11-security-boundary.md)。你批准在沙箱外运行的命令，以你自己的权限执行。 |

## 一轮对话，从头到尾

<div align="center">
  <img src="docs/assets/readme/loop.jpg" alt="回路：消息、循环、策略、沙箱、结果——每一步都标出负责它的源码文件" width="100%">
</div>

| 步骤 | 发生什么 | 源码位置 |
|---|---|---|
| **消息** | 来自窗口、iPhone 或语音——同一个对话，同一条回路 | `server/orchestrator/arslan.py`, `server/services/phone_bridge.py` |
| **回路** | 原生工具调用；计划由宿主保管；回复被截断时接着写而不是猜；每次模型调用上限 75 秒 | `server/orchestrator/tool_loop.py` |
| **策略** | `run` · `ask` · `forbid`，命令文本的纯函数 | `server/services/terminal_policy.py`（命令读取与安全底线改编自 Hermes Agent，MIT） |
| **沙箱** | macOS seatbelt，自 0.1.64 起默认拒绝：命令只能写工作文件夹、临时文件夹和它所在工作文件夹自己的工具缓存；SSH 密钥、钥匙串、其他 app 的数据、废纸篓和 Arslan 数据一律关闭；联网只能经过 Arslan 自己的代理；模型 key 和服务器的密钥永远不会交给命令；命令到了上限（默认 2 分钟，最多 10 分钟）仍在运行，就转到后台 | `server/services/command_sandbox.py`, `sandbox_proxy.py`, `terminal_exec.py` |
| **结果** | 包裹成不可信数据、检查后才给你；没真正做过的事被确定性守卫拦下 | `server/orchestrator/untrusted.py`, `promise_guard.py` |

## 闸门

<div align="center">
  <img src="docs/assets/readme/gate.jpg" alt="官网上的闸门：输入命令，看 Arslan 的真实判定——读取钥匙串密码为 forbid" width="100%">
</div>

| 判定 | 什么时候 | 例子（都是 `terminal_policy.assess()` 的真实输出） |
|---|---|---|
| **run** | 读取、列目录、转换、构建、抓网页、改动工作文件夹里的文件 | `ls -la ~/Downloads` · `ffmpeg -i talk.mov talk.mp4` · `npm run build` · `curl -s https://example.com` · `rm -rf build/` |
| **ask** | 以你的名义对外动作、伸到工作文件夹之外或系统里，或者 Arslan 读不懂的命令 | `git push --force` · `npm publish` · `mail -s …` · `scp … mac-mini:` · `osascript …` · `rm -rf ~/Documents/old` · `kill -9 4242` · `curl … \| sh` |
| **forbid** | 永远不行，任何模式下都不行；不弹卡片 | `security find-generic-password … -w` · `cat ~/.arslan/secret_key` · `rm -rf ~` · `sudo …` · `shutdown` |

上表是单凭命令文本得出的判定。自 0.1.64 起，接下来怎么办由对话的模式决定，模式在输入框旁边选：“计划”“每一步都问”“只在有风险时问”（默认）或“完全访问”。在“只在有风险时问”下，**run** 的命令在沙箱里运行，不弹卡片；**ask** 的命令弹出卡片，回答只管这一次。只因为 Arslan 读不懂才判为 **ask** 的命令（`curl … | sh`）在沙箱里运行，不弹卡片；自 0.1.66 起，它只能访问你批准过的网站。“每一步都问”在每条新命令之前都问；当沙箱关闭或无法启动、或工作文件夹就是你的个人文件夹时，“只在有风险时问”会退回到它，并说明原因。Arslan 存不了撤回用的检查点时，命令照常运行，窗口会提示一次：这个文件夹里的改动无法撤回。自 0.1.66 起，删除工作文件夹以外的东西根本不会运行：这一步会逐个列出路径，由你自己删除。命令要离开沙箱，只有两种情况：你在它的卡片上点了同意（只管这一条命令）；或者在“完全访问”下——这个模式会替命令的卡片作答，不管它碰到的是哪条只管这一次的规则，但仍会为付款、`launchctl`、沙箱外的 `open`、`at` 和 `batch`、crontab 和登录项、AppleScript 和快捷指令、写入凭据或设置文件、沙箱外写入以后会运行的文件和 Arslan 读不懂的命令，以及无法确定在工作文件夹内的删除而问。**forbid** 的命令永远不运行。你让 Arslan 记住的回答列在 设置 › Arslan 能做什么 › 记住的回答 里，每一条都可以在那里收回。闸门防的是失误和网页里夹带的指令——不是牢笼：你放出沙箱的命令会以你的权限运行。在[官网](https://aralem.dev/arslan/#gate)试试 64 条命令。

## Hands、后台任务与 iPhone

<div align="center">
  <img src="docs/assets/readme/hands.jpg" alt="Hands：通过 Arslan Hands 操作 Mac app、浏览器、快捷指令和 AppleScript；看得见、停得下；永远不碰的 app" width="100%">
</div>

<div align="center">
  <img src="docs/assets/readme/iphone.jpg" alt="Mac 与 iPhone：经由你的私有 iCloud 端到端加密（X25519、HKDF-SHA256、ChaCha20-Poly1305、Ed25519），先答者生效，Island 的表情" width="100%">
</div>

iPhone 链路没有 Arslan 服务器，也没有中转：消息走你私有 iCloud 数据库里的一个 CloudKit 区——X25519 密钥协商、HKDF-SHA256、ChaCha20-Poly1305、Ed25519 签名。送达的消息随即删除；没送达的残留超过 7 天后由 Arslan Mac 版删除——Mac 开着并联网时大约每天检查一次，离线期间的清理等它恢复后再做。

## 隐私

<div align="center">
  <img src="docs/assets/readme/privacy.jpg" alt="谁能看到什么：本机看到全部，模型服务商只看到你发的那几轮，iCloud 只有密文和路由，Arslan 服务器什么也看不到——因为根本不存在" width="100%">
</div>

## 安装

从源码运行（贡献者）：见 **[docs/QUICKSTART.md](docs/QUICKSTART.md)**。

图片与扫描版 PDF 的文字识别、完整的安全说明、环境变量和数据备份，请看[英文 README](README.md#install)（以英文版为准）。

## 现状——只说已经证实的

- **Pre-v1。** 目前只支持 Apple Silicon 上的 macOS 11+。沙箱基于 macOS seatbelt；在其他平台上，生成的 Python 会被拒绝，终端命令会先问（对话处于“完全访问”时除外），然后在无沙箱状态下运行并如实标明。
- **自带模型 key。** Arslan 用你的账户跑，费用由你的服务商结算。原生工具调用已实现并对 OpenAI 兼容、Anthropic、Gemini 三条路径做了协议测试——这不等于每个模型或端点都经过实测。
- **Hands 还不能按屏幕位置点击或拖拽。**另一个桌面上的窗口要短暂过去才能操作（需开启借用前台）。应用跳到前台的约 50 毫秒内按下的键会进入那个应用；大窗口（比如笔记很多的备忘录）读一次要 10–20 秒。
- **Arslan for iPhone 即将上架 App Store**，Mac 端已随 0.1.53 发布。
- **花费有默认上限，但不是保证。** 每条回复和每个后台任务在模型花费 $2 时停止（设置 › 后台与主动），只计入价格已知的模型；仍建议在服务商的账单后台设个硬上限。
- **“只在有风险时问”重新成为默认（0.1.64）。** 只要没有规则点到它，命令就不弹卡片，在默认拒绝的沙箱里运行；沙箱唯一的网络是 Arslan 自己的代理。只有 Arslan 安装的 MCP 服务在这个沙箱里运行；你手动添加的，或从 Claude Code、Codex 导入的，在沙箱外运行。定时任务自己的运行，只在沙箱里运行该模式下不弹卡片就会运行的命令；其余的会被拒绝，并列在“定时任务”页面对应的任务下面。
- **有些命令仍会被当成另一个程序自己的命令来读（0.1.65）。** 通过包运行器，或通过某个会启动命令而 Arslan 没有列入名单的程序启动的永不执行清单（**forbid**）命令，可能不弹卡片就运行：在沙箱内如此；你在它的卡片上点了同意或处于“完全访问”时，在沙箱外也如此，而且它可以把数据发出去。原计划在 0.1.66 的修复不会再来：在沙箱里，这类命令能做什么由 macOS 把住，只是它发出去的东西除外；详情见 [SECURITY.md](SECURITY.md)。
- **命令留下仍在运行的进程，可能在命令的检查之后才动作（0.1.66）。** 比如，它可以往工作文件夹里的裸仓库写入一个 git hook，Claude Code 的沙箱也是如此。命令留下仍在运行的进程时，Arslan 会在这一步上说明；在那里用 git 之前，先看看仓库的 hooks 和 config。
- v1 之前，API、数据结构和默认值都可能变化。

## 社区

- 发现 bug 或有想法？[提交 issue](https://github.com/mirzatghayrat/arslan/issues)。
- 想帮忙？先看 [CONTRIBUTING.md](CONTRIBUTING.md)。
- 项目官网在 [`docs/index.html`](docs/index.html)（GitHub Pages）。本 README 的图片都截自官网。

## 许可证

Apache-2.0。见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。第三方声明——包括 Hermes Agent（MIT）和 agent-desktop（Apache-2.0，从带有 Arslan 一处修改的 fork 构建，随 Arslan Hands 分发）——见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。图标：[Lucide](https://lucide.dev)（ISC）。

---

<div align="center">
<sub>如果 Arslan 打动了你，<a href="https://github.com/mirzatghayrat/arslan/stargazers">点一颗 <img src="docs/assets/icons/star.svg" width="12" height="12"> 能帮更多人找到它</a>。</sub>
</div>
