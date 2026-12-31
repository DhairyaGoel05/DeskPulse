"""Offline deterministic micro-test of a fleet window. Never contacts a device.
Run: py -3 fleet_replay.py --devices 60000
This tests only local transformations, not transport, brokers or deployed scale.
"""

import argparse
import json
import time
from collections import Counter, defaultdict
from dataclasses import asdict

from pulse.detection import Sample, analyse

BASE = 1796115600


def batch(n):
    for i in range(n):
        alias = f"SYN-{i:06d}"
        # Simulate a crash storm affecting one device in 100 on a shared release.
        # Independent low-space emergencies get individual IT cases.
        data = Sample(
            BASE + 60 * (i % 5),
            20 + i % 24,
            43 + i % 21,
            4 if i % 1000 == 1 else 90,
            "Running",
            "Auto",
            8400,
            4 if i % 100 == 0 else 0,
            0,
            0,
        )
        msg = {
            "id": alias + "-81",
            "device": alias,
            "sequence": 81,
            "build": "B17" if i % 100 == 0 else "A05",
            "site": "test-site",
            "signature": "Editor/1000/v2" if data.app else None,
            "sample": asdict(data),
        }
        wire = json.dumps(msg, separators=(",", ":"))
        yield wire
        if i % 100 == 0:
            yield wire
        if i % 500 == 0:
            msg.update(sequence=80, id=alias + "-80")
            msg["sample"]["t"] -= 60
            yield json.dumps(msg, separators=(",", ":"))


def replay(n):
    started = time.perf_counter()
    ids = set()
    seq = {}
    counts = Counter()
    groups = defaultdict(set)
    for raw in batch(n):
        counts["received"] += 1
        m = json.loads(raw)
        device = m["device"]
        if m["id"] in ids:
            counts["duplicates"] += 1
            continue
        ids.add(m["id"])
        if m["sequence"] <= seq.get(device, 0):
            counts["stale"] += 1
            continue
        seq[device] = m["sequence"]
        findings, _ = analyse([Sample(**m["sample"])])
        for f in findings:
            if f.key == "crash":
                groups[
                    (m["site"], m["build"], m["signature"], m["sample"]["t"] // 300)
                ].add(device)
            else:
                counts["individual_cases"] += 1
    for members in groups.values():
        if len(members) >= 20:
            counts["parent_incidents"] += 1
            counts["linked_devices"] += len(members)
        else:
            counts["individual_cases"] += len(members)
    counts["accepted"] = len(seq)
    counts["routed_tickets"] = counts["parent_incidents"] + counts["individual_cases"]
    out = {
        k: counts[k]
        for k in (
            "received",
            "duplicates",
            "stale",
            "accepted",
            "parent_incidents",
            "linked_devices",
            "individual_cases",
            "routed_tickets",
        )
    }
    if n == 60000 and list(out.values()) != [60720, 600, 120, 60000, 1, 600, 60, 61]:
        raise RuntimeError("Unexpected reference result: " + repr(out))
    out["seconds_on_this_host"] = round(time.perf_counter() - started, 3)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--devices", type=int, default=60000)
    a = parser.parse_args()
    if not 1 <= a.devices <= 200000:
        parser.error("Use 1 to 200000 synthetic devices for this in-memory lab")
    print(json.dumps(replay(a.devices), indent=2))
    print(
        "Synthetic local processing only. No actual tickets, network traffic or device actions."
    )
