"""Pure point-in-time features. These functions have no system or execution tools."""

from dataclasses import dataclass, field
from itertools import pairwise
from math import hypot
from statistics import linear_regression, median


@dataclass(frozen=True)
class Sample:
    t: int  # UTC Unix seconds
    cpu: float | None  # percentages from 0 to 100
    ram: float | None
    free: float | None  # system volume, GiB
    service: str | None  # WSearch
    mode: str | None  # Auto, Manual, Disabled
    uptime: int | None  # seconds
    app: int | None  # distinct matching records per trailing 15 min
    scm: int | None
    storage: int | None
    partial: tuple = ()  # unavailable/truncated signal names only

    components: dict = field(default_factory=dict)

    def gaps(self):
        return sorted(
            set(self.partial) | {k for k, v in vars(self).items() if v is None}
        )


@dataclass(frozen=True)
class Finding:
    key: str
    title: str
    priority: str
    evidence: str
    team: str
    next_step: str


def continuous(rows, n):
    """Do not turn repeated rapid scans, sleep or stale history into persistence."""
    return len(rows) >= n and all(
        45 <= b.t - a.t <= 125 for a, b in pairwise(rows[-n:])
    )


def disk_trend(rows):
    """OLS on 12 five-minute medians. The last bucket includes only data seen so far."""
    by_bucket = {}
    for r in rows:
        if r.free is not None:
            by_bucket.setdefault(r.t // 300, []).append((r.t, r.free))
    keys = sorted(by_bucket)[-12:]
    info = {"buckets": len(keys), "eta_h": None, "slope": None, "r2": None}
    if (
        len(keys) < 12
        or rows[-1].free is None
        or any(b - a > 2 for a, b in pairwise(keys))
    ):
        return info
    x = [(median(t for t, _ in by_bucket[k]) - rows[-1].t) / 3600 for k in keys]
    y = [median(f for _, f in by_bucket[k]) for k in keys]
    if x[-1] - x[0] < 50 / 60:
        return info
    slope, intercept = linear_regression(x, y)
    ss = sum((f - sum(y) / len(y)) ** 2 for f in y)
    error = sum((f - intercept - slope * t) ** 2 for t, f in zip(x, y))
    r2 = max(0, 1 - error / ss) if ss > 1e-9 else 0
    info.update(slope=round(slope, 3), r2=round(r2, 3))
    # Require repeated loss, not a step from a single installer or download.
    losses = [max(0.0, a - b) for a, b in pairwise(y)]
    steady = sum(v > 0.001 for v in losses) >= 7 and max(losses) <= 0.4 * sum(losses)
    info["steady"] = steady
    if steady and slope <= -0.25 and r2 >= 0.85 and rows[-1].free > 5:
        info["eta_h"] = round((rows[-1].free - 5) / (-slope), 3)
    return info


def novelty(rows):
    """Non-parametric learning. Fit a robust scale and 5-NN on prior local samples."""
    result = {"n": 0, "distances": [], "flag": False}
    # Select a real ten-minute trail. Seconds alone are not enough if readings are sparse.
    first = len(rows) - 1
    while first > 0 and rows[-1].t - rows[first].t < 600:
        if not 45 <= rows[first].t - rows[first - 1].t <= 125:
            return result
        first -= 1
    candidate = rows[first:]
    elapsed = rows[-1].t - rows[first].t
    if elapsed < 600 or len(candidate) < 10:
        return result
    result["seconds"] = elapsed
    train = [
        (r.cpu, r.ram)
        for r in rows[:first]
        if r.cpu is not None and r.ram is not None and r.cpu < 90 and r.ram < 90
    ][-120:]
    result["n"] = len(train)
    if len(train) < 30 or any(r.cpu is None or r.ram is None for r in candidate):
        return result

    def scale(a, floor):
        center = median(a)
        return max(floor, 1.4826 * median(abs(v - center) for v in a))

    sx = scale([p[0] for p in train], 8.0)
    sy = scale([p[1] for p in train], 5.0)
    scores = []
    for r in candidate:
        distances = sorted(hypot((r.cpu - x) / sx, (r.ram - y) / sy) for x, y in train)
        scores.append(distances[4])
    result.update(
        distances=[round(s, 2) for s in scores],
        flag=min(scores) >= 4 and all(r.cpu >= 70 or r.ram >= 80 for r in candidate),
    )
    return result


def stopped(s):
    return s.service == "Stopped" and s.mode == "Auto" and (s.uptime or 0) >= 600


def analyse(rows):
    s = rows[-1]
    trend, knn = disk_trend(rows), novelty(rows)
    found = []
    if s.gaps():
        if continuous(rows, 3) and all(r.gaps() for r in rows[-3:]):
            found.append(
                Finding(
                    "coverage",
                    "Monitoring coverage gap",
                    "P3",
                    "Three partial observations. Latest missing or capped fields: "
                    + ", ".join(s.gaps()),
                    "Endpoint engineering",
                    "Check the approved collector, event permissions and source limits.",
                )
            )
    if s.storage:
        found.append(
            Finding(
                "storage",
                "Storage error signal",
                "P2",
                f"{s.storage} matching disk 7 or NTFS 55 record(s) in 15 min.",
                "Storage support",
                "Check backup health, affected volume and hardware diagnostics before any repair.",
            )
        )
    if s.free is not None and s.free <= 10:
        found.append(
            Finding(
                "space",
                "Low system drive space",
                "P2" if s.free <= 5 else "P3",
                f"{s.free:.2f} GiB free on the Windows volume.",
                "Desktop support",
                "Review managed caches and disk usage with the owner. Never delete user files automatically.",
            )
        )
    elif (
        s.free is not None
        and s.free <= 25
        and trend["eta_h"] is not None
        and trend["eta_h"] <= 24
    ):
        found.append(
            Finding(
                "space",
                "Disk space forecast",
                "P3",
                f"{s.free:.2f} GiB free. At {trend['slope']:+.2f} GiB/h, 5 GiB in about "
                f"{trend['eta_h']:.1f} h if the trend holds (R2 {trend['r2']:.2f}).",
                "Desktop support",
                "Confirm sustained growth, check scheduled downloads and plan space recovery.",
            )
        )
    if continuous(rows, 10):
        high = [
            key
            for key in ("cpu", "ram")
            if all((getattr(r, key) or 0) >= 90 for r in rows[-10:])
        ]
        if high or knn["flag"]:
            exp = (
                "Sustained " + "/".join(high).upper() + " at or above 90% for ten consecutive readings."
                if high
                else f"Unusual load for {knn['seconds']} seconds against {knn['n']} baseline readings. Lowest fifth-neighbour distance {min(knn['distances']):.2f}."
            )
            found.append(
                Finding(
                    "load",
                    "Sustained resource pressure"
                    if high
                    else "Unusual CPU or memory use",
                    "P3",
                    exp,
                    "Desktop support",
                    "Check expected workloads and recent changes. Do not terminate applications.",
                )
            )
    if (s.app or 0) >= 3:
        found.append(
            Finding(
                "crash",
                "Application crash burst",
                "P3",
                f"{s.app} Application Error 1000 records across apps in 15 min.",
                "Application support",
                "Check local event details with permission and correlate with app deployments.",
            )
        )
    if (s.scm or 0) >= 3:
        found.append(
            Finding(
                "services",
                "Service termination burst",
                "P3",
                f"{s.scm} Service Control Manager 7031/7034 records across services in 15 min.",
                "Endpoint engineering",
                "Identify affected services and compare recent policy or build changes.",
            )
        )
    if continuous(rows, 2) and all(stopped(r) for r in rows[-2:]):
        found.append(
            Finding(
                "search",
                "Windows Search stopped",
                "P3",
                "WSearch is stopped with automatic startup on 2 checks after the 10-minute boot grace period.",
                "Desktop support",
                "Check intended policy and index health. Confirm a local search query succeeds.",
            )
        )
    return found, {"disk": trend, "knn": knn}


def safe_for_start(s):
    """Only applicable to WSearch. Defaults to deny on unknown data."""
    return (
        not s.gaps()
        and stopped(s)
        and s.free > 10
        and s.cpu < 80
        and s.ram < 85
        and s.storage == 0
        and s.scm == 0
        and s.app < 3
    )


def below_clear_threshold(key, s, model):
    """Quiet observations may detach a ticket from the active signal. IT owns closure."""
    if s.gaps():
        return False
    return {
        "coverage": True,
        "storage": s.storage == 0,
        "crash": s.app == 0,
        "services": s.scm == 0,
        "search": s.service == "Running",
        "space": s.free > 12
        and (
            s.free > 25 or model["disk"]["eta_h"] is None or model["disk"]["eta_h"] > 30
        ),
        "load": s.cpu < 70 and s.ram < 80,
    }[key]
