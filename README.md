# Video QA Kit

[简体中文](README.zh-CN.md) · [Download the 0.5.1 sample](https://github.com/north-dipper/video-qa-kit/releases/download/v0.5.1/video-qa-kit-0.5.1.zip) · [Install](#install-and-try-it) · [PyPI](https://pypi.org/project/video-qa-kit/)

Locate flashes, black frames and sound dropouts in a local video. With an optional speech model, check external captions against the narration. Start with the timestamps and inspect the evidence you need.

**With an AI assistant** that can run commands, open the video folder, share the [review skill](skill/SKILL.md) and paste this request.

> Check my video with Video QA Kit. Tell me which seconds to replay, why and what you didn't see or hear. If there's a revision, recheck earlier issues. Leave the originals untouched.

**On your own**, run one command after installation. Replace the filename with yours.

```sh
vqa review "cut.mp4" --mode local --lang en
```

Open `cut.mp4.vqa/report.html` beside the video for timestamps, frames and audio clips. Start with `brief.txt` for a screen-reader summary that updates when you record a decision. The CLI checks files locally without a model or API key.

![The sailboat is visible in frames 47 and 49. Frame 48 is white.](docs/flash-example.png)

## Install and try it

To preview a report without installing, extract the sample above and open `example-en/report.html`.

Use a Python 3.10+ virtual environment. The extra supplies FFmpeg on supported systems. If you already have FFmpeg 6+ with libx264, omit `[ffmpeg]`.

```sh
python -m pip install "video-qa-kit[ffmpeg]==0.5.1"
vqa demo --lang en
```

Open `demo/report.html` for a one-frame flash at 2 seconds and missing waves from 2.6 to 3.4 seconds. Read `demo/comparison/brief.txt` to check the repairs. With uv, run `uvx --from "video-qa-kit[ffmpeg]==0.5.1" vqa demo --lang en` in a writable folder. Omit `--lang en` for Chinese. To install from a source checkout, use `python -m pip install ".[ffmpeg]"` in its root.

## Check your own video

Keep consecutive cuts in one folder. Each review after the first compares with the preceding numbered cut and picks up its latest decisions. Read `brief.txt` and `report.md` in the new cut's folder.

```sh
vqa review cut-v1.mp4 --mode local --lang en
vqa review cut-v2.mp4 --mode local --lang en
vqa review cut-v3.mp4 --mode local --lang en
```

For other names, use `vqa diff old.mp4 new.mp4 --lang en`. It looks for `old.mp4.vqa`. For a separate review use `review` with a fresh `--out DIR`. Comparisons align by playback time. Check reordered shots separately. A comparison cannot approve a whole film.

### Intentional end cards

After a local scan, check the interval and ID in `cut.mp4.vqa/report.md`. If the planned hold is `probe:2`, record it before checking the next cut.

```sh
vqa record "cut.mp4.vqa" --source human --dismiss 2 "Intentional end card"
```

Read the updated `brief.txt`. Only that freeze or duplicate-frame alert is dismissed. If the same freeze starts at 2.5 seconds instead of 3 and ends at 4, the comparison flags 2.5 to 3 seconds. In a comparison use the exact row ID, for example `vqa record cut-v2.mp4.vqa --source human --issue new:1 --verdict dismissed --reason "Longer credits"`. Neither action counts as viewing or approval.

## Other ways to check a cut

- **Look at pictures.** Omit `--mode local` for labelled sheets. Short cuts that fit include every frame. Longer cuts get an overview and event frames. Log only what you inspected. A white flash can be intentional. A reviewer still needs to judge continuity, including changes in faces or movement.
- **Check external captions and sound.** Use `vqa review cut.mp4 --mode speech --subtitles captions.srt --speech-language en --lang en` for a report without images. Add a script to check wording. Transcription and draft subtitle alignment require an [optional local model](docs/speech.md). Supply both sets of files to compare revisions.
- **Work with an assistant.** Use `vqa skill --out video-review` to export the instructions in Chinese. Let Codex, Claude Code or another assistant with command access run the tool in an authorized folder. In a chat with attachments, share a brief and selected frames. Assistant usage can incur charges.

[Review guide in Chinese](docs/review.md) · [Revision details](docs/diff-plan.md) · [Testing](docs/testing.md) · [Changelog](CHANGELOG.md)

## What we have tested

**Revisions.** Two independent assistants using the same model checked three edits of one synthetic clip. Both found the flash, the blackout and both repairs. The assistant using an early 0.5.0 candidate took 157 seconds and opened 24 images. The one using FFmpeg and its own scripts took 292 seconds, opened 17 images and listed more loop boundaries. We then grouped comparison images. This single trial cannot predict time or usage savings on other work.

**Technical faults.** In a [controlled test](cases/README.md), we made eight variants of one clip. Version 0.2.0 flagged the intended defect in each variant and returned no findings on the clean control. We tested a flash, black frames, a duplicate, a drop, a freeze, clipping, silence and an 80 ms audio delay. The delay check used a time-aligned reference mix. A deliberate fade or hold can still trigger a finding on a real edit.

**Visual continuity.** An earlier two-pass AI review (method v3) matched fewer annotations than direct review of evenly sampled frames. We used nine clips across three prompts from the [Spotlight dataset](https://huggingface.co/datasets/UBC-ViL/Spotlight-VideoGen-Errors). Each approach used 216 source frames in total. The two guided rows score the same review with different inclusion rules.

| Review | Observations scored | Matches out of 29 annotations | Mean M |
| --- | ---: | ---: | ---: |
| Direct, evenly sampled | 14 | 5 | 0.364 |
| Guided, confirmed only | 1 | 1 | 0.083 |
| Guided, including uncertain observations | 8 | 2 | 0.166 |

The [Spotlight](https://spotlight-video.github.io/) scorer pairs observations by timing and description. We used a 0.70 threshold. M averages qualifying pair scores per clip, with zero for no matches, then averages across clips. One baseline match linked different events on inspection. Unmatched observations also need review. These pilot counts cannot establish general accuracy. Version 0.5.0 removes the two-pass workflow. The table preserves the original results.
