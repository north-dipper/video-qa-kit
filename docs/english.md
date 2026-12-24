# Video QA Kit

[中文](../README.md) · [Review workflow](review.md) · [Agent skill](../skill/SKILL.md)

Review a local video, investigate a small interval, and compare an edit against the previous issue list. Each observation retains its evidence and original frame numbers. The CLI makes no model calls or uploads. You can review by hand or use an assistant that can see images and, for audio checks, listen to sound.

Reports and the included review skill are written in Chinese. The CLI help, command names and JSON field names are in English. A reviewer can supply observations in any language.

![The sailboat is visible in frames 47 and 49. Frame 48 is white.](flash-example.png)

## First run

Install Python 3.10+ and FFmpeg 6+ with libx264. In the extracted source directory run the commands below. Set `FFMPEG` to the executable path if needed.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
vqa demo --out demo
```

The demo generates a silent four-second scene and a second cut. The first cut contains a single white flash at 2 seconds. Nothing plays automatically. Open `demo/report.html` to see the neighboring frames, then check `demo/comparison/report.md`. The detector finds the flash in the first cut and no longer finds it in the second.

## Control what you send to an assistant

The CLI never starts a model. Use `vqa review cut.mp4 --mode local --out scan` for local measurements without an image review. If an assistant runs the command, that conversation can still consume quota.

| Mode | Planned frames | Primary images | Independent images |
| --- | ---: | ---: | ---: |
| local | technical scan only | 0 | 0 |
| quick | 64 | 8 | 0 |
| standard (default) | 144 | 20 | 0 |
| deep | 240 | 40 | 0 |
| pro | 240 | 40 | 8 |

`--budget` limits unique planned frames. Use `--max-images` to lower the combined image allowance. These are per workspace. Repeated calls, text, audio, video and the provider's image scaling affect actual consumption. The CLI cannot enforce an account limit.

Run `vqa queue out --limit 4` before opening pictures. Add `--out batch` to export only the selected PNGs and list. After each batch, append the paths actually viewed to `seen` in `out/review.json`. The next queue uses these receipts. Copying a batch does not record views. The queue skips fully repeated coverage and identical static detail pages, leaving the evidence on disk. A skipped frame never counts as viewed.

For pro mode, run `vqa peer out --out check` after focus. Only give the independent reviewer the shuffled `check/images/` folder. Keep `key.json` to map aliases to the original paths. Record the second reader's `peer.source`, `peer.seen`, `peer.note` and boolean `peer.agree` in the main review JSON. Missing or dissenting peer review blocks approval. The program cannot authenticate independence.

## Review a cut

1. Run `vqa review cut.mp4 --out out`. Read `out/brief.txt` or `out/report.html`. Add `--reference mix.wav` if you have a time-aligned reference. Add `--visual-only` to exclude audio cues from the frame budget while keeping the technical audio scan.
2. Copy `out/review.template.json` to `out/review.json` once. Look at overview sheets with `vqa queue out` and record actual views. Optional: save an action list at `out/actions.json` and suspects at `out/suspects-1.json`. Example using **actual overview frame IDs**: `{"suspects":[{"id":"s1","frames":[24,48],"search":[24,48],"observation":"Cup missing"}]}`. Replace both indices with your own.
3. Run `vqa focus cut.mp4 --work out` and use `vqa queue out` again. Review the suggested details and watch for missing ranges before making claims about a whole interval.
4. In `out/review.json`, keep the digest, supply a reviewer (`human`, `engineering` or `ai:<name>`), list the assets actually seen or heard, then record supported findings. See [the review example](../skill/report-format.md). Skip this file for a detector-only report.
5. Run `vqa report out`. The portable report is in `out/final/`. Share the directory only if the recipient may see and hear the included evidence. Review decisions are `review`, `fix`, or `ready`. With `--require-ready` an unapproved report is written and the command exits with code 3.
6. After editing, run `vqa diff cut.mp4 revised.mp4 --issues out/final/report.json --out comparison`. Start with the unique image pairs in `comparison/queue.json`. The comparison matches presentation time. For retimed or reordered material, check correspondence yourself. A pixel difference alone does not establish a semantic fix.

To export the optional agent skill, run `vqa skill --out ./video-review`. Keep the accompanying files together. The tool does not select a model for you. If you choose a cloud-based reviewer, check which evidence you are allowing it to read.

Use a fresh output directory on each run. Frame numbering starts at zero. Time ranges are half-open. Sampling can miss short events. A technical scan cannot establish that all actions look right, and viewing receipts are self-reported.

See [testing notes](testing.md) and the [MIT license](../LICENSE).
