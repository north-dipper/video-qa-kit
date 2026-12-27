"""Merge detector results and first-hand observations without upgrading guesses."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import budget, english, probe
from .issues import SOUND, issue_type
from .media import fingerprint, write_json
from .records import Packet, array, gaps, load_object, local, numbers, ranges, require_hash, seconds, strings, text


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


def source_frames(packet, keys, region=None):
    """A different corner of the same frame cannot clear a regional concern."""
    support = set()
    for key in keys:
        asset = packet.assets[key]
        if region is not None and asset.get("crop") is not None:
            x, y, w, h = region
            u, v, a, b = asset["crop"]
            if x+w <= u or u+a <= x or y+h <= v or v+b <= y:
                continue
        support.update(asset["frames"])
    return support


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

    def read(self):
        p, data = self.packet, self.data
        require_hash(data, p.digest, "Review")
        self.source = source_name(data)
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
            raise ValueError("Use --measured with subtitle or speech detector --probe IDs")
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
        elif key in p.signals:
            support = source_frames(p, proof, p.signals[key]["crop"])
            if not set(p.signals[key]["frames"]) <= support:
                raise ValueError(f"Cite all three frames in the affected region for {key}")
        elif key.startswith("suspect:") and key[8:] in p.suspects:
            row = p.suspects[key[8:]]
            support = source_frames(p, proof, row.get("crop"))
            a, b = min(row["frames"]), max(row["frames"])
            if not any(a-1 <= n <= b+1 for n in support):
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
        linked = any(k in p.candidates for k in targets) and any(k not in p.candidates for k in targets)
        if linked and (not ns or row.get("type") in SOUND):
            raise ValueError("Only group related picture events. Record audio and missing slots separately.")
        for target in targets:
            self.resolve(target, key, proof)
        self.findings.append(dict(id=key, source=self.source, segment=segment, frames=ns,
                                  subject=text(row.get("subject"), "subject"),
                                  type=text(row.get("type"), "type"),
                                  reason=text(row.get("reason"), "reason"), action=action,
                                  evidence=proof, confidence=confidence, status=status, addresses=targets))
        if linked:
            self.findings[-1]["linked_visual"] = True
            self.findings[-1]["linked_frames"] = sorted(set(ns).intersection(
                n for target in targets if target not in p.candidates
                for n in (p.signals[target] if target in p.signals else p.suspects[target[8:]])["frames"]))
        if gap:
            self.findings[-1].update(frame_kind="missing_slot", frames=gap["frames"], neighbors=gap["neighbors"])


def followups(p, review):
    indexed = p.selections.get("first", set()) | p.selections.get("second", set())
    rows = []
    for ident, signal in p.signals.items():
        ns = signal["frames"]
        observed = source_frames(p, review.seen, signal["crop"])
        rows.append(dict(id=ident, anchors=[signal["frame"]],
                         observation=f"第 {signal['frame']} 帧附近有局部突变，需结合动作判断。",
                         outcome=review.resolved.get(ident, "pending"), context=signal.get("evidence", []),
                         unviewed_neighbors=sorted(set(ns) - observed)))
    for ident, row in p.suspects.items():
        key = "suspect:" + ident
        observed = source_frames(p, review.seen, row.get("crop"))
        req = p.plan.get("followups", {}).get(ident, {})
        anchors = sorted(set(row["frames"]))
        neighbors = {i for n in anchors for i in (n-1, n+1) if 0 <= i < p.count}
        item = dict(id=key, anchors=anchors, outcome=review.resolved.get(key, "pending"),
                    observation=text(row.get("observation", "待复核"), "observation"),
                    context=p.contexts.get(ident, []),
                    unviewed_neighbors=sorted((neighbors | set(anchors)) - observed))
        if "search" in row:
            a, b = row["search"]
            item.update(search=[a, b], unplanned_ranges=req.get("unplanned_ranges"),
                        unexported_ranges=gaps(a, b, indexed),
                        unviewed_ranges=gaps(a, b, observed))
        rows.append(item)
    return rows


def compose(p, raw):
    config = budget.current(p)
    if config and config["mode"] == "local" and raw is not None:
        raise ValueError("Local mode is detector-only. Create a guided workspace for viewing receipts")
    if not config and raw and "peer" in raw:
        raise ValueError("Peer receipts need a pro workspace")
    review = Review(p, raw if raw is not None else {})
    if raw is not None:
        review.read()
    speech_only = config and config["mode"] == "speech"
    if speech_only and (review.seen or {"visual_semantics", "audio_visual_events"} & set(review.checked)):
        raise ValueError("Speech mode excludes pictures. Start a guided review to check visuals")
    unresolved = [item for key, item in p.candidates.items() if key not in review.resolved]
    findings = sorted(unresolved + review.findings, key=lambda item: item["segment"][0])
    suspects = followups(p, review)
    checked = list(p.probe["checked"])
    unchecked = [k for k in p.probe["unchecked"]
                 if not (k in ("visual_semantics", "audio_visual_events") and k in review.checked)]
    for k in review.checked:
        if k not in checked and k not in unchecked:
            checked.append(k)
    unchecked.extend(review.unchecked)
    for s in suspects:
        if s["outcome"] == "pending" or s.get("unviewed_ranges") or s["unviewed_neighbors"]:
            unchecked.append(s["id"])
    blockers = list(p.probe.get("speech", {}).get("gaps", []))
    if "timing_conflict" in blockers and "source" in review.heard and "audio_visual_events" in review.checked:
        blockers.remove("timing_conflict")
    if speech_only:
        blockers.append("picture excluded from speech review")
    usage = budget.usage(p, config, raw or {}) if config else None
    progress = budget.progress(p, review.full) if config and config["primary"] else None
    if progress and not progress["complete"]:
        if not progress["focused"]:
            blockers.append("run focus to finish the frame plan")
        else:
            blockers.append(f"full frames seen: {progress['planned_full']}/{progress['planned']}. "
                            "Check queue and record the remaining planned frames")
        if raw is not None:
            unchecked.append("planned_frames" if progress["focused"] else "focus_pass")
    peer = budget.peer_receipt(p, (raw or {}).get("peer"))
    if config and config["peer"] and not (peer and peer["agree"]):
        blockers.append("independent visual review not approved")
        unchecked.append("独立复核尚有分歧" if peer else "尚缺独立复核")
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
    blockers.extend(k for k in unchecked if k.startswith(("suspect:", "spot:")))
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
    exported = p.selections.get("first", set()) | p.selections.get("second", set())
    used = set(review.seen + review.heard) - {"source"}
    if peer:
        used.update(peer["seen"])
    for item in p.candidates.values():
        used.update(item["evidence"])
    used.update(p.overview)
    for keys in p.contexts.values():
        used.update(keys)
    for signal in p.signals.values():
        used.update(signal.get("evidence", []))
    data = dict(schema_version=1, file=Path(p.probe["file"]).name, sha256=p.digest,
                video=p.video, decision=decision, checked=checked, approval_blockers=blockers,
                unchecked=list(dict.fromkeys(unchecked)), findings=findings, suspects=suspects,
                dismissed=review.dismissed, resolutions=review.resolved,
                detector=dict(checked=p.probe["checked"], unchecked=p.probe["unchecked"],
                              candidates=list(p.candidates.values()), cuts=p.probe.get("cuts", []),
                              signals=list(p.signals.values())),
                coverage=dict(budget=p.plan.get("budget"), planned=p.plan.get("count"),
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
    if peer:
        data["peer"] = peer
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
    """Write the same structure consumed by Review, including grouped resolutions."""
    for key in args.target or []:
        if key.startswith("probe:"):
            raise ValueError(f"Use --probe {key} for a detector event. --target accepts spot: and suspect: IDs")
    if not (args.action and args.reason and args.evidence):
        raise ValueError("Supply --action, --reason and --evidence for a finding or dismissal")
    targets = ([args.probe] if args.probe else []) + (args.target or [])
    if len(set(targets)) != len(targets):
        raise ValueError("List each target once")
    if args.action == "dismiss":
        if not targets or any((args.type, args.subject, args.frames, args.segment, args.status, args.confidence)):
            raise ValueError("Dismissal needs --probe or --target, without new finding fields")
        for key in targets:
            data.setdefault("dismissed", []).append(dict(target=key, reason=args.reason,
                                                        evidence=args.evidence))
        return
    if args.probe:
        if args.probe not in p.candidates or any((args.type, args.subject, args.frames, args.segment)):
            raise ValueError("Use a valid --probe alone. Type, subject and timing come from the detector")
        item = p.candidates[args.probe]
        kind = item["type"]
        segment = item["segment"]
        if kind in SOUND or "neighbors" in item:
            ns = []
        else:
            covered = source_frames(p, [key for key in args.evidence if key in p.assets])
            ns = sorted(covered.intersection(item["frames"]))
            if kind in probe.speech.LABELS:
                # Older packets also indexed the frame preceding a cue.
                ns = [n for n in ns if n not in p.times or segment[0]-1e-6 <= p.times[n] < segment[1]]
            if not ns:
                hint = " For SRT evidence use --measured instead of an image." if kind in probe.speech.LABELS else ""
                raise ValueError("Evidence must show an affected frame inside the detector interval." + hint)
            if args.target:
                # Preserve the adjacent movement as well as the detector span.
                # A later measurement alone must not clear the visual question.
                for ident in args.target:
                    related = p.signals.get(ident) or (p.suspects.get(ident[8:]) if ident.startswith("suspect:") else None)
                    if not related:
                        raise ValueError(f"Unknown resolution target: {ident}")
                    extra = set(related["frames"]) & covered
                    if not any(min(item["frames"])-1 <= n <= max(item["frames"])+1 for n in extra):
                        raise ValueError(f"Record {ident} separately or cite adjacent frames for {args.probe}")
                    ns = sorted(set(ns) | extra)
                from .workspace import cached_scan
                timeline, *_ = cached_scan(p.root, load_object(local(p.root, "plan.json")))
                segment = [min(segment[0], float(timeline.times[ns[0]])),
                           max(segment[1], timeline.stop(ns[-1]))]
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
            timeline, *_ = cached_scan(p.root, initial)
            segment = [float(timeline.times[min(ns)]), timeline.stop(max(ns))]
        if kind in SOUND and not any(k.endswith(".wav") for k in args.evidence):
            raise ValueError("A sound finding requires a matching WAV excerpt")
        if kind not in SOUND and not any(k.endswith((".mp4", ".png")) for k in args.evidence):
            raise ValueError("A picture finding requires frame or clip evidence")
    data.setdefault("findings", []).append(dict(
        type=kind, subject=subject, frames=ns, segment=segment, status=args.status or "present",
        action=args.action, confidence=args.confidence or "medium", reason=args.reason,
        addresses=targets, evidence=args.evidence))


def record(args):
    """Validate an append against the workspace before replacing the receipt."""
    from . import revision
    root = args.work.resolve(strict=True)
    path = local(root, "review.json")
    original = fingerprint(path) if path.is_file() else None
    comparison = local(root, "diff.json")
    is_diff = comparison.exists()
    if is_diff:
        digest = fingerprint(comparison)
        initial = dict(sha256=digest, decisions=[])
    else:
        p = Packet(root)
        cfg = budget.current(p)
        if not cfg or cfg["mode"] == "local":
            raise ValueError("Use a guided review directory")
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
        raise ValueError("Supply --source human, engineering or ai:MODEL on the first record")
    prior = {field: len(labels(data, field)) for field in ("seen", "heard")}
    for field in ("seen", "heard", "checked", "unchecked"):
        data[field] = list(dict.fromkeys(labels(data, field) + getattr(args, field)))
    single = any((args.probe, args.target, args.type, args.frames, args.subject, args.segment,
                  args.action, args.confidence, args.status))
    if is_diff:
        if single or args.approve or args.checked:
            raise ValueError("For a diff use --issue, --verdict and --reason with --measured or --evidence")
        revision.record(root, data, args)
    elif args.measured:
        if (not args.probe or args.action not in ("fix", "decide") or not args.reason
                or (args.status and (args.action, args.status) != ("decide", "unconfirmed"))
                or any((args.approve, args.issue, args.verdict, args.target, args.type, args.subject,
                        args.frames, args.segment, args.confidence, args.evidence,
                        args.seen, args.heard, args.checked))):
            raise ValueError("Use --measured --probe probe:N --action fix|decide --reason TEXT "
                             "without playback receipts, evidence paths, overrides or approval")
        data.setdefault("measurements", []).append(dict(targets=args.probe, action=args.action,
                                                        reason=args.reason, probe_sha256=p.probe_hash))
        compose(p, data)
    else:
        if args.issue or args.verdict:
            raise ValueError("--issue and --verdict require a diff workspace")
        if args.probe:
            if len(args.probe) > 1:
                raise ValueError("Use a single --probe ID for a viewing or listening receipt")
            args.probe = args.probe[0]
        if single or args.reason or args.evidence:
            observation(p, data, args)
        if args.approve:
            data["approve"] = True
        compose(p, data)
    with TemporaryDirectory(dir=root) as tmp:
        dest = Path(tmp)/"review.json"
        write_json(dest, data)
        if path.is_symlink() or (fingerprint(path) if path.exists() else None) != original:
            raise ValueError("Review changed while recording. Read it again")
        dest.replace(path)
    seen, heard = len(data["seen"]), len(data["heard"])
    print(f"Added this time: views {seen-prior['seen']}, listens {heard-prior['heard']}. "
          f"Total: views {seen}, listens {heard}.")
    if is_diff:
        print("Run vqa report on this comparison to update the brief and next issue list in a new folder.")
    return 0


def export(work, out, review, lang=None):
    from .render import brief, render
    packet = Packet(work)
    data = compose(packet, load_object(review) if review is not None else None)
    data["lang"] = lang or ("en" if packet.probe.get("lang") == "en" else "zh")
    for row in data["detector"]["candidates"]:
        if data["lang"] == "en":
            row["reason"] = english.describe(row)
        elif packet.probe.get("lang") == "en":
            row["reason"] = row.get("reason_zh", probe.LABELS.get(row["type"], row["type"]))
    markdown, html = render(data)
    if out != work:
        for name in data["assets"]:
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local(packet.root, name), target)
    write_json(out / "report.json", data)
    (out / "brief.txt").write_text(brief(data), encoding="utf-8")
    (out / "report.md").write_text(markdown, encoding="utf-8")
    (out / "report.html").write_text(html, encoding="utf-8")
    return data


def run(ff, args, out):
    review = args.review
    if review is None:
        auto = local(args.work, "review.json")
        if auto.exists():
            review = auto
    if local(args.work, "diff.json").exists():
        from . import revision
        if args.require_ready:
            raise ValueError("A comparison cannot approve delivery. Use --require-ready on a single-cut review")
        return revision.export(args.work, out, review, args.lang)
    data = export(args.work, out, review, args.lang)
    count = len({row.get("measurement_group", i) for i,row in enumerate(data["findings"])})
    print(f"{data['decision']}: {count} findings. Open report.html.")
    return 3 if args.require_ready and data["decision"] != "ready" else 0
