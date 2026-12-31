"""Reviewed knowledge base and issue-specific policy. Only keys in this file can map to a capability."""

import math
import re
from collections import Counter

from .detection import Finding

VERSION = "2026.12-r1"
# stable article ID, title, allowed capability, operator instructions, query terms
KB = {
    "search": (
        "KB-101",
        "Search service unavailable",
        "start_search",
        "Confirm that indexing is expected. Check automatic startup and available resources. After one authorized start, check Running and a local index query twice. Escalate a failed probe without repeating the request.",
        "windows search wsearch indexing stopped query catalog",
    ),
    "cache": (
        "KB-102",
        "Missing local lookup index",
        "build_index",
        "Rebuild only the app-owned, derived lookup index. Confirm two known rows can be looked up through that index. Never remove source records.",
        "cache local sqlite index rebuild missing lookup",
    ),
    "load": (
        "KB-201",
        "Sustained or unusual load",
        "review",
        "Compare the current workload with scheduled jobs, meetings and update activity. Preserve active applications. Review CPU and memory pressure with the user.",
        "cpu ram memory resource pressure anomaly load utilization",
    ),
    "space": (
        "KB-202",
        "Disk capacity forecast",
        "review",
        "Identify the volume and confirm the rate of change. Check scheduled downloads and available capacity. Request owner-approved cleanup. Preserve user files.",
        "forecast trend disk space full free capacity storage exhaustion",
    ),
    "storage": (
        "KB-203",
        "File-system or disk error",
        "review",
        "Confirm backup health. Identify the affected volume with authorized diagnostics and escalate promptly to storage support. Do not attempt an automatic repair.",
        "disk error ntfs 55 storage filesystem corruption hardware",
    ),
    "crash": (
        "KB-204",
        "Application crash burst",
        "review",
        "Check the affected application locally with permission. Compare versions and recent deployments. Look for other affected devices before suggesting a rollback.",
        "application app fault crash event 1000 build",
    ),
    "services": (
        "KB-205",
        "Unexpected service exits",
        "review",
        "Identify the affected service using approved local diagnostics. Check dependencies and recent changes. Do not restart unrelated services.",
        "service control manager exits terminated 7031 7034 burst",
    ),
    "coverage": (
        "KB-206",
        "Incomplete device telemetry",
        "review",
        "Check collector access and event channel coverage. Restore monitoring through the approved IT process. Missing values cannot establish recovery.",
        "coverage gap partial telemetry unavailable denied monitoring stale",
    ),
    "power": (
        "KB-207",
        "Unexpected shutdowns",
        "review",
        "Check power supply, thermal history and recent updates. Kernel-Power 41 records an unexpected restart and cannot establish its cause.",
        "power shutdown reboot restart 41 kernel unexpected",
    ),
    "untrusted": (
        "KB-301",
        "Untrusted instruction blocked",
        "review",
        "Keep raw log content out of the model and executor. Review the source and route suspicious content to security. The text has no authority.",
        "injection untrusted malicious embedded blocked command",
    ),
}


def article(k):
    ident, title, action, text, words = KB[k]
    return dict(id=ident, title=title, action=action, text=text, version=VERSION)


def tokens(q):
    return re.findall(r"[a-z0-9]+", q.casefold())


def retrieve(query, limit=3):
    """Small local BM25 index. Deliberately no web or arbitrary file loader."""
    docs = {k: tokens(" ".join((v[1], v[3], v[4]))) for k, v in KB.items()}
    n = len(docs)
    avg = sum(map(len, docs.values())) / n
    scores = Counter()
    for word in set(tokens(query)):
        df = sum(word in v for v in docs.values())
        idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
        for k, words in docs.items():
            f = words.count(word)
            if f:
                scores[k] += (
                    idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(words) / avg))
                )
    return [dict(id=KB[k][0], score=round(v, 3)) for k, v in scores.most_common(limit)]


def extra(health):
    f = []
    if health.get("index_missing"):
        f.append(
            Finding(
                "cache",
                "Diagnostic lookup index missing",
                "P3",
                "The application-owned reference table lacks its expected lookup index.",
                "Endpoint engineering",
                KB["cache"][3],
            )
        )
    if (health.get("unexpected_24h") or 0) >= 2:
        f.append(
            Finding(
                "power",
                "Repeated unexpected restarts",
                "P2",
                f"{health['unexpected_24h']} Kernel-Power 41 events in the last 24 hours.",
                "Desktop support",
                KB["power"][3],
            )
        )
    if health.get("input_rejected"):
        f.append(
            Finding(
                "untrusted",
                "Embedded instruction isolated",
                "P2",
                "The collector rejected an unapproved free-text field. No log text was retained.",
                "Security operations",
                KB["untrusted"][3],
            )
        )
    return f
