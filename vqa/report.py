"""Merge detector results and first-hand observations without upgrading guesses."""
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from . import budget, english, probe
from .issues import SOUND, STILLS, check_local_receipt, issue_type
from .media import fingerprint, write_json
from .records import Packet, array, load_object, local, numbers, ranges, require_hash, seconds, strings, text


def template(digest):
    return dict(sha256=digest, source="", checked=[], unchecked=[], scope_notes=[], seen=[], heard=[],
                findings=[], dismissed=[], approve=False)


def labels(obj, key):
    return list(dict.fromkeys(strings(obj.get(key, []), key)))


def source_name(data):
    name = text(data.get("source"), "reviewer source")
    if name not in ("human", "engineering") and not (name.startswith("ai:") and name[3:].strip()):
        raise ValueError("Use human, engineering or ai:<model> as the reviewer source")
    return name


def source_frames(packet, keys):
    return {n for key in keys for n in packet.assets[key]["frames"]}


def segment_bounds(p, ns, segment):
    if len(array(segment, "segment")) != 2:
        raise ValueError("Use a [start, end] segment in seconds")
    a, b = map(seconds, segment)
    # Restore only a displayed boundary. A blanket tolerance could move an
    # unrelated frame into a half-open interval.
    if ns and min(ns) in p.times:
        start = p.times[min(ns)]
        if a == round(start, 4):
            a = start
        stop = p.times.get(max(ns)+1)
        if stop is not None and b == round(stop, 4):
            b = stop
    if b == round(p.video["end_s"], 4):
        b = p.video["end_s"]
    return [a, b]


class Review:
    def __init__(self, packet, data):
        self.packet = packet
        self.data = data
        self.seen = labels(data, "seen")
        self.heard = labels(data, "heard")
        self.checked = labels(data, "checked")
        self.unchecked = labels(data, "unchecked")
        self.notes = labels(data, "scope_notes")
        self.viewed = set()
        self.full = set()
        self.cropped_images = 0
        self.resolved = {}
        self.dismissed = []
        self.findings = []
        self.accepted = False

    def read(self, *, local_only=False):
        p, data = self.packet, self.data
        require_hash(data, p.digest, "Review")
        self.source = source_name(data)
        if local_only:
            check_local_receipt(data, data.get("dismissed"))
        approve = data.get("approve", False)
        if type(approve) is not bool:
            raise ValueError("approve must be true or false")
        self.accepted = approve
        if set(self.checked) & set(self.unchecked):
            raise ValueError("A check cannot be both completed and unchecked")
        for key in self.seen:
            if key not in p.assets or not key.endswith((".png", ".mp4")):
                raise ValueError(f"Unknown image or clip in seen: {key}")
            asset = p.assets[key]
            self.viewed.update(asset["frames"])
            if asset.get("crop") in (None, [0, 0, p.video["width"], p.video["height"]]):
                self.full.update(asset["frames"])
            elif key.endswith(".png"):
                self.cropped_images += 1
        for key in self.heard:
            if not p.video["has_audio"] or (key != "source" and (
                    key not in p.assets or not key.endswith(".wav"))):
                raise ValueError(f"Unknown listening evidence: {key}")
        if "visual_semantics" in self.checked and not self.seen:
            raise ValueError("Record images or clips in seen before claiming a visual review")
        if "audio_visual_events" in self.checked and not (self.seen and self.heard):
            raise ValueError("Checking sound against picture requires seen and heard receipts")
        for i, row in enumerate(array(data.get("findings", []), "findings"), 1):
            self.add_finding(row, i)
        for row in array(data.get("measurements", []), "measurements"):
            self.add_measurement(row)
        for row in array(data.get("dismissed", []), "dismissed"):
            key = text(row.get("target"), "dismissal target")
            if local_only:
                if (row.get("probe_sha256") != p.probe_hash or row.get("evidence")
                        or key in self.resolved or p.candidates.get(key, {}).get("type") not in STILLS):
                    raise ValueError("Explain one open freeze or duplicate-frame alert from this scan")
                self.resolved[key] = "dismissed"
                self.dismissed.append(dict(target=key, reason=text(row.get("reason"), "explanation"),
                                           evidence=[], source=self.source, basis="declaration"))
                continue
            proof = self.evidence(row)
            self.resolve(key, "dismissed", proof)
            self.dismissed.append(dict(target=key, reason=text(row.get("reason"), "counterevidence"),
                                       evidence=proof, source=self.source))

    def add_measurement(self, row):
        """Bind the decision to a detector row. This never adds viewing or listening credit."""
        p = self.packet
        targets = strings(row.get("targets"), "measurement targets")
        if not targets or len(targets) != len(set(targets)) or set(targets).intersection(self.resolved):
            raise ValueError("Missing or duplicate measurement target")
        if row.get("probe_sha256") != p.probe_hash:
            raise ValueError("Detector evidence changed since the measurement was recorded")
        items = [p.candidates.get(k) for k in targets]
        if not p.probe.get("speech") or any(not i or i["type"] not in probe.speech.LABELS for i in items):
            raise ValueError("Use --measured with subtitle or speech detector event IDs")
        action = row.get("action")
        if action not in ("fix", "decide"):
            raise ValueError("Measurements can request a fix or a decision, not dismiss a candidate")
        probe.speech.validate_decision(items, action, p.probe["speech"])
        group = targets[0]
        for target, item in zip(targets, items):
            # Keep the detector spans separate so diff can recheck each cue.
            key = f"review:{len(self.findings)+1}"
            self.resolved[target] = key
            self.findings.append(dict(item, id=key, addresses=[target], source=self.source,
                                      basis="measurement", measurement_group=group,
                                      probe_sha256=p.probe_hash, action=action,
                                      status="present" if action == "fix" else "unconfirmed",
                                      reason=text(row.get("reason"), "measurement decision")))

    def evidence(self, row):
        proof = labels(row, "evidence")
        allowed = set(self.seen + self.heard) - {"source"}
        if "source" in self.heard:
            # The excerpt is an attachment to a full listen, not a second listening receipt.
            allowed.update(f for row in self.packet.candidates.values()
                           for f in row["evidence"] if f.endswith(".wav"))
        missing = sorted(set(proof) - allowed)
        if missing:
            raise ValueError("Register evidence in --seen or --heard before citing: " + ", ".join(missing))
        if not proof:
            raise ValueError("Cite indexed files that you listed in seen or heard as evidence")
        return proof

    def resolve(self, key, value, proof):
        if key in self.resolved:
            raise ValueError(f"Duplicate resolution: {key}")
        p = self.packet
        if key in p.candidates:
            item = p.candidates[key]
            support = source_frames(p, proof)
            if item["type"] in SOUND:
                covered = set(proof).intersection(item["evidence"])
            elif "neighbors" in item:
                covered = set(item["neighbors"]) <= support
            else:
                covered = support.intersection(item["frames"])
            if not covered:
                raise ValueError(f"Evidence does not cover {key}")
        else:
            raise ValueError(f"Unknown resolution target: {key}")
        self.resolved[key] = value

    def add_finding(self, row, i):
        p = self.packet
        status = row.get("status")
        if status not in ("present", "unconfirmed"):
            raise ValueError("Reviewer findings use present or unconfirmed")
        action = row.get("action", "decide")
        if action not in ("fix", "decide") or (action == "fix" and status != "present"):
            raise ValueError("Only a confirmed finding can request a fix")
        confidence = row.get("confidence", "medium")
        if confidence not in ("high", "medium", "low"):
            raise ValueError("Invalid confidence")
        proof = self.evidence(row)
        ns = sorted(set(numbers(row.get("frames", []), p.count)))
        supported = source_frames(p, proof)
        missing = sorted(set(ns) - supported)
        if missing:
            hints = []
            for n in missing[:6]:
                choices = [k for k, asset in p.assets.items() if n in asset["frames"]]
                hints.append(f"frame {n}: " + (", ".join(choices[:3]) or "no indexed image"))
            raise ValueError(f"Finding {i} cites frames missing from its evidence "
                             f"({len(missing)} missing). " + "; ".join(hints))
        segment = segment_bounds(p, ns, row.get("segment"))
        a, b = segment
        if not 0 <= a < b <= p.video["end_s"] + 1e-5:
            raise ValueError("Finding outside source video")
        for n in ns:
            if n not in p.times:
                continue
            pts = p.times[n]
            if not a-1e-6 <= pts < b:
                distance = a-pts if pts < a else pts-b
                raise ValueError(f"Frame {n} at {pts:.9f}s outside [{a:g}, {b:g}) "
                                 f"by {distance:.9f}s. End is exclusive. Omit --segment to use --frames.")
        gap = None
        if not ns and row.get("type") == "dropped_frame":
            for target in labels(row, "addresses"):
                item = p.candidates.get(target, {})
                if item.get("frame_kind") == "missing_slot" and item["segment"] == segment:
                    gap = item
                    break
        if not ns and not gap and not any(path.endswith((".wav", ".mp4")) for path in proof):
            raise ValueError("Image evidence needs at least one observed frame number")
        if not ns and not gap and not any(
                lo < b and hi > a for path in proof
                for lo, hi in [p.assets[path].get("segment", (0, 0))]):
            raise ValueError("Cite a clip or audio excerpt within the finding segment")
        key = f"review:{i}"
        targets = labels(row, "addresses")
        for target in targets:
            self.resolve(target, key, proof)
        self.findings.append(dict(id=key, source=self.source, segment=segment, frames=ns,
                                  subject=text(row.get("subject"), "subject"),
                                  type=text(row.get("type"), "type"),
                                  reason=text(row.get("reason"), "reason"), action=action,
                                  evidence=proof, confidence=confidence, status=status, addresses=targets))
        if gap:
            self.findings[-1].update(frame_kind="missing_slot", frames=gap["frames"], neighbors=gap["neighbors"])


def compose(p, raw):
    config = budget.current(p)
    if raw is not None and "peer" in raw:
        raise ValueError("Unexpected reviewer field: peer")
    review = Review(p, raw if raw is not None else {})
    if raw is not None:
        review.read(local_only=bool(config and config["mode"] == "local"))
    speech_only = config and config["mode"] == "speech"
    if speech_only and (review.seen or {"visual_semantics", "audio_visual_events"} & set(review.checked)):
        raise ValueError("Speech mode excludes pictures. Start a visual review to check visuals")
    unresolved = [item for key, item in p.candidates.items() if key not in review.resolved]
    findings = sorted(unresolved + review.findings, key=lambda item: item["segment"][0])
    checked = list(p.probe["checked"])
    unchecked = [k for k in p.probe["unchecked"]
                 if not (k in ("visual_semantics", "audio_visual_events") and k in review.checked)]
    for k in review.checked:
        if k not in checked and k not in unchecked:
            checked.append(k)
    unchecked.extend(review.unchecked)
    blockers = list(p.probe.get("speech", {}).get("gaps", []))
    if "timing_conflict" in blockers and "source" in review.heard and "audio_visual_events" in review.checked:
        blockers.remove("timing_conflict")
    if speech_only:
        blockers.append("picture excluded from speech review")
    usage = budget.usage(p, config, raw or {}) if config else None
    progress = budget.progress(p, review.full) if config and config["primary"] else None
    if progress and len(review.full) < p.count:
        blockers.append(f"Full frames viewed: {len(review.full)}/{p.count}. Only full coverage allows approval.")
        if raw is not None:
            unchecked.append("planned_frames")
    overview = p.selections.get("first", set())
    if not overview or not overview <= review.full:
        blockers.append("complete overview not seen in full framing")
    needed = {"visual_semantics"}
    if p.video["has_audio"]:
        needed.add("audio_visual_events")
        if "source" not in review.heard:
            blockers.append("full soundtrack not heard")
    blockers.extend(sorted(needed - set(review.checked)))
    blockers.extend(item["id"] for item in findings)
    if review.unchecked:
        blockers.append("unchecked: " + ", ".join(review.unchecked))
    has_fix = any(f.get("action") == "fix" for f in findings)
    if has_fix:
        decision = "fix"
    elif review.accepted and not blockers:
        decision = "ready"
    else:
        decision = "review"
    if review.accepted and decision != "ready":
        raise ValueError("Cannot approve: " + " / ".join(blockers)
                         + ". Leave approve=false for a partial review.")
    exported = p.selections.get("first", set())
    used = set(review.seen + review.heard) - {"source"}
    for item in p.candidates.values():
        used.update(item["evidence"])
    used.update(p.overview)
    data = dict(schema_version=1, file=Path(p.probe["file"]).name, sha256=p.digest,
                video=p.video, decision=decision, checked=checked, approval_blockers=blockers,
                unchecked=list(dict.fromkeys(unchecked)), findings=findings,
                dismissed=review.dismissed, resolutions=review.resolved,
                detector=dict(checked=p.probe["checked"], unchecked=p.probe["unchecked"],
                              candidates=list(p.candidates.values()), cuts=p.probe.get("cuts", []),
                              signals=p.probe.get("signals", [])),
                coverage=dict(planned=p.plan.get("count"),
                              exported=len(exported), viewed=len(review.viewed), full_frames=len(review.full),
                              crop_only=len(review.viewed - review.full), cropped_images=review.cropped_images,
                              full_frame_ranges=ranges(review.full), crop_only_ranges=ranges(review.viewed - review.full),
                              additional_viewed=len(review.viewed - exported),
                              viewed_ranges=ranges(review.viewed), images=sum(x.endswith(".png") for x in review.seen),
                              clips=sum(x.endswith(".mp4") for x in review.seen)),
                overview=p.overview, assets={key: p.assets[key] for key in sorted(used)})
    if usage:
        data["usage"] = usage
    if progress:
        data["coverage"].update(progress)
    if "speech" in p.probe:
        data["speech"] = p.probe["speech"]
    if "caption_steps" in p.probe:
        data["detector"]["caption_steps"] = p.probe["caption_steps"]
    if "audio" in p.probe:
        data["audio"] = p.probe["audio"]
    if raw is not None:
        data["reviewer"] = dict(source=review.source, checked=review.checked, unchecked=review.unchecked,
                                scope_notes=review.notes,
                                approve=review.accepted, seen=review.seen, heard=review.heard)
    for item in findings:
        item["priority"] = probe.priority(item)
    return data


def observation(p, data, args):
    """Resolve a numbered event or add a free observation using receipts already logged."""
    if not (args.action and args.reason):
        raise ValueError("Supply --action and --reason")
    targets = [args.probe] if args.probe else []
    if args.probe and args.probe not in p.candidates:
        raise ValueError(f"Unknown event: {args.probe}")
    proof = args.evidence
    if not proof:
        if args.probe:
            candidate = p.candidates[args.probe]
            if candidate["type"] in SOUND:
                proof = [k for k in candidate["evidence"] if k in data["heard"] or "source" in data["heard"]]
            else:
                want = set(candidate.get("neighbors", candidate["frames"]))
                proof = [k for k in data["seen"] if want.intersection(p.assets[k]["frames"])]
        elif args.frames:
            proof = [k for k in data["seen"] if set(args.frames).intersection(p.assets[k]["frames"])]
    if not proof:
        raise ValueError("No matching evidence. Use --seen or --heard for actual observations.")
    if args.action == "dismiss":
        if not targets:
            raise ValueError("Dismiss a numbered event with --dismiss ID REASON")
        data.setdefault("dismissed", []).append(dict(target=args.probe, reason=args.reason, evidence=proof))
        return
    if args.probe:
        if any((args.type, args.subject, args.frames, args.segment)):
            raise ValueError("Use a numbered event alone. Type, subject and timing come from the detector")
        item = p.candidates[args.probe]
        kind = item["type"]
        segment = item["segment"]
        if kind in SOUND or "neighbors" in item:
            ns = []
        else:
            covered = source_frames(p, [key for key in proof if key in p.assets])
            ns = sorted(covered.intersection(item["frames"]))
            if kind in probe.speech.LABELS:
                # Older packets also indexed the frame preceding a cue.
                ns = [n for n in ns if n not in p.times or segment[0]-1e-6 <= p.times[n] < segment[1]]
            if not ns:
                hint = " For SRT evidence use --measured instead of an image." if kind in probe.speech.LABELS else ""
                raise ValueError("Evidence must show an affected frame inside the detector interval." + hint)
        titles = english.LABELS if p.probe.get("lang") == "en" else probe.LABELS
        subject = titles.get(kind, kind)
    else:
        kind = issue_type(args.type, "Finding")
        subject = text(args.subject, "--subject")
        ns = numbers(args.frames or [], p.count)
        segment = segment_bounds(p, ns, args.segment) if args.segment else None
        if not segment:
            if not ns:
                raise ValueError("Give --frames or a --segment in seconds")
            from .workspace import cached_scan
            initial = load_object(local(p.root, "plan.json"))
            require_hash(initial, p.digest, "First plan")
            if "scan" not in initial:
                raise ValueError("Supply --segment for a workspace without saved timestamps")
            timeline = cached_scan(p.root, initial)
            segment = [float(timeline.times[min(ns)]), timeline.stop(max(ns))]
        if kind in SOUND and not any(k.endswith(".wav") for k in proof):
            raise ValueError("A sound finding requires a matching WAV excerpt")
        if kind not in SOUND and not any(k.endswith((".mp4", ".png")) for k in proof):
            raise ValueError("A picture finding requires frame or clip evidence")
    data.setdefault("findings", []).append(dict(
        type=kind, subject=subject, frames=ns, segment=segment, status=args.status or "present",
        action=args.action, confidence=args.confidence or "medium", reason=args.reason,
        addresses=targets, evidence=proof))


def viewed_pages(keys, pages):
    """Allow a short list of explicitly viewed sheet numbers, never infer all."""
    for key in keys:
        if not re.fullmatch(r"[0-9]+(-[0-9]+)?", key):
            yield key
            continue
        limits = key.split("-")
        start, last = int(limits[0]), int(limits[-1])
        if not 1 <= start <= last <= len(pages):
            raise ValueError(f"Invalid sheet {key}. Numbered sheets start at 1 and end at {len(pages)}.")
        yield from pages[start-1:last]


def decisions(p, data, args):
    local_only = budget.current(p)["mode"] == "local"
    if local_only and (not args.events or args.measured or args.evidence
                       or any(action != "dismiss" for action, _, _ in args.events)):
        raise ValueError("For an intentional hold use --source human --dismiss ID REASON")
    if args.measured and (not args.events or args.seen or args.heard or args.checked
                          or args.approve or args.evidence):
        raise ValueError("Use --measured with --fix or --decide, separately from media or approval")
    if args.events:
        if any((args.type, args.subject, args.frames, args.segment, args.reason, args.action,
                args.confidence, args.status)):
            raise ValueError("Record a new observation separately from numbered events")
        for action, ids, why in args.events:
            if not re.fullmatch(r"[1-9][0-9]*(,[1-9][0-9]*)*", ids):
                raise ValueError("Use event numbers such as 1 or 1,2")
            targets = ["probe:"+n for n in ids.split(",")]
            if local_only:
                for key in targets:
                    data.setdefault("dismissed", []).append(dict(target=key, reason=why,
                                                                 probe_sha256=p.probe_hash))
            elif args.measured:
                data.setdefault("measurements", []).append(dict(
                    targets=targets, action=action, reason=why, probe_sha256=p.probe_hash))
            else:
                for key in targets:
                    args.probe, args.action, args.reason = key, action, why
                    observation(p, data, args)
    elif any((args.type, args.subject, args.frames, args.segment, args.reason, args.action,
              args.confidence, args.status, args.evidence)):
        args.probe = None
        observation(p, data, args)


def receipt_hash(root):
    path = local(root, "review.json")
    return fingerprint(path) if path.exists() else None


def update_latest(root, original, content, receipt=None):
    """Keep one stable brief for listeners. Archive only distinct, successful changes."""
    lock = root/".vqa-writing"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("Another writer is updating this review. Retry after it finishes.") from None
    try:
        if receipt_hash(root) != original:
            raise ValueError("Review changed while preparing the brief. Read it again")
        path = local(root, "review.json")
        brief = local(root, "brief.txt")
        before = brief.read_bytes() if brief.exists() else None
        with TemporaryDirectory(dir=root) as tmp:
            staged = Path(tmp)/"brief.txt"
            if before != content:
                staged.write_bytes(content)
                if before is not None:
                    history = local(root, "history")
                    history.mkdir(exist_ok=True)
                    index = 1
                    while True:
                        saved = history/f"brief-{index:04d}.txt"
                        try:
                            with saved.open("xb") as file:
                                file.write(before)
                            break
                        except FileExistsError:
                            index += 1
            if receipt is not None:
                backup = Path(tmp)/"previous.json"
                if original is not None:
                    shutil.copyfile(path, backup)
                dest = Path(tmp)/"review.json"
                write_json(dest, receipt)
                dest.replace(path)
            if before != content:
                try:
                    staged.replace(brief)
                except OSError:
                    if receipt is not None:
                        if original is None:
                            path.unlink()
                        else:
                            backup.replace(path)
                    raise
    finally:
        lock.rmdir()


def record(args):
    """Validate an append against the workspace before replacing the receipt."""
    from . import revision
    root = args.work.resolve(strict=True)
    path = local(root, "review.json")
    original = receipt_hash(root)
    comparison = local(root, "diff.json")
    is_diff = comparison.exists()
    if is_diff:
        digest = fingerprint(comparison)
        initial = dict(sha256=digest, decisions=[])
    else:
        p = Packet(root)
        cfg = budget.current(p)
        if not cfg:
            raise ValueError("Use a review directory")
        digest = p.digest
        initial = template(digest)
    data = load_object(path) if path.exists() else initial
    require_hash(data, digest, "Review")
    if data.get("approve"):
        raise ValueError("Cannot append to an approved review")
    if args.source:
        if data.get("source") and data["source"] != args.source:
            raise ValueError("Cannot change reviewer in an existing review")
        data["source"] = args.source
    if not data.get("source"):
        raise ValueError("Supply --source human, engineering or ai:NAME on the first record")
    prior = {field: len(labels(data, field)) for field in ("seen", "heard")}
    if not is_diff:
        args.seen = list(viewed_pages(args.seen, p.overview))
        if any(key not in p.assets for key in args.seen):
            raise ValueError("Unknown media in --seen")
    for field in ("seen", "heard", "checked", "unchecked"):
        data[field] = list(dict.fromkeys(labels(data, field) + getattr(args, field)))
    if is_diff:
        if any((args.events, args.type, args.frames, args.subject, args.segment,
                args.action, args.confidence, args.status, args.approve, args.checked)):
            raise ValueError("For a comparison use --issue, --verdict and --reason")
        result = revision.record(root, data, args)
        summary = revision.diff_report.brief(result, revision.carry(result))
    else:
        if args.issue or args.verdict:
            raise ValueError("--issue and --verdict require a comparison")
        decisions(p, data, args)
        if args.approve:
            data["approve"] = True
        from .render import brief
        result = localized(p, data)
        summary = brief(result)
    update_latest(root, original, summary.encode("utf-8"), data)
    seen, heard = len(data["seen"]), len(data["heard"])
    if result["lang"] == "en":
        print(f"Added this time: views {seen-prior['seen']}, listens {heard-prior['heard']}. "
              f"Total: views {seen}, listens {heard}.")
    else:
        print(f"本次新增观看 {seen-prior['seen']} 项，试听 {heard-prior['heard']} 项。"
              f"累计观看 {seen} 项，试听 {heard} 项。")
    print(summary.splitlines()[0])
    print(root/"brief.txt")
    return 0


def localized(packet, receipt, lang=None):
    data = compose(packet, receipt)
    data["lang"] = lang or ("en" if packet.probe.get("lang") == "en" else "zh")
    for row in data["detector"]["candidates"]:
        if data["lang"] == "en":
            row["reason"] = english.describe(row)
        elif packet.probe.get("lang") == "en":
            row["reason"] = row.get("reason_zh", probe.LABELS.get(row["type"], row["type"]))
    return data


def export(work, out, review, lang=None):
    from .render import brief, render
    packet = Packet(work)
    data = localized(packet, load_object(review) if review is not None else None, lang)
    markdown, html = render(data)
    if out != work:
        for name in data["assets"]:
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local(packet.root, name), target)
    write_json(out / "report.json", data)
    (out / "brief.txt").write_bytes(brief(data).encode("utf-8"))
    (out / "report.md").write_text(markdown, encoding="utf-8")
    (out / "report.html").write_text(html, encoding="utf-8")
    return data


def run(ff, args, out):
    review = args.review
    if review is None:
        args.original_receipt = receipt_hash(args.work)
        auto = local(args.work, "review.json")
        if auto.exists():
            review = auto
    if local(args.work, "diff.json").exists():
        from . import revision
        if args.require_ready:
            raise ValueError("A comparison cannot approve delivery. Use --require-ready on a single-cut review")
        return revision.export(args.work, out, review, args.lang)
    data = export(args.work, out, review, args.lang)
    return 3 if args.require_ready and data["decision"] != "ready" else 0
