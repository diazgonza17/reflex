"""Claude quota between sessions, from what the client reported in the session that just ended.

Claude has no documented read-only source, so a manual reading starts the sequence. Each finished
session then replaces it. A session without that data stops the next one until a new manual reading.
"""
import launch
import providers

NAMES = (("five_hour", "primary", 300), ("seven_day", "secondary", 10080))


def seen(root, spec, slot):
    """Reading left by a finished session. Without both windows it is not usable."""
    path = launch.base(root, spec)/slot/"capture"/"events.jsonl"
    found, exists = None, path.is_file()
    for event in providers.lines(path)[0] if exists else []:
        if event["type"] == "rate_limit_event":
            found = (event.get("rate_limit_info") or {}).get("unifiedWindows") or found
    windows = {}
    for key, name, minutes in NAMES:
        data = (found or {}).get(key) or {}
        used, resets = data.get("utilization"), data.get("resetsAt")
        if type(used) in (int, float) and type(resets) in (int, float):
            windows[name] = dict(windowDurationMins=minutes, usedPercent=round(100*used, 1), resetsAt=resets)
    complete = len(windows) == len(NAMES)
    return dict(status="observed" if complete else "manual_reading_required", source="session",
                observed_at=(path if exists else path.parents[1]).stat().st_mtime, windows=windows)


def newest(*readings):
    return max((r for r in readings if r), key=lambda r: r["observed_at"], default=None)


def shown(reading, before=None):
    """Used percentages, for the supervisor."""
    used = lambda r, name: (((r or {}).get("windows") or {}).get(name) or {}).get("usedPercent")
    return dict(five_hour=used(reading, "primary"), five_hour_before=used(before, "primary"),
                weekly=used(reading, "secondary"))
