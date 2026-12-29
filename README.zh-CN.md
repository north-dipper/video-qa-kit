# Video QA Kit

[English](README.md) · [免安装看示例](https://github.com/north-dipper/video-qa-kit/releases/download/v0.4.0/video-qa-kit-0.4.0.zip) · [安装](#安装和试用)

**剪完发现哪一秒闪白、黑屏或断了声音？** 把片子交给它。改完再查一次，就能看到上次的问题修好了没有，哪几秒又有新变化。

**给 AI 用**　让能执行命令的助手打开视频目录，附上这份[审片说明](skill/SKILL.md)，复制这句话给它。

> 用 Video QA Kit 检查初版，再和新版对照。先告诉我哪几秒值得回看、为什么、上次的问题有没有修好，再说哪些没看或没听。保留原片。

**自己用**　装好后，在视频目录把文件名换成自己的，运行一行。

```sh
vqa review "短片.mp4" --mode local
```

打开片子旁边的 `短片.mp4.vqa/report.html` 看标出的时间、前后帧和试听片段。想先听结论，读 `brief.txt`。程序在本地检查，无需模型或 API 密钥。

![示例报告。帆船在第 47 和 49 帧正常，第 48 帧整幅闪白。](docs/flash-example.png)

## 安装和试用

本页对应 0.5.0 源码。上面的 0.4.0 体验包仅供预览，解压后打开 `example/report.html` 即可。

在 Python 3.10 或更新版本的独立环境里，进入解压的源码目录安装。支持的平台会一起装好 FFmpeg。已有 FFmpeg 6 以上版本和 libx264 时，只需 `python -m pip install .`。

```sh
python -m pip install ".[ffmpeg]"
vqa demo
```

四秒示例在第 2 秒闪白，2.6 到 3.4 秒海浪声中断。看 `demo/report.html`，再听 `demo/comparison/brief.txt` 里的修订结果。装有 uv 也可直接在源码目录运行 `uvx --from ".[ffmpeg]" vqa demo`。英文报告加 `--lang en`。

## 改过再查

同一目录按版本号留好原片，依次运行同一条命令。第二版起自动核对紧邻的上一版，读新版目录中的 `brief.txt` 和 `report.md`，不用自己搬问题单。

```sh
vqa review 短片-v1.mp4 --mode local
vqa review 短片-v2.mp4 --mode local
vqa review 短片-v3.mp4 --mode local
```

两版名称不规则时用 `vqa diff 初剪.mp4 定稿.mp4`。先前检查过初剪，它会接上旧片旁的报告。只想单独检查某一版，用 `--out 新目录`。比较依据播放时间，重剪换序后要重新定位。对照只查改动，不能据此批准整片。

## 需要看画面或查字幕时

- **看画面**　去掉 `--mode local`。程序列出带帧号的拼图，短片能放下就全列，长片给概览和事件前后帧。照[复核方法](docs/review.md)登记实际看过的部分。快门闪光可能是有意设计。人物变脸、动作衔接等仍靠人或助手看画面判断。
- **只查外挂字幕和声音**　用 `vqa review 短片.mp4 --mode speech --subtitles 字幕.srt`，不出图。加定稿能查错字，听写、核对旁白和生成字幕草稿才需要[本地语音模型](docs/speech.md#中文)。对照两版外挂文件时明确给出两套材料。
- **给助手**　Codex、Claude Code 或能运行 Python 和 FFmpeg 的云电脑可以在获准的文件夹里执行。用 `vqa skill --out video-review` 取一份说明。只有聊天窗口时可给助手简报和选出的图片。助手看图和回复仍可能消耗额度。

[对照两版](docs/diff-plan.md) · [取指定帧](docs/probe-frames.md) · [复现测试](docs/testing.md) · [更新记录](CHANGELOG.md)

## 实际测到了什么

**技术故障。** [对照测试](cases/README.md)用同一段底片做了八个版本，每版只加一种故障。0.2.0 检出了白闪、黑场、重复帧、掉帧、定格、削波、静音和声音延后 80 毫秒。原底片没有触发告警。测声音延后时提供了同起点的参考终混。实际剪辑里故意留的黑场、定格等仍可能触发提示。

**内容连续性。** 早期的两轮 AI 审片流程（方法 v3）匹配到的标注比直接看均匀抽帧更少。我们从 [Spotlight 数据集](https://huggingface.co/datasets/UBC-ViL/Spotlight-VideoGen-Errors)选了三组提示词、九条短片。两种看法各用 216 个原片帧。表里后两行来自同一份审片记录，区别在于待查项是否纳入评分。

| 审法 | 参与评分的观察 | 匹配到的标注（共 29 条） | 平均 M 分 |
| --- | ---: | ---: | ---: |
| 均匀抽帧直接看 | 14 | 5 | 0.364 |
| 两轮审片，只算确认项 | 1 | 1 | 0.083 |
| 两轮审片，计入待查项 | 8 | 2 | 0.166 |

[Spotlight](https://spotlight-video.github.io/) 的评分程序按时间和描述一一配对，门槛为 0.70。M 分先在每条视频内取过线配对的均分，无匹配记零，再对九条取平均。事后复查发现，直接看图组有一对虽然过线，说的却是不同事件。没配上的观察也得逐条核实。这组小样本无法推算其他视频的准确率。0.5.0 已撤掉这套两轮流程。表中保留原实验结果。
