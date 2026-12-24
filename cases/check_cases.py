#!/usr/bin/env python3
"""核对造病例：每条小片里该有的那处毛病真在不在，底片是不是干净。

这是给病例本身验货用的，方法故意简单、跟 vqa probe 无关：
时间戳从 ffmpeg showinfo 读；画面用 160×90 灰度逐帧算亮度和跟前一帧的差；
声音直接解码成波形数。

用法：python3 cases/check_cases.py cases/out [--ffmpeg 路径]
"""
import argparse
import json
import os
import re
import shutil
import subprocess

import numpy as np

SR = 48000
GW, GH = 160, 90


def pts_list(ff, path):
    r = subprocess.run([ff, "-hide_banner", "-protocol_whitelist", "file,pipe", "-i", path, "-map", "0:v", "-vf", "showinfo", "-f", "null", "-"],
                       check=True, capture_output=True, text=True)
    return [float(x) for x in re.findall(r"pts_time:([0-9.]+)", r.stderr)]


def gray(ff, path):
    # 按原始时间戳出帧（passthrough），不然掉帧的缺口会被自动补成上一帧的副本，看起来像重复帧
    r = subprocess.run([ff, "-loglevel", "error", "-protocol_whitelist", "file,pipe", "-i", path, "-vf", f"scale={GW}:{GH},format=gray",
                        "-fps_mode", "passthrough", "-f", "rawvideo", "-"], check=True, capture_output=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, GH, GW).astype(np.float32)


def audio(ff, path):
    r = subprocess.run([ff, "-loglevel", "error", "-protocol_whitelist", "file,pipe", "-i", path, "-vn", "-f", "s16le", "-ac", "2", "-ar", str(SR), "-"],
                       check=True, capture_output=True)
    return np.frombuffer(r.stdout, np.int16).astype(np.float32).reshape(-1, 2) / 32768.0


def video_findings(g, pts):
    out = []
    d = [round(pts[i + 1] - pts[i], 4) for i in range(len(pts) - 1)]
    step = np.median(d) if d else 1 / 24
    for i, x in enumerate(d):
        if x > 1.5 * step:
            out.append(("timestamp_gap", i + 1, f"第 {i} 和 {i + 1} 个输出帧之间隔 {x:.4f} 秒"))
    lum = g.mean(axis=(1, 2))
    for i, v in enumerate(lum):
        if v > 235:
            out.append(("flash_frame", i, f"平均亮度 {v:.0f}"))
        if v < 20:
            out.append(("black_frames", i, f"平均亮度 {v:.0f}"))
    diff = np.abs(np.diff(g, axis=0)).mean(axis=(1, 2))
    # 黑场、闪白自己就会连着几帧一样，已经按黑场或闪白报过了，不再算重复帧或定格
    flat = {i for i, v in enumerate(lum) if v > 235 or v < 20}
    still = [i + 1 for i, v in enumerate(diff) if v < 0.05 and (i + 1) not in flat]
    # 连续静止帧分组：单帧算重复帧，连着一秒以上算定格
    runs, cur = [], []
    for i in still:
        if cur and i == cur[-1] + 1:
            cur.append(i)
        else:
            if cur:
                runs.append(cur)
            cur = [i]
    if cur:
        runs.append(cur)
    for r in runs:
        if len(r) >= 24:
            out.append(("freeze", r[0] - 1, f"第 {r[0] - 1}–{r[-1]} 帧几乎不动（{len(r) + 1} 帧）"))
        else:
            for i in r:
                out.append(("duplicate_frame", i, f"跟前一帧平均差 {diff[i - 1]:.3f}"))
    return out, lum, diff


def audio_findings(a, ref):
    out = []
    mono = a.mean(axis=1)
    w = SR // 10
    n = len(mono) // w
    peak = np.abs(a[: n * w]).reshape(n, w, 2).max(axis=(1, 2))
    rms = np.sqrt((mono[: n * w].reshape(n, w) ** 2).mean(axis=1))
    clip_w = [i for i in range(n) if (np.abs(a[i * w:(i + 1) * w]) >= 0.999).sum() >= 8]
    if clip_w:
        out.append(("clipping", None, f"{clip_w[0] / 10:.1f}–{(clip_w[-1] + 1) / 10:.1f} 秒有削顶（{len(clip_w)} 个 0.1 秒窗）"))
    sil = [i for i in range(n) if rms[i] < 10 ** (-60 / 20)]
    if sil:
        out.append(("silence", None, f"{sil[0] / 10:.1f}–{(sil[-1] + 1) / 10:.1f} 秒静音（{len(sil)} 个 0.1 秒窗）"))
    # 跟参考音轨互相关，找整体偏移
    m = min(len(mono), len(ref))
    x, y = mono[:m], ref[:m].mean(axis=1)
    L = 1 << int(np.ceil(np.log2(2 * m)))
    cc = np.fft.irfft(np.fft.rfft(x, L) * np.conj(np.fft.rfft(y, L)), L)
    lag = int(np.argmax(np.concatenate([cc[-SR // 2:], cc[:SR // 2]]))) - SR // 2
    if abs(lag) > SR * 0.005:
        out.append(("av_offset", None, f"声音比参考晚 {lag / SR * 1000:.1f} 毫秒"))
    return out, peak.max()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--ffmpeg", default=os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg")
    a = ap.parse_args()
    ans = json.load(open(os.path.join(a.dir, "answers.json"), encoding="utf-8"))
    ref = audio(a.ffmpeg, os.path.join(a.dir, "base.wav"))
    base_types = None
    ok_all = True
    for case in ans["cases"]:
        if not re.fullmatch(r"[a-z_]+\.mp4", case["file"]):
            raise SystemExit("Invalid case filename")
        p = os.path.join(a.dir, case["file"])
        pts = pts_list(a.ffmpeg, p)
        g = gray(a.ffmpeg, p)
        vf, lum, diff = video_findings(g, pts)
        af, pk = audio_findings(audio(a.ffmpeg, p), ref)
        found = vf + af
        types = sorted({t for t, _, _ in found})
        if case["file"] == "base.mp4":
            base_types = set(types)
        exp = {e["type"] for e in case["expected"]}
        want = {"dropped_frame": "timestamp_gap"}
        hit = all(want.get(t, t) in types for t in exp)
        extra = [f for f in found if f[0] not in {want.get(t, t) for t in exp} and f[0] not in (base_types or set())]
        ok = hit and (case["file"] != "base.mp4" or not found) and not extra
        ok_all &= ok
        print(f"{'OK ' if ok else 'BAD'} {case['file']:14s} 帧 {len(pts):3d}  期望 {sorted(exp) or '无'}  查到 {types or '无'}")
        for t, i, why in found:
            print(f"      {t}{'' if i is None else f' @帧{i}'}：{why}")
        if extra:
            print("      多出来的：", extra)
    print("全部通过" if ok_all else "有不对的，见上")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
