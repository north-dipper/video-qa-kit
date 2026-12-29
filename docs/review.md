# 看片和留意见

只想找到异常时间，用 `vqa review cut.mp4 --mode local`。打开 `cut.mp4.vqa/report.html`，按时间看可疑画面、听声音即可。要逐条登记复核结果时，按下面的方式从画面或声音开始。

## 有意静止的片尾

程序体检后，在 `report.md` 找到时间对应的编号。比如 `probe:2` 是故意停住的字幕卡，自己确认创作意图后，运行 `vqa record cut.mp4.vqa --source human --dismiss 2 "片尾字幕卡，有意静止"`。这条命令仅适用于定格和重复帧。简报会说明依据，观看和试听次数都不增加，不能批准交付。登记后再跑下一版，保留旧片和它的工作目录。

只能排除已检测到的整条提醒。如果同一条里还夹着意外卡顿，先保留它。不能预先设置某个时段一律免检。

## 看画面

```sh
vqa review cut.mp4
```

命令会列出问题编号、时间、原因和拼图路径。图按行排列，每格下方是从零开始的原片帧号和播放时间。全片最多列九张概览拼图，横片每张最多 16 帧，竖片最多 10 帧。长片优先保留分散取样和检测事件附近的画面。所有初审结果在 `cut.mp4.vqa` 目录，读 `brief.txt` 和 `report.md` 了解检查范围。

看过哪些图就登记哪些。下面假设看过第 1 到 3 张，找到报告中的 `probe:1` 和 `probe:2`，一项要改，另一项有制作说明支持。实际使用时替换编号、理由和身份，助手用 `ai:模型名`。几个判断可一次登记。任一条缺证据，整次写入取消。

```sh
vqa record cut.mp4.vqa --source human --seen 1-3 --fix 1 "镜头中间闪白" --dismiss 2 "脚本指定这里淡出到黑场"
vqa report cut.mp4.vqa
```

证据不足时保留提示，或用 `--decide 编号 理由` 登记待定。来源、看过的图和听过的音段会累积，后续登记不必重填。登记成功就能读工作目录的 `brief.txt`，有变化时旧简报保存在 `history/`。要完整报告再运行 `vqa report`，依次导出到 `final/`、`final-2/` 等目录。根目录的网页和问题文件保留初审数据。用 `--review` 另看一份记录时不会替换当前简报。要[复查下一版](diff-plan.md)，直接给旧工作目录即可。

## 自己看到的问题

初审拼图里看不清的地方，才单独取[指定帧](probe-frames.md)。假设问题发生在第 47、48 帧，先运行取帧命令，看过导出的图再运行第二条。

```sh
vqa frames cut.mp4 --frames 46-49 --sheet 4 --no-stills --out cut.mp4.vqa/extra/detail
vqa record cut.mp4.vqa --source human --seen extra/detail/sheet-001.png --type visual --subject "右侧台灯" --frames 47 48 --action fix --reason "固定机位下灯座忽然移动"
vqa report cut.mp4.vqa
```

每次用 `extra/` 下的新目录。保留原始索引和媒体，程序会核对来源、时间和帧号。登记时如需限定证据，用 `--evidence` 列出实际看过或听过的相对路径。

## 字幕和声音

[只查旁白、混音和外挂字幕](speech.md#中文)可用 `--mode speech`。纯测量用 `--measured` 单独登记。听过的音段用 `--heard` 加报告列出的 WAV 相对路径。完整听过原声才可填 `--heard source`。画面、试听和程序测量分别统计。

## 交付

只要还有整幅帧没看，简报开头就会说明范围。所有抽样图都看完也可能只看了片子的一部分。读程序结果时，`coverage.sample_complete` 表示样本已看完，`coverage.complete` 表示所有原片帧都看过整幅。交付仍以 `decision` 为准。裁切图、慢放片段不能代替逐帧整幅记录。可用 `vqa frames cut.mp4 --sheet 4 --no-stills --out cut.mp4.vqa/extra/all` 取全部原片帧，按实际查看的拼图路径登记。长片可能占用大量空间。

看完全片只说明有观看记录。核实内容和动作后再加 `--checked visual_semantics`。只有明确要求把关交付，原片整幅帧全部看过、内容核过、疑点处理完才用 `--checked visual_semantics --approve`。有声片还要听完原声并核过音画，填 `--heard source --checked visual_semantics audio_visual_events --approve`。在已登记的单片目录运行 `vqa report cut.mp4.vqa --require-ready`，保存报告后，获准交付返回 0，仍待复核返回 3。技术体检、声音专项和两版对照都不能批准整片。

保留原片和工作目录一起复查。报告包含选帧、试听片段、字幕或听写文字，分享前挑出需要给对方的部分。
