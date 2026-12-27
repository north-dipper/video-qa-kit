# Video QA Kit

[English](README.md)　·　[下载 0.4.0](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.4.0)　·　[PyPI](https://pypi.org/project/video-qa-kit/)　·　[审片与补图](docs/review.md)　·　[体检与取帧](docs/probe-frames.md)　·　[比较两版](docs/diff-plan.md)

给做视频的人和 AI 助手用的本地审片工具。遇到一闪而过的白屏，它会把前一帧、当帧和后一帧放在一起。改完再交给它，能按上一版的问题单回到同一位置复查。

![离线报告实截。帆船在第 47 帧和第 49 帧正常显示，第 48 帧整幅变白。](docs/flash-example.png)

**让 AI 审片。** 让 Codex、Claude Code 打开你的项目，或把视频放进能执行命令的 Muse 云电脑。告诉它哪个是初版、哪个是新版，附上[审片技能](skill/SKILL.md)，把这句话发给它。

> 请按说明安装工具，先查初版，再带着问题单对比新版。每处给时间和前后证据，另列原定修改范围外的变化和没查完的地方，保留原片。

只用普通聊天窗口时，也可以把简报和选出的图交给能看图的助手。默认只做本地测量，选装听写功能后可指定本地模型。助手执行命令、看图、听声音和回复仍可能占用额度。

**一行命令试用。** 已装 uv 的电脑，在可写目录运行下面的命令。首次会下载依赖，在支持的平台上自带 FFmpeg。

```sh
uvx --from "video-qa-kit[ffmpeg]" vqa demo
```

打开 `demo/report.html`。四秒示例在第 2 秒闪白一帧，2.6 到 3.4 秒海浪声中断。听完再看 `demo/comparison/report.md` 里的新旧试听链接。海浪声是随包提供的合成环境声。播放器不支持 ALAC 时可直接听报告里的 WAV。加 `--silent` 可复现原版无声示例。加 `--lang en` 出英文报告。要试本地源码，在源码目录把 `video-qa-kit[ffmpeg]` 换成 `.[ffmpeg]`。

**免安装试看**　下载 [video-qa-kit-0.4.0.zip](https://github.com/north-dipper/video-qa-kit/releases/download/v0.4.0/video-qa-kit-0.4.0.zip) 并解压。用读屏软件先听 `example/brief.txt`，或在浏览器打开 `example/report.html` 看原帧。再读 `example/comparison/brief.txt`，核对新版同一位置的结果。

- **一条成片**　检查解码、时间戳、画面异常和声音。拿到带原始帧号和时间的全片拼图。
- **一个疑点**　告诉它哪几帧不对劲，它会把前后帧排在一起，也能按原片像素裁出局部。没排到和没看过的地方分开记。
- **两版视频**　对照旧问题和新版，找出修改范围之外的新变化。可另给两条无损终混，追踪轻微的声音改动。
- **一份可复核的报告**　先听文字简报，再按需要看图、听选段。保留 JSON 供下次复查。

命令行只在本机运行，无需 API 密钥。程序可以测出黑场，黑场是否是有意淡出要由审片人判断。角色变脸、物件突然消失、口型不合拍等内容问题，需要你或能看图、听声音的助手结合证据判断。没有审片记录时，程序不会自动批准交付。

## 实际测到了什么

**技术故障。** [对照测试](cases/README.md)用同一段底片做了八个版本，每版只加一种故障。0.2.0 检出了白闪、黑场、重复帧、掉帧、定格、削波、静音和声音延后 80 毫秒。原底片没有触发告警。测声音延后时提供了同起点的参考终混。实际剪辑里故意留的黑场、定格等仍可能触发提示。

**内容连续性。** 早期的两轮 AI 审片流程（方法 v3）匹配到的标注比直接看均匀抽帧更少。我们从 [Spotlight 数据集](https://huggingface.co/datasets/UBC-ViL/Spotlight-VideoGen-Errors)选了三组提示词、九条短片。两种看法各用 216 个原片帧。表里后两行来自同一份审片记录，区别在于待查项是否纳入评分。

| 审法 | 参与评分的观察 | 匹配到的标注（共 29 条） | 平均 M 分 |
| --- | ---: | ---: | ---: |
| 均匀抽帧直接看 | 14 | 5 | 0.364 |
| 两轮审片，只算确认项 | 1 | 1 | 0.083 |
| 两轮审片，计入待查项 | 8 | 2 | 0.166 |

[Spotlight](https://spotlight-video.github.io/) 的评分程序按时间和描述一一配对，门槛为 0.70。M 分先在每条视频内取过线配对的均分，无匹配记零，再对九条取平均。事后复查发现，直接看图组有一对虽然过线，说的却是不同事件。没配上的观察也得逐条核实。这组小样本无法推算其他视频的准确率。改过取帧和复查方法的 v4 还要用新片盲测。

## 旁白与字幕

手里有一份定稿和一份外挂 SRT，就能查漏行、错字、阅读速度和时间范围，无需先装语音识别。

```sh
vqa review cut.mp4 --subtitles captions.srt --script script.txt --mode speech --out scan
```

想查旁白少念了哪个词，或者字幕比人声慢了多少，可以[启用本地听写](docs/speech.md#中文)。工具独立听成片，再与定稿和字幕对照。可从干声生成字幕草稿，也可对照两次修改。识别有误的地方需要试听。

只查字幕和声音时，`--mode speech` 不安排看图。打开 `scan/brief.txt` 听结论。给了分轨后，详细报告会列出每句人声与背景的音量差。审片助手能用 `record --measured` 登记有测量依据的修改意见，报告注明是否试听。画面上的硬字幕要另查。

改好后可直接用 [`diff --mode speech`](docs/speech.md#两版对照登记) 对照上一份问题单。在同一份报告中确认已修复的字幕时间、登记新发现的漏词，保留还不能判断的部分。

## 从这里开始

日常使用可在独立 Python 环境中运行 `python -m pip install "video-qa-kit[ffmpeg]"`。0.3.0 已修复 FFmpeg 6 检查整体移位的 AAC 音轨时，可能把片尾填充误报成改动的问题。

准备 Python 3.10 或以上版本、FFmpeg 6 或以上版本。内置示例和慢放导出需要带 libx264 的 FFmpeg。下载源码并进入解压后的项目目录，推荐使用独立环境。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
vqa --version
vqa demo --out demo
```

Windows 使用 PowerShell 时，前两条命令换成 `py -m venv .venv` 和 `.\.venv\Scripts\Activate.ps1`。找不到 FFmpeg 时可设置环境变量 `FFMPEG`，值为可执行文件的完整路径。不同系统和 Python 版本的结果见[手动测试记录](https://github.com/north-dipper/video-qa-kit/actions/workflows/check.yml)。

打开 `demo/report.html` 看白屏前后，再读 `demo/comparison/report.md`。对照报告会说明新版同一处的白屏检测是否还会触发。两版都保存在本地。每次审新片时另用空目录。补图和写报告时沿用本次审片目录。

简报先列复核人已判定的修改项，再按优先看、建议看、可后看排序。时间线保持原片顺序。优先级只决定先看哪里，不代替交付判断。`demo`、`probe`、`review`、`diff` 和 `report` 均可选 `--lang en` 或 `--lang zh`，审片人写下的原文保留。

| 复核顺序 | 默认项目 |
| --- | --- |
| 优先看 | 闪白、掉帧、时间戳异常、削波、相对参考音轨偏移超过 5 毫秒 |
| 建议看 | 黑场、定格、静音、多帧重复 |
| 可后看 | 单帧重复 |

复核时 `fix` 排在最前，`decide` 放在建议看，`dismiss` 的依据保留在疑点去向里。没有看过的地方不会自动通过。

## 审自己的片子

```sh
vqa review cut.mp4 --out out
vqa queue out
```

用你的文件替换 `cut.mp4`。先看 `out/brief.txt`，也可以直接打开 `out/report.html`。这一步已经包含体检、证据和概览。没有原始工程也能用。

## 想省下助手的用量

只想知道有没有白闪、掉帧或声音故障，可以直接在终端运行 `vqa review cut.mp4 --mode local --out scan`。不会把任何文件发给模型。请云端助手代为运行命令或总结结果的那几轮对话，仍可能占用它的额度。

| `--mode` | 用途 | 两轮默认计划帧数上限 | 推荐给助手的图片上限 |
| --- | --- | ---: | ---: |
| `local` | 只做本地技术检查 | 不抽看，完整解码 | 0 |
| `quick` | 初筛几个候选镜头 | 64 | 8 |
| `standard` | 日常审片，默认 | 144 | 20 |
| `deep` | 细查动作和局部 | 240 | 40 |
| `pro` | 重要作品另请独立审片人 | 240 | 初审 40，复核 8 |

程序不启动模型或分身。各工作目录独立计数，同一任务有多版时，把总名额分给首审和各次对照，分别用 `--max-images` 限制。图片、文字和音视频各有成本，张数只是控制工作量的办法。

实际看过第一张概览后可用 `vqa record out --source human --seen first/sheet-001.png` 登记。没有其他动作或疑点时直接运行 `vqa focus cut.mp4 --work out`。每批开图前查 `vqa queue out`，看过再登记。两轮计划里的每一帧都看过整幅后，`coverage.complete` 才会变成 true。看不完就保留待查，不能批准。长片按计划看完也可能只覆盖部分帧，简报开头会说明。

换了文件名又担心选错片时，用 `vqa review next.mp4 --previous out --out next-scan`。内容相同就停止重复扫描。要独立复审时用新目录，省略 `--previous`。要把一批图交给助手，可以只给它以下命令导出的目录。

```sh
vqa review cut.mp4 --mode quick --max-images 6 --out quick-check
vqa queue quick-check --limit 2 --out batch-1
```

复制图片不会自动算成已看。查看、补图、看图记录和专业复核的步骤见[用量说明](docs/review.md)。

## 让助手继续

导出随包附带的 `video-review` 技能，选择自己常用的助手。

```sh
vqa skill --out "$HOME/.codex/skills/video-review"
# 或
vqa skill --out "$HOME/.claude/skills/video-review"
```

已有同名技能时，先导出到新的目录进行比较。也可以直接把 [SKILL.md](skill/SKILL.md) 指给助手。请让助手使用装好本工具的 Python 环境，并只给它有权查看的材料。使用外部模型时，它所读的图片或声音可能会交给模型提供方处理。

> 请用 video-review 审这条片子。首轮在 out 里，沿用它的档位。按 queue 分批看图，缺证据就补图。先告诉我影响交付的地方，再告诉我哪些没查完。交一份带证据的报告。

自己操作时按[三步说明](docs/review.md)准备疑点和观看记录。以下命令分别补图、出最终报告、对照新版。

```sh
vqa focus cut.mp4 --work out
vqa queue out
vqa report out
vqa diff cut.mp4 revised.mp4 --issues out --out comparison
```

分享时保留本次命令打印的整个报告目录，里面包含被引用的画面和声音。首次默认导出到 `out/final/`，补登记后再运行会写入 `out/final-2/`，依次递增。只需听结论，可以单独带走 `brief.txt`。程序不会自动删除工作目录或修改原片。

体检没抓到的问题也能登记。单片报告导出前，用 `vqa record out --source human --type visual --subject 字幕 --frames 24 --action fix --reason "最后一个字被切掉" --seen first/sheet-001.png --evidence first/sheet-001.png`，替换成实际看过的证据。已有疑点可加 `--target suspect:s1 spot:1` 一起处理。明确同意交付才用 `vqa record out --approve`。

两版对照先听 `comparison/brief.txt`，再用 `vqa queue comparison` 选图。按对照报告中的编号和实际证据记录复核结果。以下演示有第三版时怎样接着查。

```sh
vqa record comparison --source human --issue issue:1 --verdict fixed --reason "新版字幕末字已完整" --seen pair-00000024-00000024.png --evidence pair-00000024-00000024.png
vqa report comparison
vqa diff revised.mp4 third.mp4 --issues comparison --out next
```

直接传工作目录读取最新记录。指定导出的 `issues.json` 可重放那一次的快照。清单和修订版文件绑定，自动带上未结项和新增检测提示，已修复和已排除的项留在旧报告里。多帧问题可以用一张连续帧拼图复核。看[三版接力](docs/diff-plan.md#三版接力)了解补图和举证。

两版合计 20 张时可给首审 14 张、对照 6 张。遇到静音或削顶，先读[同一时段的新旧电平](docs/diff-plan.md#核对静音与削顶)，再试听。听不了时可用 `--unchecked` 把缺口记进对照报告。

## 范围和验证

- 按解码显示顺序从第 0 帧开始编号。时间段含起点、不含终点。原片摘要用于区分同名剪辑。
- 两版按播放时间对齐。重剪、换序、变速时要人工核对对应位置。像素变化能定位改动，不能单独判断表演或剧情是否正确。
- 抽帧会漏掉短暂异常。实际看过哪些材料由审片人记录。程序核对记录的一致性，不能验证观看行为本身。
- [开发与测试](docs/testing.md)介绍如何从空环境重现检查。运行依赖只有 NumPy 和外部 FFmpeg。HTML 报告不依赖服务器、脚本或在线字体。

## 反馈与后续计划

**平时做剪辑吗？** 欢迎[填一份审片工时对照表](https://github.com/north-dipper/video-qa-kit/issues/new?template=review-time.yml)，说说用了工具还得亲自看什么、听什么，两种审法各漏了什么。只计过一次时间也能填，无需上传视频。

遇到[程序错误、漏报或误报](https://github.com/north-dipper/video-qa-kit/issues/new/choose)可以按类型提交。漏报或误报写清时间和现象就够了，视频可选。这里会公开，请去掉私人素材、凭证和本机路径。

- 让助手在同一份看图名额内组织独立复核，把有分歧的地方单独列出来。
- 用没看过的新片盲测新版取帧方法，固定预算，同时查漏报和误报。

[版本记录](CHANGELOG.md) · [MIT 许可证](LICENSE)
