"""Issue names shared by the reviewer CLI and the revision reader."""
from difflib import get_close_matches
from . import speech


# Only checks repeatable from the two files can have a measured verdict.
STILLS = {"duplicate_frame", "freeze"}
REPEATABLE = {"black_frames", "flash_frame", *STILLS,
              "dropped_frame", "silence", "clipping"}
SOUND = {"loudness", "true_peak", "clipping", "silence", "av_offset",
         "audio", "pop", "audio_change", "audio_candidate", "mix_change"}
SOUND.update(speech.SOUND)
TYPES = sorted(REPEATABLE | SOUND | set(speech.LABELS) | {
    "timestamp_gap", "timestamp_order", "visual", "visual_change", "anatomy",
    "motion_jump", "mirrored_segment", "text_cut", "continuity", "sync", "unexpected_insert",
})


def check_local_receipt(data, decisions):
    """An editor can explain a planned hold without claiming a media review."""
    if (data.get("source") != "human" or not decisions or
            any(data.get(k) for k in ("seen", "heard", "checked", "unchecked", "approve",
                                      "scope_notes", "measurements", "findings", "extra_indexes"))):
        raise ValueError("Local mode accepts only a human explanation for an intentional hold")


def issue_type(kind, label):
    if not isinstance(kind, str) or kind not in TYPES:
        match = get_close_matches(kind, TYPES, n=1) if isinstance(kind, str) else []
        hint = f" Did you mean {match[0]}?" if match else ""
        raise ValueError(f"{label}: unknown issue type {kind!r}.{hint} "
                         f"Use one of: {', '.join(TYPES)}. Use visual or audio for other observations.")
    return kind
