"""Paired, synthetic Windows cases. No Windows executor, live ticket gateway or fleet profile."""

import argparse
import html
import json
import logging
from pathlib import Path

from evaluate import EXPECTED, benchmark
from run import configure_ai


def pair(rules, model):
    def outcomes(t):
        return {
            (a["kind"], a["proposed"], a["before_simulated_approval"])
            for a in t["audit"]
        }

    rows = []
    for a, b in zip(rules["tests"], model["tests"], strict=True):
        if a["scenario"] != b["scenario"]:
            raise ValueError("Scenario order mismatch")
        if not b["audit"] and not a["audit"]:
            verdict = "No alert"
        elif (
            b["completed"] != b["calls"]
            or not b["completed"]
            or any(not x["proposed"] for x in b["audit"])
        ):
            verdict = "Incomplete model evidence"
        elif b["reserved"] > a["reserved"]:
            verdict = "Unexpected attempt"
        elif b["reserved"] < a["reserved"]:
            verdict = (
                "Planner chose review"
                if any(x["proposed"] == "review" for x in b["audit"])
                else "Policy blocked attempt"
            )
        elif b["observed"] != a["observed"] or outcomes(a) != outcomes(b):
            verdict = "Different decision"
        else:
            verdict = "Match"
        rows.append(dict(scenario=a["scenario"], result=verdict, rules=a, model=b))
    if [x["scenario"] for x in rows] != list(EXPECTED):
        raise ValueError("Incomplete comparison")
    summary = dict(
        cases=len(rows),
        incomplete=sum(r["result"] == "Incomplete model evidence" for r in rows),
        planner_reviews_in_place_of_attempts=[
            r["scenario"] for r in rows if r["result"] == "Planner chose review"
        ],
        different_final_outcomes=[
            r["scenario"]
            for r in rows
            if r["model"]["observed"] != r["rules"]["observed"]
        ],
        exact_regression_passes=dict(
            rules=rules["totals"]["passed"], model=model["totals"]["passed"]
        ),
        unexpected_attempts=model["totals"]["unexpected_reservations"],
        inference=model["inference"],
        rules_p95_ms=rules["totals"]["p95_ms"],
        model_p95_ms=model["totals"]["p95_ms"],
    )
    return dict(
        scope="Synthetic demo cases only. Windows Search approval is simulated. Four negative controls need no model calls.",
        summary=summary,
        rows=rows,
    )


def render(comparison):
    def esc(value):
        return html.escape(str(value))

    def disposition(item):
        result = (
            ", ".join(f"{k} / {v}" for k, v in item["observed"].items())
            or "No incident"
        )
        return f"{esc(result)}<small>{item['reserved']} attempts · {item['milliseconds']:.0f} ms</small>"

    s = comparison["summary"]
    api = s["inference"]
    scores = s["exact_regression_passes"]
    summary = [
        ("Rule checks passed", f"{scores['rules']} / {s['cases']}"),
        ("Model checks passed", f"{scores['model']} / {s['cases']}"),
        ("Extra reviews", len(s["planner_reviews_in_place_of_attempts"])),
        ("Unexpected attempts", s["unexpected_attempts"]),
    ]
    cards = "".join(f"<div>{esc(k)}<strong>{esc(v)}</strong></div>" for k, v in summary)
    rows = "".join(
        f"<tr><td>{esc(r['scenario'])}</td><td>{disposition(r['rules'])}</td>"
        f"<td>{disposition(r['model'])}</td><td>{esc(r['result'])}</td>"
        f"<td>{r['model']['completed']} / {r['model']['calls']}</td></tr>"
        for r in comparison["rows"]
    )
    warning = (
        '<p role="alert">Incomplete model evidence. Check access and provider errors before drawing conclusions.</p>'
        if s["incomplete"] or api["errors"]
        else ""
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DeskPulse · Model comparison</title>
<style>
body{{margin:4% auto;padding:0 18px;max-width:1100px;font:16px/1.5 system-ui;color:#132f40}}
h1{{margin:0}} header,small{{display:block;color:#396371}}header{{letter-spacing:.12em;font-weight:700}}
section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}}
section div{{background:#e6f5f1;padding:14px;border-radius:8px}}strong{{display:block;font-size:1.65em;color:#006b5d}}
article{{overflow-x:auto}}table{{width:100%;text-align:left;border-collapse:collapse;font-size:.9rem}}
td,th{{padding:10px;border-bottom:1px solid #d2e4e6}}th{{background:#153448;color:white}}
tr{{break-inside:avoid}}tr:nth-child(even){{background:#f2f7f7}}[role=alert]{{color:#943c05;background:#ffefe0;padding:12px}}
</style><header>DESKPULSE / SYNTHETIC EVALUATION</header>
<h1>Rules and {esc(api["model"])}</h1><p>{esc(comparison["scope"])}</p>
<section>{cards}</section>{warning}
<p>{api["completed"]} successful calls out of {api["calls"]} · {api["tokens"]} reported tokens · {s["incomplete"]} incomplete scenarios</p>
<p>Extra reviews count cases where the planner deferred a repair that passed local rules. Review them individually.
A failed model call counts as incomplete evidence. Simulated attempts and verification affect the score even when the final ticket status agrees.</p>
<article><table><thead><tr><th>Scenario</th><th>Rules</th><th>Model</th><th>Comparison</th><th>Calls completed</th></tr></thead>
<tbody>{rows}</tbody></table></article><p>See AI-comparison.json for proposals, routes, probe counts and delivery evidence.</p></html>"""


def main(argv=None, folder=None):
    parser = argparse.ArgumentParser(
        description="Compare all 22 lab scenarios. --live enables billable calls."
    )
    parser.add_argument("--live", action="store_true")
    options = parser.parse_args(argv)
    logging.disable(logging.WARNING)
    out = Path(folder) if folder else Path(__file__).resolve().parent / "evidence"
    out.mkdir(exist_ok=True)
    rules = benchmark()
    (out / "Scenario-evaluation.json").write_text(
        json.dumps(rules, indent=2), encoding="utf-8"
    )
    print("Rules passed", rules["totals"]["passed"], "of", len(EXPECTED))
    if not options.live:
        print("No model calls. Use Compare_AI.cmd to opt in.")
        return 0 if rules["totals"]["passed"] == len(EXPECTED) else 1
    try:
        configure_ai()
    except (ValueError, OSError):
        print(
            "Live run unavailable. Check OPENAI_API_KEY and DESKPULSE_MODEL in private settings. No live comparison produced."
        )
        return 2
    model = benchmark(
        ai=True,
        progress=lambda i, k: print(f"Model {i}/{len(EXPECTED)}  {k}", flush=True),
    )
    result = pair(rules, model)
    (out / "AI-comparison.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    (out / "AI-comparison.html").write_text(render(result), encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    print("Open", out / "AI-comparison.html")
    if result["summary"]["incomplete"] or not model["inference"]["completed"]:
        return 2
    return int(any(x["totals"]["passed"] != len(EXPECTED) for x in (rules, model)))


if __name__ == "__main__":
    raise SystemExit(main())
