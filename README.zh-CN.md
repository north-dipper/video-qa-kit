# Video QA Kit

[English](README.md) · [免安装看示例](https://github.com/north-dipper/video-qa-kit/releases/download/v0.5.1/video-qa-kit-0.5.1.zip) · [安装](#安装和试用) · [PyPI](https://pypi.org/project/video-qa-kit/)

**哪一秒闪白了？哪句字幕跟旁白没对上？** Video QA Kit 在本地检查成片，把需要回看的时间、画面和声音列出来。核对旁白需要选装语音模型。

**给 AI 用**　让能执行命令的助手打开视频目录，附上这份[审片说明](skill/SKILL.md)，复制这句话给它。

> 用 Video QA Kit 帮我查一下这条片子。告诉我哪几秒值得回看、为什么，哪些没看或没听。有新版就核对上次的问题。保留原片。

**自己用**　装好后，在视频目录把文件名换成自己的，运行一行。

```sh
vqa review "短片.mp4" --mode local
```

打开片子旁边的 `短片.mp4.vqa/report.html` 看标出的时间、前后帧和试听片段。想先听结论，读同一目录的 `brief.txt`。它会随复核登记更新。程序在本地检查，无需模型或 API 密钥。

![示例报告。帆船在第 47 和 49 帧正常，第 48 帧整幅闪白。](docs/flash-example.png)

## 安装和试用

想先看效果，解压上面的 0.5.1 体验包，打开 `example/report.html`，也可以直接听 `example/brief.txt`。

在 Python 3.10 或更新版本的独立环境里安装。支持的平台会一起装好 FFmpeg。已有 FFmpeg 6 或更新版本和 libx264 时，可以省去 `[ffmpeg]`。

```sh
python -m pip install "video-qa-kit[ffmpeg]==0.5.1"
vqa demo
```

四秒示例在第 2 秒闪白，2.6 到 3.4 秒海浪声中断。看 `demo/report.html`，再听 `demo/comparison/brief.txt` 里的修订结果。装有 uv 也可在可写目录直接运行 `uvx --from "video-qa-kit[ffmpeg]==0.5.1" vqa demo`。英文报告加 `--lang en`。从源码安装时，在源码目录运行 `python -m pip install ".[ffmpeg]"`。

## 改过再查

同一目录按版本号留好原片，依次运行同一条命令。第二版起自动核对紧邻的上一版，读新版目录中的 `brief.txt` 和 `report.md`，不用自己搬问题单。

```sh
vqa review 短片-v1.mp4 --mode local
vqa review 短片-v2.mp4 --mode local
vqa review 短片-v3.mp4 --mode local
```

两版名称不规则时用 `vqa diff 初剪.mp4 定稿.mp4`。先前检查过初剪，它会接上旧片旁的报告。只想单独检查某一版，用 `--out 新目录`。比较依据播放时间，重剪换序后要重新定位。对照只查改动，不能据此批准整片。

### 片尾字幕本来就要停几秒

用 `--mode local` 检查后，在 `短片.mp4.vqa/report.md` 核对时间和编号。假设那段定格是 `probe:2`，可以在检查下一版前写明原因。

```sh
vqa record "短片.mp4.vqa" --source human --dismiss 2 "片尾字幕卡，有意静止"
```

直接读更新后的 `brief.txt`。只排除指定的定格或重复帧，其他提醒保留。比如原来停在 3 到 4 秒，下一版同一段定格从 2.5 秒就开始了，工具会单独报 2.5 到 3 秒。已在对照两版时，用[对照报告的编号](docs/diff-plan.md)。

## 需要看画面或查字幕时

- **看画面**　去掉 `--mode local`。程序列出带帧号的拼图，短片能放下就全列，长片给概览和事件前后帧。照[复核方法](docs/review.md)登记实际看过的部分。快门闪光可能是有意设计。人物变脸、动作衔接等仍靠人或助手看画面判断。
- **只查外挂字幕和声音**　用 `vqa review 短片.mp4 --mode speech --subtitles 字幕.srt`，不出图。加定稿能查错字，听写、核对旁白和生成字幕草稿才需要[本地语音模型](docs/speech.md#中文)。对照两版外挂文件时明确给出两套材料。
- **给助手**　Codex、Claude Code 或能运行 Python 和 FFmpeg 的云电脑可以在获准的文件夹里执行。用 `vqa skill --out video-review` 取一份说明。只有聊天窗口时可给助手简报和选出的图片。助手看图和回复仍可能消耗额度。

[对照两版](docs/diff-plan.md) · [取指定帧](docs/probe-frames.md) · [复现测试](docs/testing.md) · [更新记录](CHANGELOG.md)

## 实际测到了什么

**改版复查。** 我们让同一模型的两个独立助手分别检查同一条合成短片的三版。两边都查对了白闪、黑场和两次修复。用早期 0.5.0 候选版的助手用了 157 秒，看了 24 张图。只用 FFmpeg 和自己写的脚本用了 292 秒，看了 17 张图，列出的循环接缝也更全。后来我们合并了对照图。只有这一组对照，不能据此估算一般项目能省多少时间或额度。

**技术故障。** [对照测试](cases/README.md)用同一段底片做了八个版本，每版只加一种故障。0.2.0 检出了白闪、黑场、重复帧、掉帧、定格、削波、静音和声音延后 80 毫秒。原底片没有触发告警。测声音延后时提供了同起点的参考终混。实际剪辑里故意留的黑场、定格等仍可能触发提示。

**内容连续性。** 早期的两轮 AI 审片流程（方法 v3）匹配到的标注比直接看均匀抽帧更少。我们从 [Spotlight 数据集](https://huggingface.co/datasets/UBC-ViL/Spotlight-VideoGen-Errors)选了三组提示词、九条短片。两种看法各用 216 个原片帧。表里后两行来自同一份审片记录，区别在于待查项是否纳入评分。

| 审法 | 参与评分的观察 | 匹配到的标注（共 29 条） | 平均 M 分 |
| --- | ---: | ---: | ---: |
| 均匀抽帧直接看 | 14 | 5 | 0.364 |
| 两轮审片，只算确认项 | 1 | 1 | 0.083 |
| 两轮审片，计入待查项 | 8 | 2 | 0.166 |

[Spotlight](https://spotlight-video.github.io/) 的评分程序按时间和描述一一配对，门槛为 0.70。M 分先在每条视频内取过线配对的均分，无匹配记零，再对九条取平均。事后复查发现，直接看图组有一对虽然过线，说的却是不同事件。没配上的观察也得逐条核实。这组小样本无法推算其他视频的准确率。0.5.0 已撤掉这套两轮流程。表中保留原实验结果。
