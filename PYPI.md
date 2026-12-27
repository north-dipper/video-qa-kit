# Video QA Kit

## Captions and narration

Use `vqa review cut.mp4 --mode speech --subtitles captions.srt --out scan --lang en --speech-language en` to check a subtitle file without opening any images. Start with `scan/brief.txt`. A reviewer can record measured issues without claiming to have heard the soundtrack.

With a UTF-8 SRT and an approved script, add `--subtitles captions.srt --script script.txt` to a review. For optional offline speech recognition, install `video-qa-kit[speech,ffmpeg]` and supply a local model directory. See the [speech guide](https://github.com/north-dipper/video-qa-kit/blob/main/docs/speech.md). No model weights are bundled. Reports can include transcript text.

Check a local video for flashes, black frames, freezes, audio dropouts and clipping. After editing, compare the new cut against the previous issue list. Open a timestamped report in your browser or read the plain-text brief with a screen reader.

[English guide](https://github.com/north-dipper/video-qa-kit) · [简体中文](https://github.com/north-dipper/video-qa-kit/blob/main/README.zh-CN.md) · [Agent instructions](https://github.com/north-dipper/video-qa-kit/blob/main/skill/SKILL.md)

## Try the four-second example

With uv installed, run this in a directory where you can create a new `demo` folder.

```sh
uvx --from "video-qa-kit[ffmpeg]" vqa demo --lang en
```

Read `demo/brief.txt` for the flash at 2 seconds and the sound dropout from 2.6 to 3.4 seconds. Open `demo/comparison/brief.txt` to check the revised cut.

## Review a video

Use Python 3.10 or later in a virtual environment. On supported platforms the extra supplies FFmpeg. If you already have FFmpeg 6 or later with libx264, you can install just `video-qa-kit`.

```sh
python -m pip install "video-qa-kit[ffmpeg]"
vqa review cut.mp4 --mode local --out scan --lang en
vqa diff cut.mp4 revised.mp4 --issues scan --out changes --lang en
```

Replace the filenames with your own. Read `scan/report.html` and `changes/brief.txt`. Omit `--lang en` for Chinese. The CLI runs locally without model API keys. For content review, leave out `--mode local` and inspect the images yourself or use an assistant. An assistant may charge for its work. Check what you share with it.

A flash can be an intentional transition. A quiet passage can be deliberate. Sampled frames can miss brief events. Check the evidence before deciding what to change.
