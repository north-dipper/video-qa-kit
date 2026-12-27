"""Read local review packets. Review text cannot nominate arbitrary files to copy."""
import json
import math
from pathlib import Path
import re
import struct

from .media import fingerprint


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key in JSON: {key!r}")
        result[key] = value
    return result


def load_object(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular JSON file: {path}")
    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path.name}")
    return value


def require_hash(data, digest, label):
    if not re.fullmatch("[a-f0-9]{64}", str(digest)) or data.get("sha256") != digest:
        raise ValueError(f"{label} belongs to a different video or lacks sha256")


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid {label}")
    return " ".join(value.split())


def array(value, label):
    if not isinstance(value, list):
        raise ValueError(f"Expected a list for {label}")
    return value


def strings(value, label):
    return [text(s, label) for s in array(value, label)]


def numbers(value, count):
    ns = array(value, "frames")
    if any(type(n) is not int or not 0 <= n < count for n in ns):
        raise ValueError("Invalid source frame number")
    return ns


def seconds(x):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError("Invalid time in seconds")
    return x


def local(root, relative):
    """No symlinks, absolute paths, hidden/traversal components or device files."""
    path = root
    for part in relative.split("/"):
        if not re.fullmatch(r"[\w-][\w.-]*", part):
            raise ValueError(f"Invalid evidence path: {relative!r}")
        path = path / part
        if path.is_symlink():
            raise ValueError("Review inputs cannot contain symbolic links")
    return path


def ranges(ns):
    result = []
    for n in sorted(set(ns)):
        if result and n == result[-1][1]+1:
            result[-1][1] = n
        else:
            result.append([n, n])
    return result


def gaps(a, b, frames):
    """Inclusive runs of missing numbers. Never expand the source duration."""
    result = []
    for n in sorted(f for f in frames if a <= f <= b):
        if n > a:
            result.append([a, n-1])
        a = n + 1
    if a <= b:
        result.append([a, b])
    return result


class Packet:
    """A single source, its detector candidates and its indexed review media."""

    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        names = [name for name in ("probe/findings.json", "check/findings.json", "findings.json")
                 if local(self.root, name).exists()]
        if len(names) != 1:
            raise ValueError("Expected one probe result in the work directory, probe/ or check/")
        self.probe = load_object(self.root / names[0])
        self.probe_hash = fingerprint(self.root / names[0])
        self.digest = self.probe.get("sha256")
        require_hash(self.probe, self.digest, "Probe")
        self.video = self.probe["video"]
        self.count = self.video["frame_count"]
        if type(self.count) is not int or self.count < 1 or seconds(self.video["end_s"]) <= 0:
            raise ValueError("Invalid video metadata")
        self.assets = {}
        self.tiles = {}
        self.overview = []
        self.detail = []
        self.contexts = {}
        self.events = {}
        self.selections = {}
        self.times = {}
        self.suspects = {}
        self.signals = {}
        for signal in array(self.probe.get("signals", []), "signals"):
            ns = numbers(signal["frames"], self.count)
            if (len(ns) != 3 or ns != [signal["frame"]-1, signal["frame"], signal["frame"]+1]
                    or signal["id"] != f"spot:{len(self.signals)+1}"):
                raise ValueError("Invalid local change candidate")
            self.signals[signal["id"]] = signal
        self.plan = {}
        self.candidates = {}
        prefix = names[0][:-len("findings.json")]
        for i, row in enumerate(array(self.probe["findings"], "findings"), 1):
            candidate = dict(row, id=f"probe:{i}", source="program", status="pending")
            candidate["evidence"] = []
            for name in strings(row["evidence"], "evidence"):
                match = re.fullmatch(r"frame-(\d+)\.png", name)
                ns = [int(match[1])] if match else []
                if not match and not re.fullmatch(r"audio-\d+\.wav", name):
                    raise ValueError("Unrecognized probe evidence")
                if match and name in self.probe.get("frame_times", {}):
                    self.times[ns[0]] = seconds(self.probe["frame_times"][name])
                key = self.register(prefix, name, ns, hashes=self.probe.get("hashes"))
                candidate["evidence"].append(key)
                if not match and "audio_start_s" in row:
                    start = seconds(row["audio_start_s"])
                    self.assets[key]["segment"] = [start, min(start+6, seconds(row["segment"][1])+.5)]
            self.candidates[candidate["id"]] = candidate
        for folder in ("first", "second"):
            if local(self.root, folder + "/index.json").exists():
                self.read_index(folder)
        extra = local(self.root, "extra")
        if extra.is_dir():
            for path in sorted(extra.iterdir()):
                if not path.is_symlink() and path.is_dir() and (path / "index.json").exists():
                    self.read_index("extra/" + path.name)
        self.read_plan()
        if self.plan and not self.selections.get("first") and self.plan.get("followups"):
            raise ValueError("A follow-up plan requires its overview index")

    def register(self, prefix, name, ns, *, crop=None, hashes=None):
        if not isinstance(name, str) or not re.fullmatch(r"[\w-]+\.(png|wav|mp4)", name):
            raise ValueError("Invalid media filename in index")
        key = prefix + name
        path = local(self.root, key)
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or empty evidence file: {key}")
        with path.open("rb") as f:
            start = f.read(24)
        if not (name.endswith(".png") and len(start) == 24 and start.startswith(b"\x89PNG\r\n\x1a\n")
                or name.endswith(".wav") and start[:4] in (b"RIFF", b"RF64") and start[8:12] == b"WAVE"
                or name.endswith(".mp4") and start[4:8] == b"ftyp"):
            raise ValueError(f"Invalid media header: {key}")
        if hashes is not None and hashes.get(name) != fingerprint(path):
            raise ValueError(f"Evidence was changed: {key}")
        meta = dict(frames=numbers(ns, self.count))
        if name.endswith(".png"):
            meta["size"] = list(struct.unpack(">II", start[16:24]))
            if min(meta["size"]) < 1:
                raise ValueError(f"Invalid image size: {key}")
        if crop is not None:
            if not isinstance(crop, list) or len(crop) != 4 or any(type(n) is not int for n in crop):
                raise ValueError("Invalid crop in evidence index")
            x, y, w, h = crop
            if min(x, y) < 0 or min(w, h) < 1 or x+w > self.video["width"] or y+h > self.video["height"]:
                raise ValueError("Evidence crop outside source dimensions")
            meta["crop"] = crop
        if self.assets.setdefault(key, meta) != meta:
            raise ValueError(f"Conflicting evidence index entries: {key}")
        return key

    def read_index(self, folder):
        prefix = folder + "/"
        data = load_object(local(self.root, prefix + "index.json"))
        require_hash(data, self.digest, folder)
        hashes = data.get("hashes")
        if hashes is not None and not isinstance(hashes, dict):
            raise ValueError("Invalid media hashes")
        def add(row, ns):
            return self.register(prefix, row["file"], ns, crop=row.get("crop"), hashes=hashes)

        frames, indexed = [], set()
        for row in array(data["frames"], "frames"):
            n = numbers([row["frame"]], self.count)[0]
            timestamp = seconds(row["time"])
            if abs(self.times.setdefault(n, timestamp)-timestamp) > 1e-6:
                raise ValueError(f"Inconsistent timestamp for frame {n}")
            frames.append(n)
            if row.get("file"):
                add(row, [n])
                indexed.add(n)
        if frames != sorted(set(frames)):
            raise ValueError("Duplicate or unordered source frames in index")
        self.selections[folder] = set(frames)
        for page in array(data.get("sheets", []), "sheets"):
            if "crop" not in page and frames:
                page["crop"] = data["frames"][0].get("crop")
            key = add(page, page["frames"])
            if type(page.get("columns")) is not int or not 1 <= page["columns"] <= 12 or not page["frames"]:
                raise ValueError("Invalid contact sheet layout")
            self.assets[key]["columns"] = page["columns"]
            if "tiles" in page:
                tiles = strings(page["tiles"], "tiles")
                if len(tiles) != len(page["frames"]) or any(not re.fullmatch("[a-f0-9]{64}", s) for s in tiles):
                    raise ValueError("Invalid contact sheet fingerprints")
                self.tiles[key] = set(tiles)
            indexed.update(page["frames"])
            if folder == "first":
                self.overview.append(key)
            elif folder == "second":
                self.detail.append(key)
        if indexed != set(frames):
            raise ValueError(f"Media does not cover the frame index in {folder}")
        for event in array(data.get("events", []), "events"):
            ident = event["id"]
            if folder != "second" or ident in self.events or ident not in self.candidates:
                raise ValueError("Unexpected detector context")
            keys = [add(page, page["frames"]) for page in event["sheets"]]
            ns = [n for key in keys for n in self.assets[key]["frames"]]
            expected = [n for key in self.candidates[ident]["evidence"] for n in self.assets[key]["frames"]]
            whole = [0, 0, self.video["width"], self.video["height"]]
            if (not ns or ns != expected or not set(ns) <= indexed | self.selections["first"]
                    or any(self.assets[key].get("crop") != whole for key in keys)):
                raise ValueError("Detector context must match planned whole frames")
            self.events[ident] = keys
        for c in array(data.get("contexts", []), "contexts"):
            if folder != "second" or c["id"] in self.contexts:
                raise ValueError("Unexpected context sheet")
            keys = [add(page, page["frames"]) for page in c["sheets"]]
            ns = [n for key in keys for n in self.assets[key]["frames"]]
            if ns != c["frames"] or not set(ns) <= indexed | self.selections.get("first", set()):
                raise ValueError("Context sheets must reuse selected frames")
            self.contexts[c["id"]] = keys
        for spot in array(data.get("spots", []), "spots"):
            ident = spot["id"]
            if folder != "second" or ident not in self.signals:
                raise ValueError("Unknown spot sheet")
            keys = [add(page, page["frames"]) for page in spot["sheets"]]
            ns = [n for key in keys for n in self.assets[key]["frames"]]
            if (ns != self.signals[ident]["frames"] or not set(ns) <= indexed | self.selections["first"]
                    or "evidence" in self.signals[ident]):
                raise ValueError("Spot sheet must cover the selected transition")
            self.signals[ident]["evidence"] = keys
        for field in ("audio", "clip"):
            if field not in data:
                continue
            # A slow preview can repeat or skip presentations. It isn't a per-frame receipt.
            name = data[field] if field == "audio" else data[field]["file"]
            ext = ".wav" if field == "audio" else ".mp4"
            if not name.endswith(ext):
                raise ValueError(f"Expected {ext} evidence for {field}")
            key = self.register(prefix, name, [], hashes=hashes)
            a, b = map(seconds, array(data["segment"], "segment"))
            if not 0 <= a < b:
                raise ValueError("Invalid media interval in index")
            self.assets[key]["segment"] = [a, b]

    def read_plan(self):
        for name in ("second/plan.json", "plan2.json", "plan.json"):
            path = local(self.root, name)
            if path.exists():
                self.plan = load_object(path)
                require_hash(self.plan, self.digest, name)
                break
        if self.plan:
            p = self.plan
            base = set(numbers(p["overview"], self.count))
            all_frames = numbers([r["frame"] for r in p["frames"]], self.count)
            if (all_frames != sorted(set(all_frames)) or not base <= set(all_frames)
                    or type(p["budget"]) is not int or not 0 < len(all_frames) <= p["budget"]):
                raise ValueError("Invalid selection in plan")
            for part, wanted in (("first", base), ("second", set(all_frames) - base)):
                if part in self.selections and self.selections[part] != wanted:
                    raise ValueError(f"{part} index differs from the frame plan")
        for name in ("second/suspects.json", "suspects-1.json"):
            path = local(self.root, name)
            if path.exists():
                from .plan import followups, read_suspects
                entries = read_suspects(path, self.digest)
                if "first" not in self.selections:
                    raise ValueError("Suspects need an overview index")
                checks = followups(entries, self.selections["first"], self.count)
                if "second" in self.selections and self.plan:
                    for ident, req in checks.items():
                        saved = self.plan.get("followups", {}).get(ident)
                        if not saved or any(saved.get(k) != v for k, v in req.items()):
                            raise ValueError(f"Suspect not matched in second plan: {ident}")
                self.suspects = {s["id"]: s for s in entries}
                break
        if set(self.plan.get("followups", {})) != set(self.suspects) and "second" in self.selections:
            raise ValueError("The second plan and saved suspects disagree")
        if not set(self.contexts) <= set(self.suspects):
            raise ValueError("Unknown suspect in context index")
