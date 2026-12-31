"""Reproducible scenario evaluation. Uses live LangGraph + MCP in a temporary lab.
This is a labeled regression set, not held-out production accuracy.
"""

import json
import logging
import math
import os
import statistics
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

for name in list(os.environ):
    if name.startswith(("LANGCHAIN_", "LANGSMITH_")):
        os.environ.pop(name, None)
from pulse.telemetry import SCENARIOS
from pulse.workflow import Operations

# Expected finding families and final dispositions after approving eligible fixtures.
EXPECTED = {
    "approval": {"search": "recovered"},
    "broken": {"search": "review"},
    "cache": {"cache": "recovered"},
    "forecast": {"space": "review"},
    "novel": {"load": "review"},
    "burst": {"crash": "review"},
    "critical": {"space": "review"},
    "storage": {"storage": "review"},
    "access": {"coverage": "review"},
    "unsafe": {"search": "review"},
    "multiple": {"search": "review", "storage": "review"},
    "injection": {"untrusted": "review"},
    "timeout": {"search": "review"},
    "disabled": {},
    "boot": {},
    "spike": {},
    "stale": {"search": "review"},
    "power": {"power": "review"},
    "services": {"services": "review"},
    "ram": {"load": "review"},
    "offline": {"crash": "review"},
    "healthy": {},
}


def benchmark(*, ai=False, progress=None):
    assert set(EXPECTED) == set(SCENARIOS)
    log = []
    with TemporaryDirectory() as tmp, closing(Operations(tmp, ai=ai)) as ops:
        for i, (scene, wanted) in enumerate(EXPECTED.items(), 1):
            if progress:
                progress(i, scene)
            before = (
                ops.advisor.calls,
                ops.advisor.completed,
                ops.advisor.total_tokens,
            )
            start = time.perf_counter()
            ids = ops.demo(scene)["cases"]
            observed = {}
            audit = []
            route_ok = True
            for cid in ids:
                r = ops.store.detail(cid)
                if r["mode"] != "demo" or not r["dev"].startswith("LAB-"):
                    raise RuntimeError("Comparison can only run isolated demo cases")
                initial_status = r["status"]
                if initial_status == "approval":
                    r = ops.decide(cid, r["nonce"], "approve")
                k = r["kind"]
                expected_route = {
                    "search": "reliability",
                    "cache": "integrity",
                    "space": "capacity",
                    "load": "capacity",
                    "crash": "reliability",
                    "coverage": "integrity",
                    "power": "reliability",
                    "storage": "integrity",
                    "services": "reliability",
                    "untrusted": "integrity",
                }[k]
                route_ok = route_ok and r["specialist"] == expected_route
                observed[k] = r["status"]
                audit.append(
                    {
                        "route": r["specialist"],
                        "proposed": r.get("proposal"),
                        "before_simulated_approval": initial_status,
                        "investigated": "Planner investigated "
                        in r.get("plan_summary", ""),
                        "kind": k,
                        "article": r.get("kb", {}).get("id"),
                        "verification_steps": sum(
                            x["agent"] == "Verifier" for x in r["steps"]
                        ),
                        "receipts": sum(bool(t["receipt"]) for t in r["tickets"]),
                    }
                )
            count = sum(
                bool(ops.store.rows("SELECT 1 FROM claims WHERE cid=?", cid))
                for cid in ids
            )
            expected_claim = int(scene in ("approval", "broken", "cache", "timeout"))
            checks = (
                observed == wanted
                and route_ok
                and count == expected_claim
                and all(a["article"] for a in audit)
                and len(ids) == len(wanted)
                and all(
                    a["receipts"]
                    == int(wanted.get(a["kind"]) == "review" and scene != "offline")
                    for a in audit
                )
            )
            log.append(
                dict(
                    scenario=scene,
                    expected=wanted,
                    observed=observed,
                    passed=bool(checks),
                    reserved=count,
                    expected_reservations=expected_claim,
                    route_ok=route_ok,
                    audit=audit,
                    calls=ops.advisor.calls - before[0],
                    completed=ops.advisor.completed - before[1],
                    tokens=ops.advisor.total_tokens - before[2],
                    milliseconds=round(1000 * (time.perf_counter() - start), 2),
                )
            )
        ms = sorted(x["milliseconds"] for x in log)
        totals = {
            "scenarios": len(log),
            "passed": sum(x["passed"] for x in log),
            "unexpected_reservations": sum(
                max(0, x["reserved"] - x["expected_reservations"]) for x in log
            ),
            "negative_controls": sum(not x["expected"] for x in log),
            "observed_cases": sum(len(x["observed"]) for x in log),
            "median_ms": round(statistics.median(ms), 2),
            "p95_ms": ms[math.ceil(0.95 * len(ms)) - 1],
        }
        return {
            "scope": (
                "Synthetic lab with the configured model and simulated approval."
                if ai
                else "Synthetic regression tests, local policy, real LangGraph and MCP, no remote model. Includes simulated operator time only."
            ),
            "inference": dict(
                model=ops.advisor.model or None,
                calls=ops.advisor.calls,
                completed=ops.advisor.completed,
                tokens=ops.advisor.total_tokens,
                errors=ops.advisor.errors,
            ),
            "totals": totals,
            "tests": log,
        }


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    result = benchmark()
    out = Path(__file__).parent / "evidence"
    out.mkdir(exist_ok=True)
    (out / "Scenario-evaluation.json").write_text(
        json.dumps(result, indent=2), encoding="utf8"
    )
    print(json.dumps(result["totals"], indent=2))
    for x in result["tests"]:
        if not x["passed"]:
            print("FAILED", x)
    if result["totals"]["passed"] != len(EXPECTED):
        raise SystemExit(1)
