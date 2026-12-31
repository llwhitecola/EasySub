<div align="center">

# EasySub Studio · 傻瓜双语字幕工坊

**像 Aegisub 一样专业，真正零门槛的 Windows 中英双语字幕桌面工坊**

[![Latest Release](https://img.shields.io/github/v/release/llwhitecola/EasySub?style=flat-square&color=blue)](https://github.com/llwhitecola/EasySub/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/llwhitecola/EasySub/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](requirements.txt)
[![Build & Release](https://img.shields.io/github/actions/workflow/status/llwhitecola/EasySub/release.yml?style=flat-square&label=Release%20CI)](https://github.com/llwhitecola/EasySub/actions)

无需背诵 `\fn`、`\3c`、`\blur`、`\r` 等复杂 ASS 代码，点点鼠标即可完成<br/>
**声波打轴 · AI 影视精翻 · 字幕组原盘级 `.ASS` 排版 · 蓝光原盘 PGS (`.SUP`) 图形字幕压制**

[⬇️ 下载最新单文件 EXE](https://github.com/llwhitecola/EasySub/releases/latest) · [✨ 核心特性](#核心特性) · [🎨 内置字幕组预设](#内置字幕组双语预设) · [⌨️ 打轴快捷键](#常用快捷键) · [🛠️ 源码运行与打包](#源码运行与打包)

</div>

---

## 使用条款

EasySub Studio 的原创代码及官方发布的可执行程序**仅供非商业使用**。未经项目权利人事先书面许可，禁止将本软件用于商业用途，包括制作付费字幕、提供收费服务、出售或收费分发软件，以及集成到商业产品。

第三方组件按各自的许可使用，随附字体适用 [SIL Open Font License 1.1](ui/fonts/OFL.txt)。

## 快速开始

### 方式一：直接下载开箱即用（推荐）

前往 [GitHub Releases](https://github.com/llwhitecola/EasySub/releases/latest) 下载最新的 `EasySubStudio-v*.exe`，**单文件免安装**，双击即可运行。

> **可选依赖**：如需声波时间轴、视频跟随标注或蓝光 `.SUP` 压制，请确保本机已安装 [FFmpeg](https://ffmpeg.org/download.html) 并加入系统环境变量 `PATH`。

### 方式二：从源码运行

1. 安装 **Python 3.10+** 与 **FFmpeg**（加入 `PATH`）。
2. 安装依赖并启动：
   ```bash
   pip install -r requirements.txt
   python app.py
   ```
   Windows 下也可直接双击 `启动双语字幕工坊.bat` 无控制台黑框启动。

---

## 内置字幕组双语预设

软件内置 **6 套** 1920×1080 标准双语模板，全部按两行文字之间的**可见像素空隙**计算行距，并默认配置 `YCbCr Matrix: None` 防止 HDR / 杜比视界偏色。以下均为 `export_ass` 导出后由 `libass` 在 1080p 画布下的**真实渲染截图**：

| 预设风格 | 1080p 真实渲染效果 |
| :--- | :--- |
| **美剧双语经典 (默认)**<br/>`WenQuanYi Micro Hei` 银灰白 `#B7B7B7`<br/>`ITCAvantGardePro-Demi` 暖沙金 `#C0A783`<br/>`\blur2` 柔边羽化 | ![美剧双语经典](docs/presets/us_drama_default.png) |
| **人人影视 · 经典蓝边**<br/>`方正黑体简体` 粗体纯白 + 深海蓝描边 `#00336C`<br/>`Cronos Pro` 粗体暖亮黄 `#FFE84D` | ![人人影视 · 经典蓝边](docs/presets/yyets_classic_blue.png) |
| **CMCT · 蓝光电影**<br/>`华文楷体` 柔灰白 `#E0E0E0` + 极细暗边<br/>`Cronos Pro` 柠檬黄 `#F3F13C` · `\blur3` 柔光 | ![CMCT · 蓝光电影](docs/presets/cmct_bluray_movie.png) |
| **破烂熊 · 柔圆英美剧**<br/>`ZhunYuan` 柔白 `#F2F2F2`<br/>`Trebuchet MS` 浅灰 `#D8D8D8` | ![破烂熊 · 柔圆英美剧](docs/presets/ragbear_round.png) |
| **FIX 字幕侠 · 锐利高清**<br/>`Source Han Sans CN` 粗体纯白 `#FFFFFF`<br/>`Segoe UI` 浅灰白 `#E0E0E0` | ![FIX 字幕侠 · 锐利高清](docs/presets/fix_hd_clean.png) |
| **圣城 SCG · 蓝边宋体**<br/>`SimSun` 粗体柔白 + 湛蓝描边与蓝影 `#0080FF`<br/>`Arial` 粗体柔白 `#EFEFEF` | ![圣城 SCG · 蓝边宋体](docs/presets/scg_blue_song.png) |

> 支持独立可视化微调中英文的字体、字号、颜色、描边、阴影、字宽比例与柔边强度，也可针对单句切换「本句样式」并另存自定义模板。

---

## 核心特性

### 🎨 所见即所得画面 & 歌词特效工坊
- **libass 同源度量预览**：16:9 实时 1:1 渲染，预览位置与字号与导出文件一致；支持直接在画面上**拖动字幕调高度、双击改词**。
- **动态跟随标注**：暂停视频点右上角「跟随标注」，框选移动的路牌/招牌即可本机自动追踪位置，跑偏处可随时「校正跟随位置」；工程 JSON 保留可编辑轨迹，ASS 导出动态位移。
- **歌词特效工坊（叙事中心制 v4.2）**：
  - 内置「创作引导（3 问智能推荐）」「精细调节（5 大母题 16 套电影导演美学包 + 22 款 MV 四角渐变色板 + 8 种带缓动曲线的节奏联动 `\t()` 动效 + 副字幕自动降亮 20% + HDR 压暗 + 审美冲突提醒）」与「字幕叙事美学手册」。
  - 一键扫描 `♪` 音符插曲行、指定句号区间、当前句或全片应用；ASS 原生输出 `\1vc` 四角渐变 + `\1c` 兜底，画布预览与蓝光 SUP 压制均可呈现真渐变。

### ⚡ 声波时间轴 & 流畅编辑体验
- **自动提取音频波形**：拖入 `.mp4` / `.mkv` / `.mov` / `.avi` / `.mp3` / `.wav` 等音视频文件，通过 FFmpeg 自动生成声波时间轴，支持鼠标拖拽字幕块微调起止时间。
- **大字幕满帧流畅**：虚拟列表渲染，3000+ 句字幕依然满帧滚动与播放；`Ctrl+K` 命令面板支持搜功能、`#12` 跳句号、`1:30` 跳时间、全局搜台词。

### ✨ AI 双语翻译 & TMDB 影视背景
- **免配置批量翻译 + 影视精翻 Agent**：
  - 内置免配置神经网络翻译，无需 API Key 开箱即用。
  - 支持 DeepSeek / 硅基流动 / 通义千问 / OpenAI / Kimi / Ollama 等大模型，提供 8 种内置译者人设和自定义提示词，支持一键测试连接。
  - 开启三阶段 Agent 后，待译满 8 句时会从首句到末句均匀抽取最多 36 句，结合高频专名整理译名。整季翻译会跨集沿用本次任务中学到的译名，每批仅附上原文匹配的词条。手动填写的“原文=译名”优先。
  - 精翻会参考字幕时长与相邻对白。补译时保留已通过校验的译文，为不连续的台词分别提供上下文。相邻字幕间隔达到 6 秒时停止向外取上下文。
  - **AI 二次审校（默认关闭）** 在「AI 影视精翻 Agent」设置中单独开启。初译完成后，当前模型分批对照原文和语境，复查本次新译的字幕，重点检查错漏、否定、称谓和翻译腔。通过校验的修改会自动应用，未完成审校的句子保留初译。完成提示会列出审校和修订句数。
  - 二次审校适用于单句补全、批量翻译、智能精修中的 AI 补全和整季翻译。开启后会增加模型调用、耗时和可能的费用。只想补全缺失字幕时，请保持「覆盖已有译文」关闭。
- **TMDB 影视背景联动**：填写 TMDB 读取令牌或 API Key 后，自动按视频或字幕文件名匹配影片与分集，将剧情梗概、角色表与 Wikidata 别名作为精翻参考（自定义术语表始终优先）。
- **前季字幕学习 / 翻译记忆库（默认关闭）**：按剧集在本地 SQLite 中沉淀优质前季双语字幕、译名、人物称谓与语风，后续翻译同剧第二季、第三季时按句检索最相关的术语与相似对白交给当前配置的大模型（含本地 Ollama），无需微调、无需额外向量服务或 GPU。

<details>
<summary>📚 展开查看：用第一季字幕辅助第二季翻译（操作示例、隐私说明与成本提示）</summary>

#### 最短操作步骤
1. 打开 **AI 翻译**，将「翻译引擎」设为 **AI 影视精翻 Agent**，展开下方的 **前季字幕学习 / 翻译记忆库**。
2. 点击 **新建**，输入名称（例如 `剧名 · 第一季`；若已关联 TMDB，可勾选绑定剧集 ID 以便跨季自动识别、切剧自动防串库）。
3. 点击 **导入参考字幕**，多选第一季的 `.srt` / `.ass` / `.ssa` / `.vtt` 文件（支持单文件双语、分离的中外文字幕自动按集与时间轴合轴——包含中英文异名分轨文件，或纯中文字幕学习中文风格；也可直接不导入字幕而在空库中手动维护确认术语）。预览配对无误后点击 **开始本地导入**。
4. （可选）点击 **AI 分析学习**，确认预计发送的抽样批次数与模型后，由当前模型自动提取术语、人物称谓、语言风格与冲突译法；随后在 **查看学习结果** 中使用行内编辑直接修改、确认或禁用术语（人工结论在后续重分析时不会被覆盖）。
5. 翻译第二季（单句补全、批量翻译、智能精修 AI 补全或整季翻译）前，勾选 **使用前季翻译记忆** 并选择该记忆库即可；翻译完成后状态提示会显示实际命中的术语与历史例句数。日后翻译第三季可直接复用同一记忆库，切换到其他剧集（包括相近剧名如 `Dark` 与 `Dark Matter`）时会自动精确拦截防串库；即使本地数据库检索异常也会自动降级为常规翻译而不中断任务。

#### 隐私与费用说明
- **完全在本机完成（零 API 费用）**：新建/管理记忆库、导入与合轴预览、去重索引（SQLite FTS5 / 倒排索引）、本地高频专名与标点风格统计、翻译前的按句检索，以及全部编辑核对操作均在本机完成，不联网、不修改也不删除原始字幕文件。数据库保存在 `USER_DATA_DIR/translation_memory/memory.sqlite3`，不记录 API Key。
- **会向当前所选模型发送片段的操作**：
  1. 手动点击 **AI 分析学习** 并二次确认后，按集均匀抽样发送有上限的字幕片段以生成结构化术语与风格建议（使用本地 Ollama 时数据不离开本机；打开面板、切换库或重启程序绝不会自动触发重分析）。
  2. 开启 **使用前季翻译记忆** 并执行 LLM 翻译（或同时开启 **二次审校时参考记忆**）时，仅为当前批次附上命中的精简术语、风格摘要和少量最相似的历史对白（带长度上限，不会拼接整季原文），因此会略微增加每次翻译请求的输入 Token。
- **优先级与防串库**：本次手动填写的术语表 > 记忆库人工确认译名 > 本季临时术语 > 未确认建议；关闭记忆或使用免配置免费引擎时，绝不会查询记忆库或发送参考资料。

</details>

### 🩺 一键智能精修 & 增强双语合轴
- **先体检再修复（支持整体撤销）**：
  - **智能分割长句**：默认使用本地语法和声波分析，保护倒装与快语速台词。智能精修中可单次开启「在线词义对齐」，将候选双语长句的外语分句发送至 Google 翻译。命令面板的批量分割始终在本地执行。
  - **空域语法平衡折行**：预览与 `.ASS` / `.SUP` 导出同源折行，对不宜拆轴的偏长句自动在最佳语法边界插入 `\N` 折为平衡双行。
  - **双人对话自愈**：支持 1:2 / 2:1 双人对话合轴精确直配、单侧双人多句拆配防丢词、跨行错位交接自愈，并自动隔离未翻译的 `♪` 背景歌词行。
  - **一键清洗**：清除中英文听障音效（SDH）、行尾孤立破折号/斜杠与制作组署名，双向拦截纯音效抢占短台词错位，自动修复时间重叠并提示需手动检查的残留，AI 自动补全漏译。
- **多源导入合并**：导入已有双语 `.srt` / `.ass` / `.vtt` 自动拆分中英两栏；两份独立单语字幕按时间轴重叠智能对齐合并；支持粘贴纯文本一键成轴。
  - **按时间重叠（推荐）** 在本地比对两轨对白，搜索约 ±90 秒内的初始时差，支持同时校准帧率漂移和中途剪辑造成的时间跳变。每轨至少需要 8 条可用对白，证据不足时保留原轴。若一份字幕已与视频同步，请选择它作为时间基准。
  - **中英错位核对** 会结合问答、数字和上下文识别相邻错配。短暂重叠的缺译行会单独保留，便于补译。选用「起止误差严格匹配」或「按行号逐句配对」时跳过自动校准和语义纠偏。

### 💿 专业 `.ASS` / `.SRT` 导出 & 蓝光 `.SUP` (PGS) 压制
- **智能导出命名与多规范后缀**：自动按「影片 > 字幕/工程（自动剥离 `.eng` / `.中英双语` 等旧标签）> TMDB 季集片名 > 日期兜底」识别主名并跟随源文件目录，导出与 SUP 弹窗内可实时修改主名、预览完整文件名，并内置「中文标签」「字幕组缩写（`.chs&eng`）」「媒体库规范（`.zh-CN` / Plex / Infuse / Emby）」「与片名同名（无后缀）」4 种风格自动记忆。
- **标准 `.ASS` 导出**：`1920×1080` 标准脚本，长句多行绝不发生中英文重叠。
- **蓝光原盘 `.SUP` (PGS) 图形字幕引擎**：支持 `1080p` / `4K UHD` / `720p`、`23.976`–`59.94 fps`、顶部注释 + 底部双语双窗口偶数对齐 PGS 编码；采用 **`libimagequant` 感知调色板量化**与**全范围 RGB → BT.709 单次转换**（纯白/纯黑描边不发灰、抗锯齿与渐变细腻），并支持本地 `.ass` 整季批量直转 `.sup`，让芝杜、Infuse、Plex、Jellyfin 与蓝光碟机**无需安装字体即可 100% 还原特效**。

<details>
<summary>📌 展开查看：带 <code>\1vc</code> / <code>\1va</code> / <code>\1-7img</code> 特效压制 SUP 的 VSFilterMod 配置说明</summary>

「蓝光 SUP 压制」默认使用 `libass`（已内置全范围色彩还原与 `\1vc` 渐变支持）。如需完整还原 `\1-4vc`、`\1-4va` 渐变透明、`\1-7img` PNG 纹理（自动解析相对路径）等 VSFilterMod 扩展特效，可在同一导出窗口将渲染器切换为 **VSFilterMod · AviSynth+** 并选择 64 位 `VSFilterMod.dll`（当前字幕与批量 ASS 转换均支持）：

1. 安装 [AviSynth+](https://github.com/AviSynth/AviSynthPlus/releases)（保留 64 位运行时）
2. 安装支持 `--enable-avisynth` 的 64 位 FFmpeg：前往 [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) 下载 `ffmpeg-release-full.7z`，或运行 `winget install Gyan.FFmpeg`（可通过 `ffmpeg -demuxers | Select-String avisynth` 验证）
3. 准备 64 位 `VSFilterMod.dll`（如 [Asd-g/AviSynth-VSFilterMod](https://github.com/Asd-g/AviSynth-VSFilterMod/releases) 或 [Selur/VSFilterMod](https://github.com/Selur/VSFilterMod/releases/tag/v5.4.0)）
4. 以上三者须保持相同架构位数（均为 x64）

> 注：PGS (`.sup`) 每个字幕区间输出静态位图，如需保留逐帧位移或淡入淡出动效请直接导出 `.ass`。

</details>

---

## 常用快捷键

在台词输入框内打字时，仍可使用 `F2` 至 `F5` 打轴。使用 `Ctrl + K` 打开命令面板前，请先离开输入框。

| 快捷键 | 功能 |
| :--- | :--- |
| `F2` | 播放 / 暂停 |
| `F3` | 设为本句开始时间 |
| `F4` | 设为本句结束时间并自动跳下一句 |
| `F5` | 单句循环 / 重播 |
| `Ctrl + K` | 打开命令面板（搜功能、`#12` 跳句号、`1:30` 跳时间、搜台词） |

---

## 源码运行与打包

### 打包独立单文件 `.exe`

需要 **Python 3.12**（`requirements-build.txt` 按此版本锁定依赖）：

```bash
pip install -r requirements-build.txt
python tools/build_exe.py 1.9.33
python tools/smoke_test.py dist/EasySubStudio-v1.9.33.exe
```

> `smoke_test.py` 会自动拉起刚编好的 exe 检查窗口就绪、版本号、后端模板、内置字体、字幕处理与正常退出，所有测试数据均写入临时目录。

### 触发 GitHub Actions 自动发版

1. 在 `release-notes/` 下新增对应版本的更新说明（如 `release-notes/v1.9.33.md`，首行 `# 标题` 作为 Release 标题，下载说明与 SHA-256 会自动附带）。
2. 提交到 `main` 并推送版本标签：
   ```bash
   git tag v1.9.33
   git push origin v1.9.33
   ```
   GitHub Actions 会自动在 Windows Runner 上打包并执行烟雾测试，全部通过后自动创建 Release 并上传 `.exe`；带后缀的标签（如 `v1.9.33-beta1`）会自动标记为 Pre-release。
3. 如需先演练，可将分支推送至 `ci/*`：执行完整构建与草稿发布核对，随后自动删除草稿。

---

<details>
<summary>📂 展开查看：项目目录结构与本地回归测试</summary>

### 目录结构
- `app.py`：桌面端窗口容器（`pywebview` Edge WebView2）、后台预热、本地 `Range` 视频流服务与原生文件对话框桥接
- `core/subtitles.py`：SRT/ASS/VTT/TXT 解析、中英拆分、增强双语合轴、标点清洗、智能拆句、平衡折行、6 套字幕组预设与 ASS/SRT 导出引擎
- `core/export_naming.py`：智能导出文件名解析、旧语言/导出标签剥离与多播放器命名风格引擎
- `core/lyrics_fx.py`：歌词特效工坊后端引擎（`\1vc` 四角渐变与节奏 `\t()` 动效标签生成）
- `core/media_ai.py`：FFmpeg 声波峰值提取、专有名词锁定与多引擎双语翻译服务
- `core/motion.py`：视频目标动态追踪与跟随标注轨迹插值
- `core/sup_export.py`：`libass` / `VSFilterMod` 全范围透明渲染 + `libimagequant` 8-bit 感知调色板量化 + 蓝光 HDMV PGS (`.sup`) 双窗口编码器
- `core/tmdb.py`：TMDB / Wikidata 影片信息与角色表检索
- `core/translation_memory.py`：前季字幕本地 SQLite 翻译记忆库（多源合轴导入、FTS5/倒排检索、可选 AI 学习与冲突管理）
- `core/windows_ass_fonts.py`：Windows 本机字体枚举与 ASS 字体回退匹配
- `ui/`：原生 ES 模块前端（无构建步骤），含 `index.html`、`css/`（浅/深色与四套氛围色变量）、`js/`（状态管理、libass 对齐预览、声波时间轴、虚拟台词表、歌词工坊、命令面板）与 `fonts/`（思源黑体/宋体界面子集，SIL OFL 1.1）
- `tools/`：打包（`build_exe.py`）、exe 烟雾测试（`smoke_test.py`）、发布说明生成（`release_notes.py`）与本地回归脚本（`check_layout.py` / `check_merge.py` / `check_sup.py` / `check_tmdb.py`）
- `release-notes/`：各版本更新日志
- `.github/workflows/release.yml`：标签触发自动打包、试运行与 Release 发布工作流

### 本地回归检查
```bash
python tools/check_export_naming.py      # 智能导出命名、标签清洗、多播放器后缀规范与桥接集成
python tools/check_layout.py   # 字幕预设行距、折行与 ASS 导出校验
python tools/check_split.py    # 长短句断点、双语对白对齐与时长保护
python tools/check_review.py   # 导入导出、时间轴、翻译与媒体边界（需带 libass 的 FFmpeg）
python tools/check_agent.py              # 离线模拟译前抽样、跨集译名、上下文补译与错行防护
python tools/check_translation_memory.py # 前季翻译记忆建库、配对、检索、冲突、跨剧隔离与万级基准
node tools/check_editor.mjs              # 编辑冲突、样式撤销与演示稿（Node.js 22.12+）
python tools/check_merge.py    # 双语合轴、双人拆句与智能精修校验
python tools/check_alignment.py # 短片时差、剪辑跳变与帧率漂移、缺译行和相邻错位
python tools/check_sup.py      # 蓝光 SUP 全范围色彩、渐变与调色板量化校验
```

</details>
