#!/usr/bin/env python3
"""造病例：从一段干净视频里截十秒，每条只塞一种毛病，答案写进 answers.json。

用法：
  python3 cases/make_cases.py --src 干净成片.mp4 --start 6.5 --dur 10 --out cases/out [--ffmpeg 路径]

出来的东西：
  base.mp4        什么都不改，用来数误报（期望零条发现）
  base.wav        参考音轨（查音画偏移时当参照）
  flash.mp4       第 60 帧整帧闪白
  black.mp4       第 120–125 帧黑场
  duplicate.mp4   第 101 帧换成第 100 帧的副本
  dropped.mp4     去掉第 140 帧，时间戳留下一个缺口（不重排）
  freeze.mp4      第 170–217 帧定格在第 170 帧（两秒）
  clipping.mp4    4–5 秒音量加 24 dB 后削顶
  silence.mp4     6–7 秒静音
  av_offset.mp4   整条声音推后 80 毫秒
  answers.json    每条的期望发现，字段跟证据单一致（帧号从 0 算）

帧号都是相对这十秒小片的，24 帧每秒，共 240 帧。
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

FPS = 24
SR = 48000


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, **kw)
    if r.returncode != 0:
        sys.stderr.write(r.stderr.decode(errors="ignore")[-2000:])
        raise SystemExit(f"命令失败：{' '.join(cmd[:6])} …")
    return r


def seg(f0, f1):
    """帧号区间（含两端）换成秒区间。"""
    return [round(f0 / FPS, 4), round((f1 + 1) / FPS, 4)]


def clipping_segments(samples):
    """Label separate bursts in the decoded fixture, ignoring isolated near-rail samples."""
    hits = np.flatnonzero((np.abs(samples) >= 0.999).any(axis=1))
    groups = np.split(hits, np.flatnonzero(np.diff(hits) > SR // 10) + 1)
    spans = []
    for group in groups:
        if len(group) < 8:
            continue
        if group[0] < 4 * SR - SR // 100 or group[-1] >= 5 * SR + SR // 100:
            raise SystemExit("Additional clipping outside the edit. Choose a source with more headroom.")
        spans.append([round(int(group[0]) / SR, 6), round((int(group[-1]) + 1) / SR, 6)])
    if not spans:
        raise SystemExit("No sustained clipping in this section. Choose louder material.")
    return spans


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", help="Local clip. Omit for the bundled offline test source.")
    ap.add_argument("--start", type=float)
    ap.add_argument("--dur", type=float, default=10.0)
    ap.add_argument("--out", default="cases/out")
    ap.add_argument("--size")
    ap.add_argument("--ffmpeg", default=os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg")
    a = ap.parse_args()
    if a.src is None:
        if a.start not in (0, None):
            ap.error("Use --src when selecting a non-zero start")
        a.start = 0
        a.size = a.size or "640x360"
        with TemporaryDirectory() as tmp:
            a.src = str(Path(tmp) / "clean.mkv")
            water = Path(__file__).resolve().parents[1] / "vqa" / "water.flac"
            run([a.ffmpeg, "-v", "error", "-n", "-f", "lavfi", "-i",
                 "testsrc2=size=640x360:rate=24:duration=10", "-i", str(water),
                 "-c:v", "libx264", "-threads", "2", "-c:a", "pcm_s16le", a.src])
            return generate(a, ap)
    a.size = a.size or "1280x720"
    if a.start is None:
        a.start = 6.5
    generate(a, ap)


def generate(a, ap):
    ff = a.ffmpeg
    if not math.isfinite(a.start) or a.start < 0 or a.dur != 10:
        ap.error("Use a non-negative start and the fixed 10-second case duration.")
    if not os.path.isfile(a.src):
        ap.error("Pick a local video with an audio track.")
    try:
        W, H = map(int, a.size.split("x"))
    except ValueError:
        ap.error("Use WIDTHxHEIGHT")
    if min(W, H) <= 0 or W % 2 or H % 2:
        ap.error("Use positive even dimensions")
    if os.path.islink(a.out):
        ap.error("Use a new directory")
    os.makedirs(a.out, exist_ok=True)
    if os.listdir(a.out):
        ap.error("Choose a new or empty output directory")
    o = lambda n: os.path.join(a.out, n)
    venc = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS)]
    aenc = ["-c:a", "aac", "-b:a", "192k", "-ar", str(SR)]

    # 1. 从原片取同一份 PCM 给所有版本。若先编码底片再解码做变体，
    # 变体会多压一次 AAC，远离目标编辑的地方也可能出现差异。
    source = ["-ss", str(a.start), "-t", str(a.dur), "-protocol_whitelist", "file,pipe",
              "-i", os.path.abspath(a.src)]
    run([ff, "-n", "-loglevel", "error", *source, "-map", "0:a:0", "-t", str(a.dur),
         "-af", f"aresample={SR}:async=1:first_pts=0", "-ac", "2", "-c:a", "pcm_s16le", o("base.wav")])
    raw = run([ff, "-loglevel", "error", "-i", o("base.wav"), "-f", "s16le", "-ac", "2", "-ar", str(SR), "-"]).stdout
    au = np.frombuffer(raw, np.int16).astype(np.float32).reshape(-1, 2) / 32768.0
    if len(au) != int(a.dur * SR):
        raise SystemExit("The reference must contain ten seconds of audio. Choose a longer source interval.")
    run([ff, "-n", "-loglevel", "error", *source, "-i", o("base.wav"), "-map", "0:V:0", "-map", "1:a:0",
         "-vf", f"scale={W}:{H},fps={FPS}", *venc, *aenc, o("base.mp4")])
    n_frames = int(round(a.dur * FPS))

    # 2. 读底片的帧（逐帧流式，不整片进内存）
    def frames():
        p = subprocess.Popen([ff, "-loglevel", "error", "-i", o("base.mp4"), "-f", "rawvideo",
                              "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
        size = W * H * 3
        while True:
            b = p.stdout.read(size)
            if len(b) < size:
                break
            yield np.frombuffer(b, np.uint8).reshape(H, W, 3)
        if p.wait() != 0:
            raise SystemExit("Could not decode the source clip")

    def write_video(name, transform):
        # Both inputs have fixed length. FFmpeg 6 can drop the last buffered
        # pictures when -shortest is used with a copied AAC stream.
        enc = subprocess.Popen([ff, "-n", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", o("base.mp4"),
                                "-map", "0:v", "-map", "1:a:0", *venc, "-c:a", "copy", o(name)],
                               stdin=subprocess.PIPE)
        state = {}
        count = 0
        for i, f in enumerate(frames()):
            count += 1
            g = transform(i, f, state)
            enc.stdin.write(np.ascontiguousarray(g, np.uint8).tobytes())
        enc.stdin.close()
        if enc.wait() != 0:
            raise SystemExit(f"编码失败：{name}")
        if count != n_frames:
            raise SystemExit(f"Expected {n_frames} frames but decoded {count}. Choose a full 10-second section.")

    def flash(i, f, st):
        return np.full_like(f, 255) if i == 60 else f

    def black(i, f, st):
        return np.zeros_like(f) if 120 <= i <= 125 else f

    def duplicate(i, f, st):
        if i == 100:
            st["keep"] = f.copy()
        return st["keep"] if i == 101 else f

    def freeze(i, f, st):
        if i == 170:
            st["hold"] = f.copy()
        return st["hold"] if 171 <= i <= 217 else f

    write_video("flash.mp4", flash)
    write_video("black.mp4", black)
    write_video("duplicate.mp4", duplicate)
    write_video("freeze.mp4", freeze)

    # 掉帧：保留原时间戳，去掉第 140 帧，留下时间戳缺口
    run([ff, "-n", "-loglevel", "error", "-i", o("base.mp4"),
         "-vf", r"select='not(eq(n\,140))'", "-fps_mode", "passthrough",
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
         "-c:a", "copy", o("dropped.mp4")])

    # 3. 声音类：改 wav，画面直接拷贝
    def write_audio_case(name, samples):
        wav = o(name.replace(".mp4", ".tmp.wav"))
        pcm = (np.clip(samples, -1.0, 32767 / 32768) * 32768).astype(np.int16)
        p = subprocess.run([ff, "-n", "-loglevel", "error", "-f", "s16le", "-ac", "2", "-ar", str(SR),
                            "-i", "-", wav], input=pcm.tobytes(), capture_output=True)
        if p.returncode:
            raise SystemExit(f"写音频失败：{name}")
        run([ff, "-n", "-loglevel", "error", "-i", o("base.mp4"), "-i", wav, "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", *aenc, o(name)])
        os.remove(wav)

    c = au.copy(); c[4 * SR:5 * SR] *= 10 ** (24 / 20)
    write_audio_case("clipping.mp4", np.clip(c, -1, 1))
    # 答案按成品里实际削到顶的地方写：编码会把边上零星几个顶到头的样本压下去，
    # 所以要从 clipping.mp4 解码出来再数，不能按编码前的波形算
    enc = run([ff, "-loglevel", "error", "-i", o("clipping.mp4"), "-vn", "-f", "s16le", "-ac", "2",
               "-ar", str(SR), "-"]).stdout
    ea = np.frombuffer(enc, np.int16).astype(np.float32).reshape(-1, 2) / 32768.0
    bursts = clipping_segments(ea)
    s = au.copy(); s[6 * SR:7 * SR] = 0
    write_audio_case("silence.mp4", s)
    shift = int(0.080 * SR)
    d = np.concatenate([np.zeros((shift, 2), np.float32), au[:-shift]])
    write_audio_case("av_offset.mp4", d)

    # 4. 答案
    answers = {
        "source": {"file": os.path.basename(a.src), "start": a.start, "dur": a.dur, "size": a.size, "fps": FPS,
                   "frames": n_frames},
        "note": "帧号相对小片、从 0 算。base 期望零条发现；别的每条只有列出的那一处是人为塞的，"
                "其余发现若在 base 上也出现，算底片自带，不算误报。",
        "cases": [
            {"file": "base.mp4", "expected": []},
            {"file": "flash.mp4", "expected": [{"type": "flash_frame", "frames": [60], "segment": seg(60, 60),
                                                 "reason": "整帧闪白一帧"}]},
            {"file": "black.mp4", "expected": [{"type": "black_frames", "frames": list(range(120, 126)),
                                                 "segment": seg(120, 125), "reason": "六帧黑场"}]},
            {"file": "duplicate.mp4", "expected": [{"type": "duplicate_frame", "frames": [101],
                                                     "segment": seg(101, 101), "reason": "第 101 帧与第 100 帧相同"}]},
            {"file": "dropped.mp4", "expected": [{"type": "dropped_frame", "frames": [140],
                                                   "segment": seg(140, 140),
                                                   "reason": "缺第 140 帧，时间戳在 139 和 141 之间空了一格"}]},
            {"file": "freeze.mp4", "expected": [{"type": "freeze", "frames": list(range(170, 218)),
                                                  "segment": seg(170, 217), "reason": "画面定格两秒"}]},
            {"file": "clipping.mp4", "expected": [
                {"type": "clipping", "segment": span, "reason": "4–5 秒加 24 dB 后实际削顶的区间"}
                for span in bursts]},
            {"file": "silence.mp4", "expected": [{"type": "silence", "segment": [6.0, 7.0],
                                                   "reason": "一秒静音"}]},
            {"file": "av_offset.mp4", "expected": [{"type": "av_offset", "segment": [0.0, a.dur],
                                                     "offset_ms": 80, "reference": "base.wav",
                                                     "reason": "整条声音比画面晚 80 毫秒"}]},
        ],
    }
    with open(o("answers.json"), "w", encoding="utf-8") as fh:
        json.dump(answers, fh, ensure_ascii=False, indent=1)
    print("done", a.out)


if __name__ == "__main__":
    main()
