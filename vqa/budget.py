"""Bound the pictures offered to a reviewer. Count only actual viewing receipts."""
from itertools import zip_longest

from .records import ranges, strings

MODES = ("local", "visual", "speech")
MAX_IMAGES = 9


def policy(mode):
    if mode not in MODES:
        raise ValueError("Expected --mode local, visual or speech")
    limit = MAX_IMAGES if mode == "visual" else 0
    return dict(mode=mode, primary=limit, total=limit)


def for_args(args):
    return policy(getattr(args, "mode", "visual"))


def check_config(value):
    if not isinstance(value, dict) or value != policy(value.get("mode")):
        raise ValueError("Invalid viewing allowance")
    return value


def current(p):
    config = p.probe.get("viewing")
    if config is None:
        return None
    config = check_config(config)
    if config["primary"] and (not p.plan or p.plan.get("viewing") != config):
        raise ValueError("Missing or inconsistent review frame index")
    return config


def pictures(p, data):
    keys = list(dict.fromkeys(strings(data.get("seen", []), "seen")))
    if any(k not in p.assets or not k.endswith((".png", ".mp4")) for k in keys):
        raise ValueError("Unknown media in viewing receipts")
    return [k for k in keys if k.endswith(".png")]


def usage(p, config, data):
    keys = pictures(p, data)
    pixels = sum(p.assets[k]["size"][0] * p.assets[k]["size"][1] for k in keys)
    return dict(mode=config["mode"], images=len(keys), pixels=pixels)


def progress(p, full):
    planned = p.selections["first"]
    # Walk the observed ranges without materializing every frame of a long movie.
    gaps = []
    start = 0
    for a, b in ranges(full):
        if start < a:
            gaps.append([start, a-1])
        start = b+1
    if start < p.count:
        gaps.append([start, p.count-1])
    return dict(planned=len(planned), planned_full=len(planned & full),
                sample_complete=bool(planned) and planned <= full,
                missing_full_ranges=gaps, complete=not gaps)


def rotate(groups):
    for batch in zip_longest(*groups):
        yield from (v for v in batch if v is not None)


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
