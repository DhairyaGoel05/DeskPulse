"""A local printable summary. Only the packaged Windows evidence command writes it."""

from datetime import datetime, timezone
from html import escape


def show(x):
    return "Unknown" if x is None else escape(str(x), quote=True)


def render(d):
    samples = d["observations"]
    rows = []
    gaps = set()
    for s, power, gap in zip(
        samples, d["unexpected_shutdowns_24h"], d["gaps"], strict=True
    ):
        at = datetime.fromtimestamp(s["t"], timezone.utc).strftime("%H:%M:%S")
        vals = (
            at,
            s["cpu"],
            s["ram"],
            s["free"],
            s["service"],
            s["mode"],
            s["app"],
            s["scm"],
            s["storage"],
            power,
            ", ".join(gap) if gap else "Complete",
        )
        rows.append("<tr>" + "".join(f"<td>{show(v)}</td>" for v in vals) + "</tr>")
        gaps.update(gap)
    checks = d["script_syntax"]
    incomplete = bool(gaps) or not all(checks.values())
    details = ", ".join(sorted(gaps)) or "No measurement gaps reported"
    syntax = " · ".join(
        f"{show(name)} {'OK' if ok else 'unconfirmed'}" for name, ok in checks.items()
    )
    traces = []
    for case in d["graph_cases"]:
        items = "".join(
            f"<li><b>{show(step['agent'])}</b> {show(step['detail'])}</li>"
            for step in case["steps"]
        )
        traces.append(
            f"<article><h3>{show(case['family'])} &nbsp; / &nbsp; {show(case['state'])}</h3><ol>{items}</ol></article>"
        )
    forecast = d["model"]["disk"]
    knn = d["model"]["knn"]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>DeskPulse AI | Windows evidence</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f0f4f7;font:15px/1.5 "Segoe UI",sans-serif;color:#173149}}
main{{margin:3vw auto;max-width:1170px;padding:2.5em;background:white}}header,section{{border-bottom:1px solid #dae3eb;padding:0 0 1.3em;margin-bottom:1.6em}}
h1,h2,h3,p{{margin:0 0 .45em}}h1{{font-size:2.1em}}h2{{font-size:1.28em}}small,dt{{text-transform:uppercase;letter-spacing:.08em;font-weight:650;color:#016458}}
dl{{display:flex;gap:1em;flex-wrap:wrap}}dl div{{flex:auto;padding:1em;border-radius:.65em;background:#edf7f4}}dd{{font-weight:bold;font-size:1.6em;margin:0}}dt{{font-size:.78em}}
table{{border-collapse:collapse;white-space:nowrap;width:100%;font:13px/1.5 Consolas,monospace}}td,th{{padding:.6em;text-align:left}}th{{background:#162b43;color:white}}tr:nth-child(even){{background:#f4f7fa}}.data{{overflow:auto;margin-bottom:1em}}
article{{border-left:3px solid #007564;margin:.7em 0;padding:.65em 1em;background:#f6f9fb;break-inside:avoid}}ol{{margin:.4em}}li{{padding:.25em}}b{{margin-right:.35em}}footer{{font-size:.88em;color:#415b70}}
@media print{{body,main{{margin:0;background:white;padding:0;font-size:10pt}}.data{{overflow:visible}}th{{background:white;color:#122b40;border-bottom:1pt solid #122b40}}td,th{{padding:3pt;white-space:normal;font-size:8pt}}table{{white-space:normal}}}}
</style></head><body><main>
<header><small>DeskPulse AI &nbsp; / &nbsp; Read-only test</small>
<h1>Windows collection report</h1><p>{show(d["captured_at"])} &nbsp; • &nbsp; Windows build {show(d["windows_build"])} &nbsp; • &nbsp; Python {show(d["python"])}</p>
<dl><div><dt>Samples</dt><dd>{len(samples)}</dd></div><div><dt>Coverage</dt><dd>{"Partial" if incomplete else "Complete"}</dd></div>
<div><dt>Graph cases</dt><dd>{len(traces)}</dd></div><div><dt>Repair claims</dt><dd>{show(d["claims"])}</dd></div>
<div><dt>External tickets</dt><dd>{show(d["tickets_sent"])}</dd></div></dl>
<p><b>Signal coverage</b> {show(details)}.</p><p><b>Script syntax only</b> {syntax}.</p></header>
<section><h2>Observed signals</h2><div class="data"><table><thead><tr>
<th>UTC</th><th>CPU %</th><th>RAM %</th><th>Free GiB</th><th>Search</th><th>Mode</th><th>App</th><th>SCM</th><th>Disk</th><th>Power</th><th>Coverage</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<p>App crashes, service exits and storage errors cover the previous 15 minutes. Power counts unexpected shutdowns over 24 hours, up to 50. The windows overlap. A missing value stays unknown.</p>
<p>Disk history covers {show(forecast["buckets"])} of 12 required time buckets. The workload model used {show(knn["n"])} earlier readings and needs at least 30. A short capture tests collection and the local workflow. Use the hour-long monitor for trends.</p></section>
<section><h2>Local graph replay</h2>{"".join(traces) or "<p>No incident met the detection criteria in these samples. This short observation cannot certify device health.</p>"}</section>
<footer>No service change, cloud model or external support delivery was enabled in this run. Review the measurements and build details before sharing. A local review case is held only for this isolated test. This report does not demonstrate native repairs or enterprise throughput.</footer>
</main></body></html>"""
