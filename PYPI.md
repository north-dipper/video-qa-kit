# Video QA Kit

Find flashes, black frames and audio dropouts in local video. Recheck the next edit against the earlier issues. Start with a plain-text brief and open the evidence for the seconds that matter.

[English guide](https://github.com/north-dipper/video-qa-kit) · [简体中文](https://github.com/north-dipper/video-qa-kit/blob/main/README.zh-CN.md) · [Agent instructions](https://github.com/north-dipper/video-qa-kit/blob/main/skill/SKILL.md)

## Review one cut

With uv installed, replace the filename and run in a writable directory.

```sh
uvx --from "video-qa-kit[ffmpeg]" vqa review "cut.mp4" --mode local --lang en
```

Read `cut.mp4.vqa/brief.txt` or open `cut.mp4.vqa/report.html` beside the video. Omit `--lang en` for Chinese. The CLI runs locally without model API keys. To preview a four-second example instead, run `uvx --from "video-qa-kit[ffmpeg]" vqa demo --lang en` and open `demo/report.html`.

## Compare revisions

For repeated use, install in a Python 3.10+ virtual environment. The extra supplies FFmpeg on supported platforms. If FFmpeg 6+ with libx264 is on PATH, install just `video-qa-kit`.

```sh
python -m pip install "video-qa-kit[ffmpeg]"
vqa review v1.mp4 --lang en
vqa review v2.mp4 --lang en
```

Open `v2.mp4.vqa/brief.txt`. The two files must be in the same folder. For other names use `vqa diff old.mp4 new.mp4 --lang en`. A comparison checks changes by playback time. A reviewer still needs to judge deliberate effects and retimed shots.

For picture review, inspect the numbered sheets yourself or give your assistant the instructions exported by `vqa skill --out video-review`. Only record what you saw and heard. An assistant may charge for its work.

For external captions use `--mode speech --subtitles captions.srt --speech-language en`. Transcription and subtitle alignment use an [optional local speech model](https://github.com/north-dipper/video-qa-kit/blob/main/docs/speech.md). No weights are bundled.
