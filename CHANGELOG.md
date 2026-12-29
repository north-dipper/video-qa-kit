# Changelog

## [0.5.1](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.5.1) · 2026-12-30

- In local mode an editor can dismiss a specific freeze or duplicate-frame alert with a reason. The brief distinguishes this explanation from watching the video. Other alerts stay open.
- Comparing cuts now flags the extra span when a hold of the same type starts earlier or ends later. A card meant to hold from 3 to 4 seconds that starts at 2.5 seconds triggers an alert for 2.5 to 3 seconds.

## [0.5.0](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.5.0) · 2026-12-29

- Read the current decision in the same `brief.txt` after each record. Older briefs go into `history/`. Separate receipt exports keep the current brief intact.
- Inspect a short run of changed frames in one old/new sheet with frame numbers and timestamps. Each decision still needs evidence for every selected position.

- Run `vqa review cut.mp4` to see numbered events and one set of labelled sheets. Keep `--mode local` for technical checks and `--mode speech` for captions and sound without pictures. The old quick, standard, deep and pro settings have been removed.
- Check consecutive cuts in one folder with the same command. Starting at `cut-v2.mp4`, the tool picks up the previous cut's actual decisions and carries open issues forward. For other names use `vqa diff old.mp4 new.mp4`. Add `--out DIR` to `review` for an independent scan.
- Record several decisions at once with `--fix`, `--decide` or `--dismiss`. Enter only the sheets you opened and clips you heard. Measurements alone still never count as listening. Approval now requires full framing at every source frame, even if all sampled pictures were reviewed.
- Retired the two-pass plan, focus, queue and peer workflows, custom allocation and timeline inputs, and the separate question sheets. The extra steps took more work and missed more annotations in our small continuity trial. Use the single bundled skill and request specific frames only as needed.
- Breaking change for 0.x scripts. Keep [0.4.0](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.4.0) for old workspaces or export an issue list before switching. Existing videos and reports are never overwritten.

## [0.4.0](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.4.0) · 2026-12-27

- Use `diff --mode speech` to recheck captions and narration without pictures. Confirm measured timing repairs and record new findings in the comparison itself. Matching voice stems take precedence for timing, conflicting clocks are reported separately, and unchanged audio can retain earlier transcription across a revision.
- Supply a delivery target with `review --target-lufs` to see the loudness difference and projected true peak.

- Use `review --mode speech` for a zero-image audio and caption review. Log measured changes separately from listening with `record --measured`. Preserve individual timing evidence when several cues share one edit.
- Compare the stem sum with the export, show levels by line and recheck the voice stem on transcript mismatches. Include normalized transcripts, coverage and Mandarin pronunciation hints.
- Anchor caption evidence to presentation timestamps. Set aside likely paired subtitle transitions while retaining their frame numbers. Ignore unrelated folders without a frame index under `extra/`.

- Check external UTF-8 SRT timing, reading speed and wording. Compare scripts, subtitles and independently recognized speech. Flag possible masking from aligned voice and background stems.
- Align a local read to a script with optional CPU speech recognition. Export a draft SRT and shot timeline when every token matches and the cues fit.
- Review caption and transcript changes across cuts. Keep skipped checks visible and playback evidence available for judgment.

## [0.3.1](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.3.1) · 2026-12-25

- Fixed the HTML report header to show “Review” in English and “审片单” in Chinese instead of the literal `{brand}` placeholder.

## 0.3.0

- Compare playback levels for silence and clipping on both cuts, log listening gaps with `--unchecked`, and group regularly spaced flashes in the spoken brief.

- Lead with partial or sampled viewing coverage and require every planned full frame before approval. Reserve sheet space when the image allowance is tight.
- Recap earlier revisions, distinguish matching audio from listening, and carry reviewer attribution. Link related movement and detector events, accept displayed start times and check for duplicate inputs with `--previous`.

- Accepted indexed full-frame sheets as comparison evidence. Pass a workspace to `--issues` to use the latest receipts. Repeated report exports preserve earlier snapshots.
- Combined repeated spoken observations, included the reasons for dismissed findings and clarified approval status. Added `unexpected_insert` for reviewer-reported placeholders or unrelated footage.

- Added spoken revision summaries, evidence-backed comparison decisions and a file-bound issue list for the next edit. Unknown issue types now fail with valid choices.
- Extended `record` to log missed findings, grouped suspect and local-change decisions, and explicit approval. Missing frame errors identify relevant indexed images.
- Moved overview samples off flashes and black frames when a nearby alternative exists. The scan still reports the events and their thumbnail brightness.

- Read streamed WAV metadata without seeking on Windows.

- Added English reports, an audible dropout and repair in the demo, an offline test source, and a Windows lane in the manual matrix.
- Added `vqa record` for explicit viewing receipts, prioritized measurement context sheets, and optional image-only demos via `--silent`.
- Added a `video-qa-kit` console alias for uvx and detection of the optional imageio-ffmpeg wheel.

- Split quiet residuals from an adjacent loud change after an abrupt drop on both measurement scales. Sustained quieter differences remain eligible for review.
- Build test variants from the same ten-second PCM reference. Preserve compressed audio across visual edits and label separate clipping bursts individually.
- Use the declared end of a short final AAC packet in MP4 for measurements, comparisons and listening excerpts. This avoids a false edit at the end of a shifted cut on FFmpeg 6.
- Added a manually triggered Linux and macOS test matrix with Python 3.10 and 3.12. Each job also exercises the installed CLI outside the checkout.
- Made the aligned Matroska test use PCM audio. Added a separate test for rejecting a 3 ms mismatch between stacked clips. The CLI's timing tolerance is unchanged.
- Made the English guide the front page, kept a [Chinese guide](README.zh-CN.md), and documented the limits of the initial evaluation.
- Added separate issue forms for software failures and review mistakes.

## [0.2.0](https://github.com/north-dipper/video-qa-kit/releases/tag/v0.2.0) · 2026-12-24

First public release. The full download includes editable source, a Python wheel and an offline report with a one-frame flash and its recheck.

- Added five review modes and a combined image allowance with `--max-images`.
- Added `vqa queue` to list or export the next batch of images and account for recorded views.
- Added `vqa peer` to prepare a shuffled second review in pro mode. A missing second review or a disagreement prevents a ready verdict.
- Kept the CLI local. The reviewer chooses whether to involve an assistant.

## 0.1.0 · Local prototype

- Added video and audio checks, source-frame extraction, contact sheets and a follow-up pass for specific observations.
- Added offline HTML, plain-text, Markdown and JSON reports with evidence, plus comparisons against a revised cut.
- Bundled a silent demo and an optional review skill. This prototype had no public release.
