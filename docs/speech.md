# Captions and narration · 旁白与字幕

[中文](#中文)

## Check a cut

Start with a UTF-8 SRT and a plain-text script. Reports include text from your files and, if enabled, the recognized words. Keep them private when reviewing sensitive material. These checks read the supplied SRT. Inspect burned-in or embedded subtitles on screen separately.

```sh
vqa review cut.mp4 --subtitles captions.srt --script script.txt --speech-language en --lang en --mode local --out text-check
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

## Compare revisions

```sh
vqa diff cut.mp4 revised.mp4 --issues check --subtitles captions.srt revised.srt --script script.txt script.txt --speech-model speech-model --speech-language en --lang en --out changes
```

If comparing stems, append `--stems old-voice.wav old-bed.wav new-voice.wav new-bed.wav`. Supply files in old/new order. Keep the approved script the same unless the brief changed. Read `changes/brief.txt` for the first differences, `report.md` and `diff.json` for the rest. Text changes may be intentional. Recheck speech and subtitle issues before marking them fixed. Use a fresh review without `--previous` when sidecar files change.

## 中文

**只查字幕。** 提供 UTF-8 的外挂 SRT。加上纯文本定稿可查少字、多字和错字。默认每秒超过 8 个汉字或 17 个英文字母就会提示，不计空格和标点。按内容和读者调整 `--max-cps`。内嵌或烧录的字幕仍需看画面，程序不会自动读出画面中的文字。

```sh
vqa review cut.mp4 --subtitles captions.srt --script script.txt --mode local --out text-check
```

**加上旁白。** 在独立 Python 环境运行上面 [Add offline recognition](#add-offline-recognition) 的两行安装和下载命令。也可以从另一台机器复制完整的本地模型目录。听写用 CPU，模型准备好后不需要联网或 API 密钥。只装基础包时，没做的检查会列为未查。指定的模型目录有误时会报错。中文旁白用 `--speech-language zh`，英文用 `en`。报告语言另用 `--lang` 设置。

```sh
vqa align voice.wav --script script.txt --speech-model speech-model --speech-language zh --out timing
vqa review cut.mp4 --subtitles captions.srt --script script.txt --speech-model speech-model --speech-language zh --out check
vqa diff cut.mp4 revised.mp4 --issues check --subtitles captions.srt revised.srt --script script.txt script.txt --speech-model speech-model --speech-language zh --out changes
```

1. 对轴用干声，一行一句，句末标点也会切分。先看 `alignment.json`。识别器一次给多个字的时间时，字内按等分估算，标记 `estimated`。未匹配的字不填时间。文字、时段或排版有冲突时退出码为 3，保留对轴结果，核实后换新目录重跑。成功时输出 `draft.srt` 和 `timeline.json`。字幕至少显示一秒，每条最多两行，每行最多 16 个全角字符。在同时间线的引导审片中可传 `--timeline timing/timeline.json`。
2. 审片时程序直接听成片第一条音轨，听写时不提供定稿和字幕。起止时间相差超过 0.3 秒会提示。先听 `brief.txt`，再听相应的 WAV。重复句、同音字、繁简、专名、数字和配乐都可能干扰识别。整条音轨在内存中处理，建议先用短片。报告含识别文字，分享前检查内容。
3. 有分轨时加 `--stems voice.wav background.wav`。按实际混音音量导出，同起点、同片长。每 400 毫秒至少有 120 毫秒人声活动时，背景有效电平达到或超过人声会提示试听。听不听得清还要实际听。
4. 两版对照按旧、新顺序提供文件。定稿没变时同一路径填两次。分轨按旧旁白、旧背景、新旁白、新背景传四个文件。简报先读前几处差异，完整记录在 `report.md` 和 `diff.json`。字幕和人声问题要复核后再判修复。外挂文件变化时另开审片目录，省略 `--previous`。
