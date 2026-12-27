"""Limit media offered to an assistant. No provider calls or price estimates."""
from itertools import zip_longest
import json
from random import SystemRandom
from shutil import copyfile

from .media import write_json
from .records import Packet, load_object, local, ranges, require_hash, strings, text

# Default source frames, primary images, independent images.
MODES = {"local": (0, 0, 0), "speech": (0, 0, 0), "quick": (64, 8, 0), "standard": (144, 20, 0),
         "deep": (240, 40, 0), "pro": (240, 40, 8)}
NAMES = dict(local="纯程序", speech="字幕与声音", quick="快速", standard="标准", deep="深度", pro="专业")


def policy(mode, maximum=None):
    if mode not in MODES:
        raise ValueError("Unknown review mode")
    _, lead, second = MODES[mode]
    if maximum is not None:
        if type(maximum) is not int or not 1 <= maximum <= lead + second:
            raise ValueError(f"--max-images can only lower the {mode} allowance ({lead+second})")
        if second and maximum < 2:
            raise ValueError("Pro needs at least two images across both reviewers")
        if second:
            second = min(second, max(1, maximum // 5))
        lead = maximum - second
    return dict(mode=mode, primary=lead, peer=second, total=lead+second)


def for_args(args):
    return policy(getattr(args, "mode", "standard"), getattr(args, "max_images", None))


def overview_limit(video, config):
    # Reserve at least half the pictures for the second pass and extra evidence.
    per_page = 16 if video.width >= video.height else 10
    return per_page * max(1, config["primary"] // 2)


def check_config(value):
    if not isinstance(value, dict) or any(type(value.get(k)) is not int for k in ("primary", "peer", "total")):
        raise ValueError("Invalid viewing allowance")
    expected = policy(value["mode"], value["total"] or None)
    if value != expected:
        raise ValueError("Inconsistent viewing allowance")
    return expected


def current(p):
    config = p.probe.get("viewing")
    if p.plan and p.plan.get("viewing") != config:
        raise ValueError("Probe and plan have different viewing allowances")
    if config is None:
        return None  # Legacy workspaces and standalone probe output.
    config = check_config(config)
    if not p.plan and config["mode"] not in ("local", "speech"):
        if p.selections:
            raise ValueError("Missing plan for guided review")
        return None  # Reporting directly on a guided workspace's probe/ only.
    return config


def pictures(p, data):
    keys = list(dict.fromkeys(strings(data.get("seen", []), "seen")))
    if any(k not in p.assets or not k.endswith((".png", ".mp4")) for k in keys):
        raise ValueError("Unknown media in viewing receipts")
    return [k for k in keys if k.endswith(".png")]


def meter(p, keys, maximum):
    pixels = sum(p.assets[k]["size"][0] * p.assets[k]["size"][1] for k in keys)
    return dict(limit=maximum, images=len(keys), pixels=pixels,
                left=max(0, maximum-len(keys)), over=max(0, len(keys)-maximum))


def usage(p, config, data):
    main = meter(p, pictures(p, data), config["primary"])
    peer = data.get("peer", {})
    if not isinstance(peer, dict) or ("peer" in data and not config["peer"]):
        raise ValueError("A separate peer review is only available in pro mode")
    other = meter(p, pictures(p, peer), config["peer"])
    # An image opened by both reviewers is charged to both, not to just one.
    total = {k: main[k] + other[k] for k in ("limit", "images", "pixels", "over")}
    total["left"] = max(0, total["limit"] - total["images"])
    # A manual overrun on one role must not buy more views on the other.
    for role in (main, other):
        role["left"] = min(role["left"], total["left"])
    return dict(mode=config["mode"], primary=main, peer=other, **total)


def progress(p, full):
    """Count unique planned positions, never the number of files or exported tiles."""
    planned = {row["frame"] for row in p.plan.get("frames", [])}
    missing = planned - full
    focused = "second" in p.selections
    return dict(focused=focused, planned=len(planned), planned_full=len(planned)-len(missing),
                missing_full_ranges=ranges(missing), complete=focused and bool(planned) and not missing)


def peer_receipt(p, data):
    if not data:
        return None
    if "second" not in p.selections:
        raise ValueError("Finish focus before recording an independent review")
    from .report import source_name
    keys = pictures(p, data)
    if not keys or any(not v.endswith(".png") for v in data["seen"]):
        raise ValueError("A visual peer review needs indexed images")
    if type(data.get("agree")) is not bool:
        raise ValueError("Peer agree must be true or false")
    return dict(source=source_name(data), seen=keys, agree=data["agree"],
                note=text(data.get("note"), "peer observations"))


def rotate(groups):
    for batch in zip_longest(*groups):
        yield from (v for v in batch if v is not None)


def candidates(p):
    """Overview first. Then interleave independent suspicions before generic detail."""
    for path in p.overview:
        yield path, "overview"
    for ident in sorted(p.events, key=lambda k: {"high": 0, "low": 2}.get(
            p.candidates[k].get("priority"), 1)):
        for path in p.events[ident]:
            yield path, ident
    for item in p.signals.values():
        for path in item.get("evidence", []):
            yield path, item["id"]
    groups = [[(key, "suspect:" + ident) for key in keys] for ident, keys in p.contexts.items()]
    yield from rotate(groups)
    # Explicit follow-ups should beat another generic evidence page.
    for key in p.assets:
        if key.startswith("extra/") and key.endswith(".png") and "columns" in p.assets[key]:
            yield key, "extra"
    for key in p.assets:
        if key.startswith("extra/") and key.endswith(".png") and "columns" not in p.assets[key]:
            yield key, "extra"
    if "second" not in p.selections:
        return
    targets = set()
    for item in p.candidates.values():
        if any(k.endswith(".png") for k in item["evidence"]):
            targets.update(item.get("neighbors", item["frames"]))
    # Pages covering technical hits come first. Extra context still remains on disk.
    for key in sorted(p.detail, key=lambda k: -len(targets.intersection(p.assets[k]["frames"]))):
        yield key, "detail"


def missed_probes(p, represented, full):
    """Cover at least one affected frame per event before redundant angles or padding."""
    if "second" not in p.selections:
        return
    missing, context = [], []
    covered = {n for n, crop in represented if crop == full}
    for ident, item in p.candidates.items():
        frames = set(item.get("neighbors", item["frames"]))
        found = bool(frames & covered)
        for key in item["evidence"]:
            if not key.endswith(".png"):
                continue
            n, = p.assets[key]["frames"]
            if n in frames and n not in covered and (not found or "neighbors" in item):
                missing.append((key, ident))
                found = True
            else:
                context.append((key, ident))
    yield from missing
    yield from context


def shortlist(p, config, data, limit=None):
    totals = usage(p, config, data)
    left = totals["primary"]["left"]
    if limit is not None:
        left = min(left, limit)
    opened = set(pictures(p, data))
    full = (0, 0, p.video["width"], p.video["height"])
    def tiles(k):
        info = p.assets[k]
        crop = tuple(info.get("crop") or full)
        return {(n, crop) for n in info["frames"]}

    represented, rendered = set(), set()
    # Extra stills are often an intentional higher-resolution look at a tile.
    # Don't suppress these unless that exact path or a larger extra was covered.
    extras = {}
    def remember(key):
        coords = tiles(key)
        represented.update(coords)
        rendered.update(p.tiles.get(key, ()))
        if key.startswith("extra/"):
            area = meter(p, [key], 1)["pixels"] / max(1, len(coords))
            for tile in coords:
                extras[tile] = max(extras.get(tile, 0), area)

    for path in opened:
        remember(path)
    covered = {n for n, crop in represented if crop == full}
    progress_now = progress(p, covered) if p.plan else None
    if progress_now:
        # Keep the potentially long list in report.json, not every queue reply.
        progress_now.pop("missing_full_ranges")
    # When the remaining allowance just fits the whole-frame pages, reserve
    # those slots before offering redundant event views or regional crops.
    reserve = [k for k in p.overview + p.detail if not tiles(k) <= represented]
    available = totals["primary"]["left"]
    protect = (config["mode"] != "quick" and "second" in p.selections
               and len(reserve) <= available)
    result, deferred, skipped, identical = [], 0, 0, 0
    def ranked():
        yield from candidates(p)
        yield from missed_probes(p, represented, full)

    for path, why in ranked():
        if path in opened:
            continue
        coords = tiles(path)
        if (why == "detail" and config["mode"] == "quick"
                and len(p.tiles.get(path, ())) == 1 and p.tiles[path] <= rendered):
            identical += 1
            continue
        if why == "extra":
            area = meter(p, [path], 1)["pixels"] / max(1, len(coords))
            redundant = all(extras.get(tile, 0) >= area for tile in coords)
        else:
            redundant = coords <= represented
        if redundant:
            skipped += 1
            continue
        if protect and path not in reserve and len(result) < left:
            combined = represented | coords
            remaining = sum(not tiles(k) <= combined for k in reserve)
            if remaining > available - len(result) - 1:
                deferred += 1
                continue
        if len(result) == left:
            deferred += 1
            continue
        remember(path)
        opened.add(path)
        result.append(dict(path=path, reason=why))
    keys = [r["path"] for r in result]
    return dict(sha256=p.digest, mode=config["mode"], usage=totals, coverage=progress_now,
                stage=config["mode"] if not config["total"] else
                      "detail" if "second" in p.selections else "overview",
                next=result, next_pixels=meter(p, keys, len(keys))["pixels"],
                skipped_repeats=skipped, identical_pages=identical, deferred=deferred)


def state(args):
    p = Packet(args.work)
    config = current(p)
    if config is None:
        config = policy("deep" if p.overview else "local")
    path = args.review or local(p.root, "review.json")
    data = {}
    if args.review is not None or path.exists():
        data = load_object(path)
        require_hash(data, p.digest, "Viewing receipts")
    return p, config, data


def queue(ff, args, out):
    root = args.work.resolve(strict=True)
    if local(root, "diff.json").exists():
        from . import revision
        receipt = args.review or local(root, "review.json")
        data = revision.load(root, load_object(receipt) if args.review or receipt.exists() else None)
        result = revision.queue(data, args.limit, root)
    else:
        p, config, data = state(args)
        result = shortlist(p, config, data, args.limit)
    if out is not None:
        for item in result["next"]:
            key = item["path"]
            dest = out/key
            dest.parent.mkdir(parents=True, exist_ok=True)
            copyfile(local(root, key), dest)
        write_json(out/"queue.json", result)
        return 0
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


def peer(ff, args, out):
    """Give the second reader only the images, never the earlier conclusions."""
    p, config, data = state(args)
    if not config["peer"] or "second" not in p.selections:
        raise ValueError("Use --mode pro and finish focus before preparing an independent review")
    used = set(pictures(p, data.get("peer", {})))
    left = usage(p, config, data)["peer"]["left"]
    if left < 1:
        raise ValueError("No peer images remaining")
    leads = []
    for item in data.get("findings", []):
        for k in strings(item.get("evidence", []), "evidence"):
            if k not in p.assets:
                raise ValueError("Unknown peer evidence")
            if k.endswith(".png"):
                leads.append(k)
    leads.extend(k for k, why in candidates(p) if why.startswith(("spot:", "suspect:")))
    rng = SystemRandom()
    other = [k for k in p.detail + p.overview if k not in used and k not in leads]
    rng.shuffle(other)
    leads = list(dict.fromkeys(k for k in leads if k not in used))
    split = max(1, (left*3)//4)
    selected = (leads[:split] + other + leads[split:])[:left]
    if not selected:
        raise ValueError("No remaining images for peer review")
    rng.shuffle(selected)
    folder = out / "images"
    folder.mkdir()
    mapping = {}
    for i, key in enumerate(selected, 1):
        alias = f"{i:02d}.png"
        copyfile(local(p.root, key), folder/alias)
        mapping[alias] = key
    write_json(out/"key.json", dict(sha256=p.digest, mapping=mapping))
    print(f"{len(mapping)} images. Share only images/ with the independent reader.")


def comparison(config, findings, changes, seen=(), limit=None, extras=()):
    """Never drop actual evidence. Shortlist pairs that need judgment first."""
    def rows(items, label):
        return [[(k, label) for k in item["evidence"] if k.endswith(".png")] for item in items]
    new = [c for c in changes if c["outside_issues"]]
    leads = [f for f in findings if f["status"] not in ("fixed", "dismissed")]
    # Alternate issue and unexpected-change groups so a long issue list
    # cannot displace every off-list change when the allowance is small.
    fixed = [f for f in findings if f["status"] == "fixed"]
    groups = rotate([rows(leads, "issue"), rows(new, "outside"), rows(fixed, "recheck")])
    order = [(k, "extra") for k in extras]
    order.extend(rotate(groups))
    order.extend(rotate(rows([c for c in changes if not c["outside_issues"]], "change")))
    unique = {}
    for path, why in order:
        unique.setdefault(path, why)
    viewed = set(seen)
    covered = {k for row in findings if row.get("review_evidence") and row["status"] != "unconfirmed"
               for k in row["evidence"]}
    # Another content question on that same frame can still need both cuts.
    for row in leads:
        if not row.get("review_evidence") or row["status"] == "unconfirmed":
            covered.difference_update(row["evidence"])
    available = [k for k in unique if k not in viewed and k not in covered]
    left = max(0, config["primary"]-len(viewed))
    selected = available[:min(left, limit) if limit is not None else left]
    return dict(mode=config["mode"], limit=config["primary"], viewed=len(viewed), left=left,
                over=max(0, len(viewed)-config["primary"]),
                next=[dict(path=k, reason=unique[k]) for k in selected],
                deferred=len(available)-len(selected), skipped_repeats=len(order)-len(unique))
