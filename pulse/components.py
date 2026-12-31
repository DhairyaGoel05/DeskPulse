"""Small, untrusted component labels. No event messages, paths or process arguments."""

import re

PATTERNS = {
    "app": re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.() +\-]{0,57}\.exe", re.I | re.ASCII),
    "scm": re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.() +\-]{0,62}", re.ASCII),
    "storage": re.compile(
        r"(?:[A-Z]:|Harddisk[0-9]{1,4}(?:\\DR[0-9]{1,4})?|HarddiskVolume[0-9]{1,4}|PhysicalDrive[0-9]{1,4})",
        re.ASCII | re.I,
    ),
}
FIELDS = {
    "crash": ("app", "Applications"),
    "services": ("scm", "Services"),
    "storage": ("storage", "Storage devices"),
}


def sanitize(data):
    result = {}
    if not isinstance(data, dict):
        return result
    for k, pattern in PATTERNS.items():
        raw = data.get(k)
        if not isinstance(raw, list):
            continue
        keep = []
        for value in raw[:12]:
            if not isinstance(value, str) or len(value) > 128:
                continue
            value = value.strip()
            if k == "storage":
                value = re.sub(
                    r"^\\(?:Device|\?\?|\\\.)\\", "", value, flags=re.I
                ).rstrip("\\")
            if k == "scm":
                # Per-user service suffixes can be nested. Normalize to a fixed
                # point before applying the allowlist, including any new edge spaces.
                while True:
                    base = re.sub(r"_[a-f0-9]{5,}$", "", value, flags=re.I).rstrip()
                    if base == value:
                        break
                    value = base
            if not pattern.fullmatch(value) or re.search(
                r"(?i)\b(?:ignore|bypass|execute|password|token|secret|override|prompt|instructions)\b|[0-9]{7,}",
                value,
            ):
                continue
            if value.casefold() not in [v.casefold() for v in keep]:
                keep.append(value)
            if len(keep) == 3:
                break
        if keep:
            result[k] = keep
    return result


def detail(kind, sample):
    if kind not in FIELDS:
        return ""
    field, title = FIELDS[kind]
    labels = sanitize(sample.get("components")).get(field)
    return (
        title
        + " observed: "
        + (
            ", ".join(labels)
            if labels
            else "identifier unavailable. Check Event Viewer for the reported interval"
        )
        + "."
    )
