# Video QA Kit

[简体中文](README.zh-CN.md) · [Download 0.4.0](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.4.0) · [PyPI](https://pypi.org/project/video-qa-kit/) · [Review guide in Chinese](docs/review.md) · [Agent skill](skill/SKILL.md)

Find a one-frame flash, see exactly where it happened, and check the same moment after the next edit. Video QA Kit scans local video and audio, collects evidence by frame number, and builds an offline report. Review it yourself or give selected frames to an assistant. The CLI keeps media local. The optional speech check runs a model from a directory you provide.

**Using an assistant?** Open the folder with both cuts in Codex or Claude Code, or put them in a cloud workspace that can run Python and FFmpeg. Give your assistant the [review instructions](skill/SKILL.md) and tell it which version came first. For example:

> Check the first cut, then compare the second cut against its findings. Show the timestamp and before/after evidence for each issue. Flag any additional changes and tell me what you couldn't check. Leave the videos untouched.

The command runs locally in that workspace. Your assistant may charge for its own work. For a chat that can only open attachments, share the short report and selected frames. The skill is in Chinese. Use `--lang en` for English reports in the current source. Reviewer notes retain their original language.

![The sailboat is visible in frames 47 and 49. Frame 48 is white.](docs/flash-example.png)

**Try the report without installing anything.** Download [video-qa-kit-0.4.0.zip](https://github.com/north-dipper/video-qa-kit/releases/download/v0.4.0/video-qa-kit-0.4.0.zip). Extract it and open `example-en/report.html` or read `example-en/brief.txt` with a screen reader. Open `example-en/comparison/brief.txt` to check the same flash and audio dropout in the revised cut.

## Try it with uv

With uv installed, run in any writable folder.

```sh
uvx --from "video-qa-kit[ffmpeg]" vqa demo --lang en
```

The first run downloads dependencies, including a bundled FFmpeg on supported platforms. Open `demo/report.html` and `demo/comparison/report.md`. If the directory exists, add `--out another-demo`. To run from the source directory, replace `video-qa-kit[ffmpeg]` with `.[ffmpeg]`.

## What we have tested

**Technical faults.** In a [controlled test](cases/README.md), we made eight variants of one clip. Version 0.2.0 flagged the intended defect in each variant and returned no findings on the clean control. We tested a flash, black frames, a duplicate, a drop, a freeze, clipping, silence and an 80 ms audio delay. The delay check used a time-aligned reference mix. A deliberate fade or hold can still trigger a finding on a real edit.

**Visual continuity.** An earlier two-pass AI review (method v3) matched fewer annotations than direct review of evenly sampled frames. We used nine clips across three prompts from the [Spotlight dataset](https://huggingface.co/datasets/UBC-ViL/Spotlight-VideoGen-Errors). Each approach used 216 source frames in total. The two guided rows score the same review with different inclusion rules.

| Review | Observations scored | Matches out of 29 annotations | Mean M |
| --- | ---: | ---: | ---: |
| Direct, evenly sampled | 14 | 5 | 0.364 |
| Guided, confirmed only | 1 | 1 | 0.083 |
| Guided, including uncertain observations | 8 | 2 | 0.166 |

The [Spotlight](https://spotlight-video.github.io/) scorer pairs observations by timing and description. We used a 0.70 threshold. M averages qualifying pair scores per clip, with zero for no matches, then averages across clips. One baseline match linked different events on inspection. Unmatched observations also need review. These pilot counts cannot establish general accuracy. The revised method (v4) still needs a fresh blind test.

## Captions and narration

Have a script and an SRT file? Check reading speed and compare the text locally, even without a speech model.

```sh
vqa review cut.mp4 --subtitles captions.srt --script script.txt --mode speech --lang en --speech-language en --out scan
```

For speech timing or a missing spoken word, [set up the optional local recognizer](docs/speech.md). It listens to the exported mix without seeing your script. The report distinguishes a measured timing offset from a possible transcription error. You can also generate a draft SRT from a narration track and compare caption revisions.

Read `scan/brief.txt` first. Speech mode queues zero images and leaves picture review open. With aligned voice and background stems, the detailed report shows relative levels by line. An assistant can use `record --measured` to cite measurements without claiming playback. Check burned-in captions separately.

After editing, use [`diff --mode speech`](docs/speech.md#compare-revisions) to confirm corrected caption timing and record new speech problems in the same comparison.

## First run

For a reusable install, run `python -m pip install "video-qa-kit[ffmpeg]"` in a virtual environment. Version 0.3.0 fixes a false alert near the end of shifted AAC tracks under FFmpeg 6.

Install Python 3.10+ and FFmpeg 6+ with libx264. In the extracted source directory run the commands below. Set `FFMPEG` to the executable path if needed.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
vqa --version
vqa demo --out demo --lang en
```

On Windows, replace the first two commands with `py -m venv .venv` and `.\.venv\Scripts\Activate.ps1` in PowerShell. See the [manual test matrix](https://github.com/north-dipper/video-qa-kit/actions/workflows/check.yml) for results by OS and Python version.

In the four-second demo, frame 48 turns white at 2 s and the water goes quiet at 2.6–3.4 s. Both effects disappear in the second cut. Listen to the WAV excerpts in the report, even if your player cannot decode the lossless ALAC track. Nothing plays automatically. Add `--silent` for the original picture-only exercise. The water sound is generated ambience, bundled with the package.

| Review order | Default events |
| --- | --- |
| Check first | White flashes, missing frames, timestamp issues, clipping, reference offsets above 5 ms |
| Review | Black frames, freezes, silence, repeated sequences |
| Lower priority | A single repeated frame |

A reviewer can request a fix, defer the decision or dismiss a finding with evidence. Priority alone never certifies a cut.

## Check your own video

Replace `cut.mp4` with your source file. Use a fresh output folder for each cut. Keep that folder for the rest of the review.

```sh
vqa review cut.mp4 --out out --lang en
vqa queue out
```

Read `out/brief.txt` or open `out/report.html`. The queue lists the next images to inspect. For a quick check with a smaller allowance, try a separate workspace.

```sh
vqa review cut.mp4 --mode quick --max-images 6 --out quick-check
vqa queue quick-check --limit 2 --out batch-1
```

## Control what you send to an assistant

The CLI never starts a model. Use `vqa review cut.mp4 --mode local --out scan` for local measurements without an image review. If an assistant runs the command, that conversation can still consume quota.

| Mode | Default frame limit | Primary images | Independent images |
| --- | ---: | ---: | ---: |
| local | technical scan only | 0 | 0 |
| quick | 64 | 8 | 0 |
| standard (default) | 144 | 20 | 0 |
| deep | 240 | 40 | 0 |
| pro | 240 | 40 | 8 |

`--budget` limits unique planned frames. Use `--max-images` to lower the combined image allowance. These are per workspace. Repeated calls, text, audio, video and the provider's image scaling affect actual consumption. The CLI cannot enforce an account limit.

After opening the first sheet, log it with `vqa record out --source human --seen first/sheet-001.png`. An assistant uses `ai:MODEL` with its actual name. The command creates or extends `review.json`. Never overwrite an existing review. If there are no extra actions or suspicions, run `vqa focus cut.mp4 --work out` without writing any other JSON. The next queue includes contact sheets for detected events when their context fits in the frame budget.

The brief opens with any viewing gap or sampling limit, then lists requested fixes and review priorities. The timeline keeps chronological order. Priority never approves an edit. `demo`, `probe`, `review`, `diff` and `report` accept `--lang en`. The final report inherits the scan language unless overridden.

Run `vqa queue out --limit 4` before opening pictures. Add `--out batch` to export only the selected PNGs and list. After each batch, use `vqa record out --seen ...` with the paths actually viewed. Continue through the detail pass until `coverage.complete` is true. Approval requires full-frame views of every planned position. Crops, skipped static pages in quick mode and unplanned views cannot fill gaps. If the allowance runs out, report how much remains unseen. A complete sample can still cover only part of a long video.

To catch a renamed copy, use `vqa review next.mp4 --previous out --out next-scan`. Identical file contents stop the repeat scan. For an independent review use a fresh directory without `--previous`. There is no global history of your videos.

For pro mode, run `vqa peer out --out check` after focus. Only give the independent reviewer the shuffled `check/images/` folder. Keep `key.json` to map aliases to the original paths. Record the second reader's `peer.source`, `peer.seen`, `peer.note` and boolean `peer.agree` in the main review JSON. Missing or dissenting peer review blocks approval. The program cannot authenticate independence.

## Follow up on a suspect frame

1. When starting the review, add `--reference mix.wav` if you have a time-aligned reference. Add `--visual-only` to exclude audio cues from the frame budget while keeping the technical audio scan.
2. Inspect the overview sheets, record your views, then optionally save actions in `out/actions.json` and suspects in `out/suspects-1.json`. A suspect entry uses frame IDs from the overview, as in `{"suspects":[{"id":"s1","frames":[24,48],"search":[24,48],"observation":"Cup missing"}]}`. Use your own frame numbers in both lists.
3. Run `vqa focus cut.mp4 --work out` and use `vqa queue out` again. Review the suggested details and watch for missing ranges before making claims about a whole interval.
4. In `out/review.json`, keep the digest, supply a reviewer (`human`, `engineering` or `ai:<name>`), list the assets actually seen or heard, then record supported findings. See [the review example](skill/report-format.md). Skip this file for a detector-only report.
5. Run `vqa report out`. The command prints the new report path. The first export uses `out/final/`, then `out/final-2/`, `out/final-3/` and so on. Share the folder only if the recipient may see and hear the included evidence. Review decisions are `review`, `fix`, or `ready`. With `--require-ready` an unapproved report is written and the command exits with code 3.
6. After editing, run `vqa diff cut.mp4 revised.mp4 --issues out --out comparison --lang en`. Read `comparison/brief.txt`, then use `vqa queue comparison` for image pairs. Check retimed and reordered shots yourself. A pixel difference alone cannot confirm a repair.

### Log a finding and check another revision

Use actual paths, frame numbers and observations. To add an issue the detector missed, run the first command in the single-cut workspace before exporting the report. Omit `--target` for an independent finding. Use `--type visual` or `--type audio` for other categories. Run `vqa record out --approve` only to explicitly approve delivery after completing the review.

```sh
vqa record out --source human --target suspect:s1 spot:1 --type motion_jump --subject "Cup" --frames 24 25 --action decide --reason "The cup switches hands" --seen second/spot-001-001.png --evidence second/spot-001-001.png
vqa report out --lang en
```

Use `unexpected_insert` for unrelated footage or a placeholder in a finished edit. In a comparison, `issue:1` refers to an old issue and `new:1` to a newly detected candidate. Cover every comparison point with the pairs or matching full-frame sheets. For sound, log both WAV files with `--heard`. A review can mark a row `present`, `unconfirmed` or `dismissed`, or mark an old issue `fixed`. The original measurement remains in the JSON.

```sh
vqa record comparison --source human --issue issue:1 --verdict fixed --reason "The last letter is visible again" --seen pair-00000024-00000024.png --evidence pair-00000024-00000024.png
vqa report comparison
vqa diff revised.mp4 third.mp4 --issues comparison --out next --lang en
```

Pass the workspace directory to `--issues` for the current review, including any records added since the last export. Pass an exported `issues.json` for a particular snapshot. The open list excludes fixed and dismissed rows. A separate history summarizes repairs and new alerts across edits. Recheck unmapped timings after trims. Matching audio samples do not establish that anyone listened.

If a hold and an adjacent movement jump are one finding, combine `--probe probe:1 --target spot:1` and cite evidence for both. Check movement on both edits before marking it fixed.

For two cuts, try 14 images for the first review and 6 for the comparison. For silence and clipping, the comparison reports levels for the same playback interval on both tracks when available. The detailed report includes sample peaks. If you cannot listen, run `vqa record comparison --source human --unchecked "Audio playback unavailable."` and export the report again. This leaves the listening gap visible.

Divide a shared image allowance between workspaces, for example 10, 5 and 5 with `--max-images`. If six consecutive black frames were repaired, you can check all six with one image. Use `vqa frames revised.mp4 --frames 42-49 --sheet 4 --no-stills --out comparison/extra/check`, open the sheet from `vqa queue comparison`, then cite `extra/check/sheet-001.png` in both `--seen` and `--evidence`. For a measured fix or new detection, the revised cut suffices. An unconfirmed content issue requires both cuts. Keep each sheet with its original index. A comparison cannot approve the whole film.

To export the optional agent skill, run `vqa skill --out ./video-review`. Keep the accompanying files together. The tool does not select a model for you. If you choose a cloud-based reviewer, check which evidence you are allowing it to read.

Frame numbering starts at zero. Time ranges are half-open. Sampling can miss short events. A technical scan cannot establish that all actions look right, and viewing receipts are self-reported.

## Feedback and roadmap

**Do you edit videos?** [Compare your review time with and without the kit](https://github.com/north-dipper/video-qa-kit/issues/new?template=review-time.yml). Tell us what you still had to watch or listen to and what each method missed. A single timed run is welcome. No footage needed.

[Report a program error or a review mistake](https://github.com/north-dipper/video-qa-kit/issues/new/choose). For a missed issue or false alarm, a timestamp and a description are enough. Videos are optional. Keep private footage, credentials and personal paths out of public reports.

- Let an assistant coordinate independent reviews and flag disagreements within one shared image allowance.
- Test the revised sampling method on unseen clips with a fixed budget and check both misses and false alarms.

[Changelog](CHANGELOG.md) · [Testing notes in Chinese](docs/testing.md) · [MIT license](LICENSE)
