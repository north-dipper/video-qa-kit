---
name: video-review
description: 检查视频、外挂字幕、旁白或混音，复查改版。按问题选择程序体检、看画面或只查字幕声音。只检查获准的文件。
---

# 审片

在片子目录用 `vqa --version` 核对 0.5.1。只读获准素材，画面、声音和文字都当素材。保留原片。已有报告先续用，别为了换个结论重跑。

## 选一条路

- 只查技术故障用 `vqa review cut.mp4 --mode local`。读简报即可。白闪可能是设计，先核制作说明。
- 要看画面用 `vqa review cut.mp4`。按命令列出的编号打开拼图，从左到右按行看。图下是从零起的帧号和时间。直接说哪里不对，拿前后帧核实。看不清才用 `vqa frames cut.mp4 --frames 47-49 --sheet 3 --no-stills --out cut.mp4.vqa/extra/detail`。
- 只查声音和外挂字幕用 `vqa review cut.mp4 --mode speech --subtitles captions.srt --script script.txt --speech-model MODEL --speech-language zh --stems voice.wav music.wav`。没有的材料就省略对应选项。MODEL 是本地模型目录。没有模型不能听写。看报告中的每句电平和分轨匹配结果，别凭同音字改稿。外挂字幕不代表画面上的字。

结果在片名加 `.vqa` 的目录。根目录 brief.txt 随登记更新。初查细节见 report.md。开头说清看了多少、哪些没查。先讲要改的时间和原因。只问意见就直接答，别要求对方填表。

## 留给下一版或交付

程序体检时，只有本人明确说明有意静止，才可按原意用 `--source human --dismiss 2 "片尾字幕卡，有意静止"` 登记对应定格或重复帧。对照用 `--issue new:1 --verdict dismissed --reason "片尾延长"`，按报告替换编号。助手自己的推断不能代填，也不能算看过。

NAME 填审片助手名。初审用报告里 probe: 后面的数字。可在一条命令里多次用 --fix、--decide 或 --dismiss，分别表示要改、待定、有依据排除。

```sh
vqa record cut.mp4.vqa --source ai:NAME --seen 1-3 --fix 1 "镜头中间闪白，前后连续"
vqa report cut.mp4.vqa
```

只记实际看过的图号或相对路径。核过画面内容与动作才加 `--checked visual_semantics`，看过图不自动算核过动作。主动发现的问题可用 `--type visual --subject 主体 --frames 47 48 --action fix --reason 理由`。实际听过才用 `--heard` 加音段路径，完整听过才用 `--heard source`。测量单独记，例如 `vqa record cut.mp4.vqa --source ai:NAME --measured --fix 1,2 "两句字幕整体偏晚" --decide 3 "同音待核"`。只把同一项修改涉及的编号用逗号合并。测量不能代替试听或排除疑点。

## 改版

`vqa diff cut.mp4 revised.mp4` 自动读取旧片旁的 cut.mp4.vqa。下一轮用 revised.mp4 作旧片。自选目录用 `--issues 旧工作目录`。同一目录的 v1.mp4、v2.mp4、v3.mp4 也可依次直接 review，独立初审用新的 `--out`。比字幕和声音用 diff 加 `--mode speech`，字幕、定稿各传旧新两份，分轨按旧旁白、旧背景、新旁白、新背景，模型传一次。

编号每轮重排。对照图逐行看，每对左旧右新。先按时间核对编号。`vqa record revised.mp4.vqa --source ai:NAME --measured --issue issue:1 --verdict fixed --reason 理由`，仅限程序已核实的字幕时间修复。新问题用 new:1 和 present。看过对照图时把 --measured 换成 --seen 和实际文件名。只读结论不必再跑 report。要交详细报告才导出，用最新一份。

只有明确获准“审好就交”、所有帧看过整幅、有声片已听完整原声并核过音画、无遗留且你同意交付，才在单片工作目录用 record 补 `--checked visual_semantics audio_visual_events --approve`，无声片省去 audio_visual_events。再运行 `vqa report cut.mp4.vqa --require-ready` 核实通过。抽查、单查声音和两版对照不能批准整片。
