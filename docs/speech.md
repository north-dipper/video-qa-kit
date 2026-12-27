# Captions and narration · 旁白与字幕

[中文](#中文)

## Check a cut

Start with a UTF-8 SRT and a plain-text script. Reports include text from your files and, if enabled, the recognized words. Keep them private when reviewing sensitive material. These checks read the supplied SRT. Inspect burned-in or embedded subtitles on screen separately.

```sh
vqa review cut.mp4 --subtitles captions.srt --script script.txt --speech-language en --lang en --mode speech --out text-check
```

Read `text-check/brief.txt` first. The script is optional. SRT alone checks cue bounds and reading speed. The default limit is 17 letters or digits per second for English and 8 for Mandarin, excluding spaces and punctuation. Override with `--max-cps 12`. These are adjustable screening thresholds. Check the intended audience and delivery style.

## Add offline recognition

Install in a virtual environment with Python 3.10 or newer. The optional FFmpeg extra can be omitted when a working FFmpeg binary is already available. Download weights once on a connected machine or bring a local copy. The following example uses the [multilingual small model](https://huggingface.co/Systran/faster-whisper-small) at a fixed revision.

```sh
python -m pip install "video-qa-kit[speech,ffmpeg]"
python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small', revision='536b0662742c02347bc0e980a01041f333bce120', local_dir='speech-model', allow_patterns=['config.json','model.bin','tokenizer.json','vocabulary.txt'])"
```

The following commands use that folder offline. The recognizer uses CPU int8. No API key is needed. Use `--speech-language en` for English speech or `zh` for Mandarin. Select the report language separately with `--lang en` or `zh`. Without the local model, the report lists unverified checks. A missing or incomplete directory supplied explicitly is an input error.

```sh
vqa align voice.wav --script script.txt --speech-model speech-model --speech-language en --out timing
vqa review cut.mp4 --subtitles captions.srt --script script.txt --speech-model speech-model --speech-language en --lang en --out check
```

For alignment, start with short sentences on separate lines. The tool also splits at sentence endings. Inspect `alignment.json`. Timings are estimates. A multi-character recognition unit is divided proportionally and marked `estimated`. Unmatched text has null timing. If a line doesn't match, timings overlap, or the subtitles would not fit, exit 3 preserves the alignment for review. Correct the recording or script as appropriate and use a new output directory. A successful run adds `draft.srt` and `timeline.json`. Cues last at least a second, with up to two lines of 16 full-width characters or 32 narrow characters each. Pass `--timeline timing/timeline.json` to a guided review of the matching edit. Rebuild after retiming.

Recognition uses the first audio track and does not receive the script or captions. Review compares ordered text across the whole cut, ignoring case and punctuation. Repeated phrases, names, homophones, numbers, script variants and music can mislead the recognizer. Listen to the WAV evidence. Start or end offsets over 0.3 seconds are flagged. Recheck unmatched cues by ear. The tool processes the complete decoded track in memory, so start with short clips.

Optionally add `--stems voice.wav background.wav`. Use synchronized stems covering the whole edit at their actual mix levels. In a 400 ms window with at least 120 ms of active voice, a background level at or above the voice RMS is a prompt to listen. This cannot determine intelligibility or recover isolated sources from a mix.

## Work without pictures

Use `review --mode speech` for an audio and external-caption assignment. It reads video timestamps, generates no images, and skips the visual checks. No focus pass or approval is available. Read `brief.txt` for scope, then `report.md` for the full normalized transcript, measurements, excerpts and probe IDs. A full review with the same inputs also supports measurement receipts. The detector-only `local` mode does not accept receipts.

```sh
vqa review cut.mp4 --mode speech --script script.txt --subtitles captions.srt --speech-model speech-model --speech-language en --lang en --stems voice.wav music.wav --out dialogue
vqa record dialogue --source human --measured --probe probe:1 probe:2 --action fix --reason "Shift these two late cues earlier."
vqa report dialogue
```

Use actual IDs, source (`human`, `engineering` or `ai:MODEL`) and reason. The example assumes two measured late cues. Group only a single change, such as several offsets, the timing and speed of the same cue, or overlapping mix findings. The brief counts one change, while diff can recheck every affected cue. Keep unrelated changes separate. Use `decide` for uncertain evidence. Measurements cannot dismiss an alert, certify playback or approve delivery. Only log `--heard` after listening. To extract the whole track, use `vqa frames cut.mp4 --audio --no-stills --out dialogue/extra/sound`.

The stem check compares voice plus background against the first audio stream at 16 kHz mono. It flags residual power above 1% of export power across the cut or in a half-second window, subject to noise floors of −70 and −60 dBFS respectively. This is an approximate diagnostic. Different gain, mastering or latency can fail this test. Resolve a mismatch before acting on stem attribution. Where timings are available, compare RMS over active 10 ms bins. With three or more eligible lines, a voice level at least 8 dB below the median gets a separate alert.

With a local model, expected text and consistent stems, the tool independently transcribes the voice track. A recovered sentence can help locate a mix issue. A missing word in both readings plus a quiet gap of at least 200 ms at or below −60 dBFS supports a request to check the source take. Transcription alone cannot prove a spoken mistake. Mandarin hints use a [subset of Unicode 16 Unihan readings](../vqa/mandarin.txt) with the Unicode license included. Single-character same-sound substitutions and tone differences stay visible at lower priority. Unknown and ambiguous readings stay unclassified.

In a picture review, the tool sets aside likely subtitle transitions only when both SRT edges match opposite, similarly shaped steps in the lower picture. Inspect `detector.caption_steps` for the frame numbers. This heuristic cannot read burned-in text or rule out a simultaneous visual error.

## Compare revisions

```sh
vqa diff cut.mp4 revised.mp4 --mode speech --issues check --subtitles captions.srt revised.srt --script script.txt script.txt --speech-model speech-model --speech-language en --lang en --out changes
```

If comparing stems, append `--stems old-voice.wav old-bed.wav new-voice.wav new-bed.wav`. Supply files in old/new order. Keep the approved script the same unless the brief changed. Read `changes/brief.txt` for all caption edits. An identical shift across cues is summarized once. See `report.md` and `diff.json` for individual timings. Text changes may be intentional. Recheck speech and subtitle issues before marking them fixed. Use a fresh review without `--previous` when sidecar files change.

Where both stems match the export, review aligns the voice stem even when the mix transcript looks correct. When two timing estimates differ by more than 0.3 s, inspect the reported discrepancy before retiming. Timing verdicts only cover the supplied SRT. For comparisons, the program can reuse recognition in phrases with identical input samples on the same clock. It compares decoded 16 kHz mono samples around the phrase. Reusing mix text additionally requires unchanged background and exported audio there. Check the raw alternatives in `diff.json` under `speech.new.reused`.

Use the IDs actually listed in `changes/report.md`. For example, if two prior timing measurements were reproduced and fixed, and a new omission is supported by both transcripts and a gap in the isolated voice, record both decisions in the comparison.

```sh
vqa record changes --source human --measured --issue issue:1 issue:2 --verdict fixed --reason "Both caption timings now match the read."
vqa record changes --measured --issue new:1 --verdict present --reason "Both transcripts omit the word and the isolated voice is silent here. Check the source take."
vqa report changes
```

A measured decision cannot override an unconfirmed repair. Use `unconfirmed` for ambiguous evidence and keep homophone questions separate. Give the next comparison `--issues changes`. When no alerts require decisions, you can still log scope with `vqa record dialogue --source human --unchecked "No listening or picture review"` and run `vqa report dialogue`.

If a delivery brief specifies integrated loudness, supply `--target-lufs -16` to review, replacing the number with the requested target. Read the projected true peak before changing gain. [Apple Podcasts](https://podcasters.apple.com/support/893-audio-requirements) is one example of a destination with its own audio guidance. No platform target is assumed.

## 中文

**只查字幕。** 提供 UTF-8 的外挂 SRT。加上纯文本定稿可查少字、多字和错字。默认每秒超过 8 个汉字或 17 个英文字母就会提示，不计空格和标点。按内容和读者调整 `--max-cps`。内嵌或烧录的字幕仍需看画面，程序不会自动读出画面中的文字。

```sh
vqa review cut.mp4 --subtitles captions.srt --script script.txt --mode speech --out text-check
```

**加上旁白。** 在独立 Python 环境运行上面 [Add offline recognition](#add-offline-recognition) 的两行安装和下载命令。也可以从另一台机器复制完整的本地模型目录。听写用 CPU，模型准备好后不需要联网或 API 密钥。只装基础包时，没做的检查会列为未查。指定的模型目录有误时会报错。中文旁白用 `--speech-language zh`，英文用 `en`。报告语言另用 `--lang` 设置。

```sh
vqa align voice.wav --script script.txt --speech-model speech-model --speech-language zh --out timing
vqa review cut.mp4 --subtitles captions.srt --script script.txt --speech-model speech-model --speech-language zh --out check
vqa diff cut.mp4 revised.mp4 --mode speech --issues check --subtitles captions.srt revised.srt --script script.txt script.txt --speech-model speech-model --speech-language zh --out changes
```

1. 对轴用干声，一行一句，句末标点也会切分。先看 `alignment.json`。识别器一次给多个字的时间时，字内按等分估算，标记 `estimated`。未匹配的字不填时间。文字、时段或排版有冲突时退出码为 3，保留对轴结果，核实后换新目录重跑。成功时输出 `draft.srt` 和 `timeline.json`。字幕至少显示一秒，每条最多两行，每行最多 16 个全角字符。在同时间线的引导审片中可传 `--timeline timing/timeline.json`。
2. 审片时程序直接听成片第一条音轨，听写时不提供定稿和字幕。起止时间相差超过 0.3 秒会提示。先听 `brief.txt`，再听相应的 WAV。重复句、同音字、繁简、专名、数字和配乐都可能干扰识别。整条音轨在内存中处理，建议先用短片。报告含识别文字，分享前检查内容。
3. 有分轨时加 `--stems voice.wav background.wav`。按实际混音音量导出，同起点、同片长。每 400 毫秒至少有 120 毫秒人声活动时，背景有效电平达到或超过人声会提示试听。听不听得清还要实际听。
4. 两版对照按旧、新顺序提供文件。定稿没变时同一路径填两次。分轨按旧旁白、旧背景、新旁白、新背景传四个文件。简报覆盖所有字幕改动，整体等量移动时合成一句。每条时间见 `report.md` 和 `diff.json`。字幕和人声问题要复核后再判修复。外挂文件变化后若要重做初审，另开目录并省略 `--previous`。

### 不看图也能交字幕和声音意见

```sh
vqa review cut.mp4 --mode speech --subtitles captions.srt --script script.txt --speech-model speech-model --stems voice.wav music.wav --out dialogue
vqa record dialogue --source human --measured --probe probe:1 probe:2 --action fix --reason "这两条字幕整体偏晚，起止时间一起提前。"
vqa report dialogue
```

示例假设前两条都是偏晚的字幕。用 `report.md` 里的实际编号、审片者身份和理由。多条偏移、同一条字幕的读速和时长、同一段的混音问题可分别合并为一项修改，逐条测量仍会带入两版对照。纯听写分歧留待核实或记 `--action decide`。测量不会登记为试听，不能据此排除问题或批准交付。完整原声可用 `vqa frames cut.mp4 --audio --no-stills --out dialogue/extra/sound` 取出。只有真听过才能另记 `--heard`。

先读 `brief.txt`，再看详细报告中的听写全文与每句音量。分轨相加后与成片按 16 千赫单声道比较，全片或半秒内残差功率超过成片的百分之一时会提示，噪声门限分别为 −70、−60 dBFS。音量、母带处理和延时都会影响结果。若不匹配，先核分轨和版本。至少三句可测时，某句人声比中位值低 8 分贝及以上会单列。

提供文字与本地模型且分轨匹配时，程序会独立听写旁白分轨。能定位的句子优先用分轨时间，和成片相差超过 0.3 秒时只标时间来源不一致。原声能识别而混音认不出，先查混音。两轨都缺词且对应人声段连续至少 200 毫秒不高于 −60 dBFS，可建议复查原录音。单靠听写不能认定念错。普通话单字提示采用 [Unicode 16 部分读音资料](../vqa/mandarin.txt)，常用读音相同和声调不同的候选都保留，排在后面，逐条登记。

指定了响度目标时才给 review 加 `--target-lufs -16`，数字换成实际要求。简报会估算直接调整后的真峰值，注意削波风险。各平台要求有别，工具不假定统一标准。

### 两版对照登记

只核声音和外挂字幕用 `diff --mode speech`。按实际编号登记，下面示例假定两条时间偏差已被程序核准修复，又查出一处新漏词。证据不足选 unconfirmed，不能强行签收。没有问题也能用 `vqa record dialogue --source human --unchecked "没有试听，画面没审"` 记录范围，再用 `vqa report dialogue` 导出。

```sh
vqa record changes --source human --measured --issue issue:1 issue:2 --verdict fixed --reason "两条时间偏差已回到阈值内。"
vqa record changes --measured --issue new:1 --verdict present --reason "成片和分轨听写都缺词，分轨对应处静音，需检查原录音。"
vqa report changes
```

下一版对照用 `--issues changes`。两次识别以各自实际音频为准。在相同播放位置，人声分轨送入识别器的 16 千赫单声道采样连同前后余量都相同的短句，可沿用上版听写。成片听写还要同时核对背景和成片的采样。变化的片段仍单独识别。被替换的原始结果保留在 `diff.json` 的 `speech.new.reused`。

完整画面审片时，字幕进出场的两个时间点都要与画面下方位置和形状相符、明暗方向相反的变化配对，才会单列到 `detector.caption_steps`。这只是筛查线索。核对画面文字或同一时刻的其他动作仍需看图。
