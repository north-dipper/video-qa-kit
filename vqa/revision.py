"""Review a comparison without altering its measurements or either cut."""
import re
import shutil

from . import budget, diff_report, english, probe
from .media import fingerprint, write_json
from .records import array, load_object, local, require_hash, text

MEDIA = re.compile(r"pair-\d{8,}-\d{8,}\.png|(?:old|new)-(?:issue|audio_change|audio_candidate|mix_change)-\d{4,}\.wav")


def rows(data):
    for prefix, group in (("issue", "findings"), ("new", "new_findings")):
        for i, row in enumerate(data[group], 1):
            yield f"{prefix}:{i}", row


def carry(data):
    """Use the new cut's coordinate system. Do not reset closed issues to pending."""
    new = data["new"]
    result = dict(sha256=new["sha256"], issues=[], unmapped=[])
    for key, row in rows(data):
        if row["status"] in ("fixed", "dismissed"):
            continue
        current = key.startswith("new:")
        reason = row["verdict"] if "automatic" in row else row["reason"]
        target = dict(id=key, type=row["type"], reason=reason, segment=row["segment"])
        if "automatic" in row:
            target["source"] = row["source"]
        elif current or row.get("measurement"):
            target.update(source="program", status="pending")
        if current or data["same_timeline"]:
            target["frames"] = row["frames"]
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


def load(root, receipt):
    from .report import labels, source_name
    path = local(root, "diff.json")
    data = load_object(path)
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
    if not cfg["total"]:
        raise ValueError("Local mode is detector-only. Use a guided diff for viewing receipts")
    require_hash(receipt, fingerprint(path), "Comparison review")
    author = source_name(receipt)
    seen, heard = labels(receipt, "seen"), labels(receipt, "heard")
    for paths, ext in ((seen, ".png"), (heard, ".wav")):
        if any(k not in hashes or not k.endswith(ext) for k in paths):
            raise ValueError(f"Expected indexed {ext} evidence in this comparison")
    viewed = set(seen + heard)
    available = dict(rows(data))
    for decision in array(receipt["decisions"], "decisions"):
        key = text(decision["issue"], "comparison id")
        row = available.pop(key, None)
        if row is None:
            raise ValueError(f"Unknown or already resolved comparison row: {key}")
        proof = labels(decision, "evidence")
        if not proof or not set(proof) <= viewed or set(proof) != set(row["evidence"]):
            raise ValueError(f"Cite and log this row's comparison evidence for {key}: " +
                             (", ".join(row["evidence"]) or "no matching evidence, inspect the cuts separately"))
        verdict = decision["verdict"]
        if verdict not in ("fixed", "present", "unconfirmed", "dismissed"):
            raise ValueError("Invalid comparison verdict")
        if verdict == "fixed" and key.startswith("new:"):
            raise ValueError("A new candidate cannot be marked fixed in the cut that introduced it")
        a, b = row["segment"]
        start, end = data["common_segment"]
        if verdict in ("fixed", "dismissed"):
            if a < start-1e-6 or b > end+1e-6:
                raise ValueError("Cannot close an issue outside the shared interval")
            if row.get("partial_audio"):
                raise ValueError("Cannot close a longer issue from a partial audio excerpt")
        row["automatic"] = dict(status=row["status"], verdict=row.get("verdict"))
        row.update(source=author, status=verdict, verdict=text(decision["reason"], "review reason"))
    data["reviewer"] = dict(source=author, seen=seen, heard=heard)
    return data


def record(root, receipt, args):
    if any((args.issue, args.verdict, args.reason, args.evidence)):
        if not all((args.issue, args.verdict, args.reason, args.evidence)):
            raise ValueError("Use --issue, --verdict, --reason and --evidence together")
        receipt["decisions"].append(dict(issue=args.issue, verdict=args.verdict,
                                         reason=args.reason, evidence=args.evidence))
    load(root, receipt)


def queue(data, limit=None):
    seen = data.get("reviewer", {}).get("seen", [])
    return budget.comparison(data["viewing"], data["findings"] + data["new_findings"],
                             data["changes"], seen, limit)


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
    (out / "brief.txt").write_text(diff_report.brief(data, next_list), encoding="utf-8")


def export(root, out, review, lang):
    data = load(root, load_object(review) if review else None)
    if lang == "zh" and data["lang"] == "en":
        diff_report.chinese_descriptions(data)
    if lang:
        data["lang"] = lang
    for name in data["hashes"]:
        shutil.copyfile(local(root, name), out / name)
    write(data, out)
    print("Read brief.txt. Use issues.json for the next comparison.")
