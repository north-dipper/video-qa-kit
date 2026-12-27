"""Evidence for offline speech review. No transcript is a listening receipt."""
from functools import lru_cache
from pathlib import Path
import unicodedata

import numpy as np

from .alignment import RATE, energy


@lru_cache(maxsize=1)
def readings():
    table = Path(__file__).with_name("mandarin.txt").read_text(encoding="utf-8")
    pairs = (line.split() for line in table.partition("\n\n")[0].splitlines())
    return {c: sound for sound, group in pairs for c in group}


def pronunciation(expected, actual):
    """Conservative single-character hint only. Never alter the text being compared."""
    if len(expected) != 1 or len(actual) != 1 or expected == actual:
        return None
    a, b = readings().get(expected), readings().get(actual)
    if not a or not b:
        return None
    if a == b:
        return "same"
    def plain(s):
        return "".join(c for c in unicodedata.normalize("NFD", s) if c not in "\u0300\u0301\u0304\u030c")
    return "tone" if plain(a) == plain(b) else None


def db(power):
    return round(float(10*np.log10(max(float(power), 1e-12))), 2)


def sum_check(mix, voice, bed):
    """A tolerance test on mono playback PCM, not an identity check on master files."""
    n = min(map(len, (mix, voice, bed)))
    if not n:
        return dict(consistent=False, residual_db=None)
    ref = mix[:n]
    err = ref - (voice[:n] + bed[:n])
    signal = float(np.mean(ref**2))
    noise = float(np.mean(err**2))
    value = db(noise/max(signal, 1e-12))
    # Don't let a long, loud section hide a missing or shifted phrase.
    windows = np.arange(0, n, RATE//2)
    lengths = np.diff(np.r_[windows, n])
    energy_ref = np.add.reduceat(ref**2, windows) / lengths
    error = np.add.reduceat(err**2, windows) / lengths
    bad = np.flatnonzero(error > np.maximum(1e-6, .01*energy_ref))
    first = int(windows[bad[0]]) if len(bad) else None
    return dict(consistent=not len(bad) and noise <= max(1e-7, .01*signal),
                residual_db=value if signal > 1e-12 else None,
                first_mismatch=None if first is None else [first/RATE, min(first+RATE//2, n)/RATE])


def levels_for_lines(spans, voice, bed):
    """Report paired levels over identical, active bins. Keep quiet rows visible."""
    n = min(len(voice), len(bed))
    v, b = energy(voice[:n]), energy(bed[:n])
    if not len(v):
        return []
    gate = max(.005, float(np.percentile(v, 95)) * .08)
    result = []
    for i, row in enumerate(spans, 1):
        a, z = row["start"], row["end"]
        if a is None:
            continue
        lo, hi = max(0, round(a*100)), min(len(v), round(z*100))
        section = v[lo:hi]
        # Keep a quiet line in the comparison even if the overall gate is
        # above its peak. Silent gaps must not create fictitious voice levels.
        local_gate = max(.001, min(gate, float(np.max(section, initial=0)) * .08))
        active = np.flatnonzero(section >= local_gate) + lo
        item = dict(line=i, segment=[a,z], active_s=len(active)/100,
                    voice_dbfs=None, background_dbfs=None, margin_db=None)
        if len(active) >= 12:
            level, backing = (db(np.mean(y[active]**2)) for y in (v,b))
            item.update(voice_dbfs=level, background_dbfs=backing, margin_db=round(level-backing, 2))
        result.append(item)
    values = [r["voice_dbfs"] for r in result if r["voice_dbfs"] is not None]
    if len(values) >= 3:
        median = float(np.median(values))
        for row in result:
            if row["voice_dbfs"] is not None:
                row["below_median_db"] = round(median-row["voice_dbfs"], 2)
    return result


def quiet_gap(voice, start, end):
    """Return the longest run at or below -60 dBFS inside the flanking word interval."""
    i = max(0, int(np.ceil(start*100)))
    j = min(len(voice)//(RATE//100), int(end*100))
    if j-i < 20:
        return None
    low = energy(voice[i*(RATE//100):j*(RATE//100)]) <= .001
    edges = np.flatnonzero(np.diff(np.r_[False, low, False])).reshape(-1, 2)
    if len(edges):
        a, b = max(edges.tolist(), key=lambda ab: ab[1]-ab[0])
        if b-a >= 20:
            return [(i+a)/100, (i+b)/100]


def transcript(words):
    result = []
    previous_latin = False
    for word in words:
        token = word["text"]
        latin = token.isascii()
        if previous_latin and latin:
            result.append(" ")
        result.append(token)
        previous_latin = latin
    return "".join(result)


def reuse_phrases(old, fresh, pairs):
    """Reconcile ASR jitter only across byte-equivalent input at the same playback times.

    Segment the union of both readings at shared pauses. Never splice a word,
    or infer equal sound from equal spelling, level, timing or duration.
    """
    if not old or not fresh or not pairs:
        return fresh, []
    spans = []
    for side, tokens in enumerate((old, fresh)):
        for token in tokens:
            spans.append((token["start"], token["end"], side, token))
    phrases = []
    for a, b, side, token in sorted(spans, key=lambda item: item[0]):
        if not phrases or a - phrases[-1][1] > .4:
            phrases.append([a, b, [], []])
        group = phrases[-1]
        group[1] = max(b, group[1])
        group[2+side].append(token)
    result, reused = [], []
    for a, b, previous, current in phrases:
        start = max(0, int((a-.2)*RATE))
        stop = int(np.ceil((b+.2)*RATE))
        if (previous and current and previous != current
                and all(min(len(left),len(right)) >= int(np.ceil(b*RATE))
                        and np.array_equal(left[start:stop], right[start:stop]) for left,right in pairs)):
            reused.append(dict(segment=[a,b], recognized=current))
            result.extend(previous)
        else:
            result.extend(current)
    return result, reused


def timing_notes(info, en):
    for row in info.get("timings", []):
        if row["conflict"]:
            i = row["cue"]
            a, b = row["mix"]
            c, d = row["voice"]
            yield (f"Cue {i} timing sources disagree. Mix {a:g}–{b:g} s, voice stem {c:g}–{d:g} s. "
                   "Check before retiming." if en else
                   f"第 {i} 条时间来源不一致。成片 {a:g} 至 {b:g} 秒，人声分轨 {c:g} 至 {d:g} 秒。先核对再调字幕。")


def details(info, en):
    """Readable measurements for both probe and review, independent of any verdict."""
    if not info:
        return
    yield from timing_notes(info, en)
    for key, zh, label in [("words", "成片听写", "Export transcript"),
                           ("voice_words", "人声分轨听写", "Voice stem transcript")]:
        if info.get(key) is not None:
            content = transcript(info[key]) or ("no words recognized" if en else "未识别到文字")
            yield f"{label} — {content}" if en else f"{zh}　{content}"
    match = info.get("stem_check")
    if match:
        verdict = ("within tolerance" if match["consistent"] else "outside tolerance") if en else (
            "在容差内" if match["consistent"] else "超出容差")
        yield (f"Voice plus background vs export (16 kHz mono) — {verdict}." if en else
               f"人声与背景相加，对照成片的 16 千赫单声道波形，差异{verdict}。")
        if match.get("residual_db") is not None:
            value = match["residual_db"]
            yield (f"Residual relative to export: {value:g} dB." if en else
                   f"残差相对成片为 {value:g} 分贝。")
    for row in info.get("levels", []):
        i = row["line"]
        a,b = row["segment"]
        name = ("Script line" if en else "原稿第") if info["level_basis"] == "script" else ("Cue" if en else "字幕第")
        prefix = f"{name} {i} ({a:g}–{b:g} s)" if en else f"{name} {i} 句，{a:g} 至 {b:g} 秒"
        v, bg, margin = row["voice_dbfs"], row["background_dbfs"], row["margin_db"]
        if v is None:
            yield prefix + (" — insufficient active speech." if en else "，有效人声不足，未比较电平。")
        else:
            yield (f"{prefix} — active voice {v:g} dBFS, background {bg:g} dBFS, voice minus background {margin:+g} dB."
                   if en else f"{prefix}，说话时人声 {v:g} dBFS，背景 {bg:g} dBFS，人声减背景 {margin:+g} 分贝。")
