"""Review a comparison without altering its measurements or either cut."""
import re
import shutil

from . import budget, diff_report, english, probe, speech
from .media import fingerprint, write_json
from .issues import STILLS, check_local_receipt
from .records import array, load_object, local, numbers, require_hash, seconds, strings, text

MEDIA = re.compile(r"(?:pair-\d{8,}-\d{8,}|pairs-\d{4,})\.png|(?:old|new)-(?:issue|audio_change|audio_candidate|mix_change)-\d{4,}\.wav")


def rows(data):
    for prefix, group in (("issue", "findings"), ("new", "new_findings")):
        for i, row in enumerate(data[group], 1):
            yield f"{prefix}:{i}", row


def current_issues(root):
    """Read live receipts, never guess which previously exported folder is current."""
    path = local(root, "review.json")
    receipt = load_object(path) if path.exists() else None
    if local(root, "diff.json").exists():
        return carry(load(root, receipt))
    from .records import Packet
    from .report import compose
    return compose(Packet(root), receipt)


def anchor_versions(reason, data):
    """Make relative wording durable when a second cut becomes the next original."""
    def name(match):
        side = "old" if match[0].lower().startswith(("旧版", "old")) else "new"
        file = data[side]["file"]
        if data["old"]["file"] == data["new"]["file"]:
            if match[0].endswith("版"):
                file += "（当次对照的前一份）" if side == "old" else "（当次对照的后一份）"
            else:
                file += f" ({side} in that comparison)"
        return f"《{file}》" if match[0].endswith("版") else file

    return re.sub(r"旧版|新版|\b(?:old|new) (?:version|cut)\b", name, reason, flags=re.IGNORECASE)


def history_entry(data):
    """Retain the events of a comparison without reopening closed issues."""
    return dict(before=data["old"]["file"], after=data["new"]["file"],
                old_sha256=data["old"]["sha256"], sha256=data["new"]["sha256"],
                fixed=[r["type"] for r in data["findings"] if r["status"] == "fixed"],
                added=[r["type"] for r in data["new_findings"] if r["status"] != "dismissed"])


def read_history(data, digest):
    from .issues import issue_type
    history = array(data.get("history", []), "history")
    for step in reversed(history):
        require_hash(step, digest, "Comparison history")
        digest = step["old_sha256"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid previous cut in history")
        for name in ("before", "after"):
            text(step[name], "comparison filename")
        for field in ("fixed", "added"):
            for kind in array(step[field], field):
                issue_type(kind, "Comparison history")
    return history


def intentional_holds(data):
    """Recover exact intervals from a single review or a comparison handoff."""
    holds = list(array(data.get("intentional_holds", []), "intentional holds"))
    dismissed = {r["target"] for r in data.get("dismissed", [])}
    for row in data.get("detector", {}).get("candidates", []):
        if row["type"] in STILLS and row["id"] in dismissed:
            holds.append(dict(type=row["type"], segment=row["segment"]))
    for hold in holds:
        a, b = map(seconds, hold["segment"])
        if hold["type"] not in STILLS or not 0 <= a < b:
            raise ValueError("Invalid intentional hold")
    return holds


def carry(data):
    """Use the new cut's coordinate system. Do not reset closed issues to pending."""
    new = data["new"]
    result = dict(sha256=new["sha256"], issues=[], unmapped=[],
                  intentional_holds=intentional_holds(data),
                  history=[*data.get("history", []), history_entry(data)])
    if data.get("speech"):
        result["speech"] = dict(inputs=data["speech"]["new"]["inputs"])
    for key, row in rows(data):
        if row["status"] == "dismissed" and row["type"] in STILLS:
            result["intentional_holds"].append(dict(type=row["type"], segment=row["segment"]))
        if row["status"] in ("fixed", "dismissed"):
            continue
        current = key.startswith("new:")
        reason = anchor_versions(row["verdict"], data) if "automatic" in row else row["reason"]
        target = dict(id=key, type=row["type"], reason=reason, segment=row["segment"])
        if "automatic" in row:
            target["source"] = row["source"]
            if row.get("basis") == "measurement":
                target["basis"] = "measurement"
        elif "reported_by" in row:
            target["source"] = row["reported_by"]
            if row.get("measurement"):
                target["basis"] = "measurement"
        elif current or row.get("measurement"):
            target.update(source="program", status="pending")
        if row.get("linked_visual"):
            target["linked_visual"] = True
        if current or data["same_timeline"]:
            target["frames"] = row["frames"]
            if row.get("linked_frames"):
                target["linked_frames"] = row["linked_frames"]
            if row.get("frame_kind") == "missing_slot":
                target.update(frame_kind="missing_slot", neighbors=row["neighbors"])
            if "intervals" in row:
                # Reconstruct isolated intervals on the next read, not a continuous span.
                del target["segment"]
        a, b = row["segment"]
        if (a < new["start_s"]-1e-6 or a >= new["end_s"] or b > new["end_s"]+1e-5 or
                ("intervals" in row and not current and not data["same_timeline"])):
            result["unmapped"].append(target)
        else:
            result["issues"].append(target)
    return result


def extra_picture(root, name, data, indexes):
    """Read one full-frame PNG or contact sheet exported by vqa frames."""
    if not re.fullmatch(r"extra/[\w-][\w.-]*/(?:sheet|frame)-\d+\.png", name):
        raise ValueError("Use extra/NAME/ with the PNG and index.json produced by vqa frames")
    path = local(root, name)
    index = path.with_name("index.json")
    if index not in indexes:
        packet = load_object(index)
        frames = array(packet["frames"], "frames")
        by_frame = {r["frame"]: r for r in frames}
        if len(frames) != len(by_frame):
            raise ValueError("Duplicate frame in extra image index")
        indexes[index] = packet, by_frame, fingerprint(index)
    packet, by_frame, index_digest = indexes[index]
    cuts = [side for side in ("old", "new") if packet["sha256"] == data[side]["sha256"]]
    if not cuts:
        raise ValueError(f"Extra image belongs to neither cut: {name}")
    video = data[cuts[0]]
    digest = packet["hashes"].get(path.name)
    if not path.is_file() or not digest or fingerprint(path) != digest:
        raise ValueError(f"Extra image missing or changed: {name}")
    with path.open("rb") as f:
        if f.read(8) != b"\x89PNG\r\n\x1a\n":
            raise ValueError("Expected a PNG in the frame index")
    if path.name.startswith("sheet-"):
        matches = [s for s in packet["sheets"] if s["file"] == path.name]
        if len(matches) != 1:
            raise ValueError(f"Unknown sheet: {name}")
        ns = matches[0]["frames"]
        crop = matches[0].get("crop")
    else:
        n = int(path.stem[6:])
        ns = [n]
        crop = None
        if by_frame.get(n, {}).get("file") != path.name:
            raise ValueError(f"Unknown frame: {name}")
    numbers(ns, video["frame_count"])
    if not ns or ns != sorted(set(ns)) or not set(ns) <= by_frame.keys():
        raise ValueError(f"Invalid frame list: {name}")
    full = [0, 0, video["width"], video["height"]]
    if crop not in (None, full) or any(by_frame[n]["crop"] != full for n in ns):
        raise ValueError("Use uncropped frames for a revision decision")
    return dict(cuts=cuts, frames=ns, times=[seconds(by_frame[n]["time"]) for n in ns],
                sha256=digest, index_sha256=index_digest)


def covers(row, proof, extras, key):
    """A confirmed measurement can be checked on the new cut alone.

    For a semantic comparison keep evidence of both cuts. A time-aligned
    pair covers both sides at once. Sound still requires both excerpts.
    """
    required = set(row["evidence"])
    if not proof or not required or not set(proof) <= (required | extras.keys()):
        return False
    if not row["points"]:
        return set(proof) == required
    sides = ("new",) if key.startswith("new:") or row["status"] in ("fixed", "present") else ("old", "new")
    covered = {"old": {}, "new": {}}
    needed = {side: {pt[side + "_frame"] for pt in row["points"]} for side in covered}
    for name in proof:
        if name in extras:
            image = extras[name]
            if not any(needed[side].intersection(image["frames"]) for side in image["cuts"]):
                return False
            for side in image["cuts"]:
                covered[side].update(zip(image["frames"], image["times"]))
    for pt in row["points"]:
        if pt["file"] in proof:
            continue
        for side in sides:
            actual = covered[side].get(pt[side+"_frame"])
            if actual is None or abs(actual - pt[side+"_time"]) > 1e-6:
                return False
    return True


def measured_decision(data, entries, verdict, reason, author):
    """A receipt can acknowledge a reproduced result, never override missing evidence."""
    comparison = data.get("speech")
    if not comparison or not entries or any(item["type"] not in speech.LABELS for _,item in entries):
        raise ValueError("Measurement receipts require caption or narration detections")
    old = all(key.startswith("issue:") for key,_ in entries)
    if old:
        if verdict not in ("fixed", "present", "unconfirmed"):
            raise ValueError("A measurement cannot dismiss a prior issue")
        if verdict != "unconfirmed" and any(
                row["type"] not in ("subtitle_sync", "subtitle_speed") or not row.get("measurement")
                or row["status"] != verdict for _,row in entries):
            raise ValueError("Measured timing verdict must match the reproduced automatic result")
    else:
        if not all(key.startswith("new:") for key,_ in entries) or verdict not in ("present", "unconfirmed"):
            raise ValueError("Use present or unconfirmed for new measurements, separately from prior issues")
        speech.validate_decision([r for _,r in entries], "fix" if verdict == "present" else "decide",
                                 comparison["new"])
    for key, row in entries:
        if verdict == "fixed":
            lo, hi = data["common_segment"]
            if row["segment"][0] < lo-1e-6 or row["segment"][1] > hi+1e-6:
                raise ValueError("Cannot close an issue outside the shared interval")
        row["automatic"] = dict(status=row["status"], verdict=row.get("verdict"))
        row.update(basis="measurement", measurement_group=entries[0][0], source=author,
                   review_evidence=[], status=verdict, verdict=text(reason, "measurement reason"))


def load(root, receipt, *, recording=False):
    from .report import labels, source_name
    path = local(root, "diff.json")
    data = load_object(path)
    read_history(data, data["old"]["sha256"])
    if "new_findings" not in data or "hashes" not in data:
        raise ValueError("Run diff again to generate a comparison with indexed evidence")
    if "reviewer" in data:
        raise ValueError("Record further judgements in the original diff workspace")
    hashes = data["hashes"]
    for name, digest in hashes.items():
        if not MEDIA.fullmatch(name):
            raise ValueError("Unexpected comparison evidence name")
        asset = local(root, name)
        if not asset.is_file() or fingerprint(asset) != digest:
            raise ValueError(f"Comparison evidence changed: {name}")
    for row in [*data["findings"], *data["new_findings"], *data["changes"],
                *data["audio"]["changes"], *data["audio"].get("candidates", []),
                *(data["mixes"] or {}).get("changes", [])]:
        if any(k not in hashes for k in row["evidence"]) or any(
                p["file"] not in row["evidence"] for p in row.get("points", [])):
            raise ValueError("Unindexed comparison evidence")
    cfg = budget.check_config(data["viewing"])
    if receipt is None:
        return data
    local_only = cfg["mode"] == "local"
    if local_only:
        check_local_receipt(receipt, receipt.get("decisions"))
    require_hash(receipt, fingerprint(path), "Comparison review")
    author = source_name(receipt)
    seen, heard = labels(receipt, "seen"), labels(receipt, "heard")
    if cfg["mode"] == "speech" and seen:
        raise ValueError("Speech mode excludes picture review")
    extras, indexes = {}, {}
    pins = receipt.setdefault("extra_indexes", {})
    for name in seen:
        if name.startswith("extra/"):
            image = extra_picture(root, name, data, indexes)
            if recording and name not in pins:
                pins[name] = image["index_sha256"]
            if pins.get(name) != image["index_sha256"]:
                raise ValueError(f"Extra image index changed or not recorded: {name}")
            extras[name] = image
            hashes[name] = image["sha256"]
    if extras:
        data["extra_images"] = extras
    for paths, ext in ((seen, ".png"), (heard, ".wav")):
        if any(k not in hashes or not k.endswith(ext) for k in paths):
            raise ValueError(f"Expected indexed {ext} evidence in this comparison")
    viewed = set(seen + heard)
    available = dict(rows(data))
    for decision in array(receipt["decisions"], "decisions"):
        if local_only and (decision.get("basis") or decision.get("evidence")
                           or decision.get("verdict") != "dismissed"):
            raise ValueError("Use --issue ID --verdict dismissed --reason TEXT for a planned hold")
        if decision.get("basis") == "measurement":
            keys = strings(decision["issues"], "comparison IDs")
            if len(set(keys)) != len(keys) or not set(keys) <= available.keys() or decision.get("evidence"):
                raise ValueError("Use distinct open measurement IDs without playback evidence")
            measured_decision(data, [(key,available.pop(key)) for key in keys],
                              decision["verdict"], decision["reason"], author)
            continue
        key = text(decision["issue"], "comparison id")
        row = available.pop(key, None)
        if row is None:
            raise ValueError(f"Unknown or already resolved comparison row: {key}")
        proof = labels(decision, "evidence")
        missing = sorted(set(proof) - viewed)
        if missing:
            raise ValueError(f"Register evidence for {key} in --seen or --heard before citing: " +
                             ", ".join(missing))
        if local_only:
            if row["type"] not in STILLS or row["status"] not in ("pending", "present"):
                raise ValueError("Only an open freeze or duplicate-frame detection can be explained")
            row["basis"] = "declaration"
        elif not covers(row, proof, extras, key):
            raise ValueError(f"Log and cite all comparison points for {key} using matching frame sheets or these files: " +
                             (", ".join(row["evidence"]) or "no matching evidence, inspect the cuts separately"))
        verdict = decision["verdict"]
        if verdict not in ("fixed", "present", "unconfirmed", "dismissed"):
            raise ValueError("Invalid comparison verdict")
        if verdict == "fixed" and key.startswith("new:"):
            raise ValueError("A new candidate cannot be marked fixed in the cut that introduced it")
        a, b = row["segment"]
        start, end = data["common_segment"]
        if verdict in ("fixed", "dismissed"):
            if local_only and key.startswith("new:"):
                # Newly appended credits have no matching old frames. The editor
                # declares intent for a detection on the new file alone.
                if a < data["new"]["start_s"]-1e-6 or b > data["new"]["end_s"]+1e-6:
                    raise ValueError("Hold outside the new cut")
            elif a < start-1e-6 or b > end+1e-6:
                raise ValueError("Cannot close an issue outside the shared interval")
            if row.get("partial_audio"):
                raise ValueError("Cannot close a longer issue from a partial audio excerpt")
        row["automatic"] = dict(status=row["status"], verdict=row.get("verdict"))
        row["review_evidence"] = proof
        row.update(source=author, status=verdict, verdict=text(decision["reason"], "review reason"))
    data["reviewer"] = dict(source=author, seen=seen, heard=heard, unchecked=labels(receipt, "unchecked"))
    return data


def record(root, receipt, args):
    if args.measured:
        if (not all((args.issue, args.verdict, args.reason))
                or any((args.seen, args.heard, args.evidence))):
            raise ValueError("Use --measured --issue ID ... --verdict RESULT --reason TEXT without media receipts")
        receipt["decisions"].append(dict(issues=args.issue, verdict=args.verdict,
                                         basis="measurement", reason=args.reason))
    elif any((args.issue, args.verdict, args.reason, args.evidence)):
        if not all((args.issue, args.verdict, args.reason)) or len(args.issue) != 1:
            raise ValueError("Use one --issue, --verdict and --reason together")
        proof = args.evidence
        if not proof:
            row = dict(rows(load_object(local(root, "diff.json")))).get(args.issue[0])
            if row is None:
                raise ValueError("Unknown comparison issue")
            viewed = set(receipt["seen"] + receipt["heard"])
            proof = [path for path in row["evidence"] if path in viewed]
        receipt["decisions"].append(dict(issue=args.issue[0], verdict=args.verdict,
                                         reason=args.reason, evidence=proof))
    return load(root, receipt, recording=True)


def queue(data):
    seen = data.get("reviewer", {}).get("seen", [])
    return budget.comparison(data["viewing"], data["findings"] + data["new_findings"],
                             data["changes"], seen)


def write(data, out):
    en = data["lang"] == "en"
    for key, row in rows(data):
        row["id"] = key
        if key.startswith("new:"):
            if en:
                row["reason"] = english.describe(row)
        elif row.get("measurement"):
            row["reason"] = (english.LABELS if en else probe.LABELS).get(row["type"], row["type"])
        if en:
            measured = row.get("automatic", row)
            if measured.get("verdict"):
                orig = measured["verdict"]
                measured["verdict"] = diff_report.VERDICTS.get(orig, orig)
    next_list = carry(data)
    body = diff_report.english_markdown(data) if en else diff_report.markdown(data)
    write_json(out / "queue.json", queue(data))
    write_json(out / "issues.json", next_list)
    write_json(out / "diff.json", data)
    (out / "report.md").write_text(body, encoding="utf-8")
    (out / "brief.txt").write_bytes(diff_report.brief(data, next_list).encode("utf-8"))


def export(root, out, review, lang):
    data = load(root, load_object(review) if review else None)
    if lang == "zh" and data["lang"] == "en":
        diff_report.chinese_descriptions(data)
    if lang:
        data["lang"] = lang
    for name, digest in data["hashes"].items():
        dest = out / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(local(root, name), dest)
        if fingerprint(dest) != digest:
            raise ValueError(f"Evidence changed during export: {name}")
    write(data, out)
