"use strict";
const $ = (id) => document.getElementById(id);
const requestedCase = new URLSearchParams(location.search).get("case") || "";
const session = location.hash.slice(1) || sessionStorage.getItem("deskpulse");
if (session) {
  sessionStorage.setItem("deskpulse", session);
  history.replaceState(null, "", "/");
}
let view = "incidents",
  selected = requestedCase,
  o = null,
  record = null,
  busy = false,
  filter = "all",
  ticker,
  sortScene = "approval",
  lastSignature = "";
const escape = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (s) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        s
      ],
  );
const fmt = (v, d = 0) =>
  v == null
    ? "Unknown"
    : Number(v).toLocaleString("en-US", { maximumFractionDigits: d });
const clock = (t) => new Date(t * 1000).toISOString().slice(11, 19);
const pill = (s, c = "") => `<span class="pill ${c}">${escape(s)}</span>`;
const status = (k) =>
  pill(
    {
      approval: "Approval needed",
      recovered: "Recovered",
      review: "IT review",
      quiet: "Signal quiet",
      analysis: "Analyzing",
      executing: "Executing",
    }[k] || k,
    k,
  );
const button = (act, text, cl = "", v = "", off = false) =>
  `<button class="${cl}" data-do="${act}" data-value="${escape(v)}" ${off ? "disabled" : ""}>${escape(text)}</button>`;
const metric = (k, v, small, cl = "") =>
  `<div class="metric"><span class="label">${escape(k)}</span><b class="${cl}">${escape(v)}</b><small>${escape(small)}</small></div>`;
const heading = (t, s, b = "") =>
  `<div class="heading"><div><h1>${t}</h1><p>${s}</p></div>${b}</div>`;
const note = (t, x, cl = "") =>
  `<div class="note ${cl}"><b>${escape(t)}</b><p>${escape(x)}</p></div>`;
const pre = (v) => `<pre>${escape(JSON.stringify(v, null, 2))}</pre>`;
const scButtons = () =>
  `<div class="row"><select class="scenario" id="scenario" aria-label="Scenario">${Object.entries(
    o.scenarios,
  )
    .map(
      ([k, v]) =>
        `<option value="${k}" ${sortScene === k ? "selected" : ""}>${escape(v)}</option>`,
    )
    .join("")}</select>${button("demo", "Run scenario", "primary")}</div>`;
const pages = [
  ["incidents", "Incidents", "M3 5H21V19H3Z M3 12H8L10 8L14 16L16 12H21"],
  [
    "approval",
    "Approvals",
    "M12 2L21 6V12Q20 18 12 22Q4 18 3 12V6Z M8 12L11 15L16 9",
  ],
  ["windows", "Windows PC", "M3 4H21V17H3Z M8 21H16 M12 17V21"],
  [
    "lab",
    "Scenario lab",
    "M8 3H16M10 3V9L4 19Q4 21 6 21H18Q20 21 20 19L14 9V3M7 14H17",
  ],
  [
    "fleet",
    "Fleet replay",
    "M3 4H10V10H3Z M14 4H21V10H14Z M3 14H10V20H3Z M14 14H21V20H14Z",
  ],
  ["rules", "Guardrails", "M5 10H19V21H5Z M8 10V7A4 4 0 0 1 16 7V10 M12 14V17"],
  ["audit", "Audit trail", "M5 3H19V21H5Z M9 8H15 M9 12H15 M9 16H14"],
];
async function api(path, data) {
  const r = await fetch("/api/" + path, {
    method: data ? "POST" : "GET",
    headers: {
      "x-desk-key": session || "",
      ...(data ? { "Content-Type": "application/json" } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
  });
  const x = await r.json();
  if (!r.ok)
    throw Error(
      x.error || "Request rejected. Check the selected action and retry.",
    );
  return x;
}
function toast(s) {
  clearTimeout(ticker);
  $("toast").hidden = false;
  $("toast").textContent = s;
  ticker = setTimeout(() => ($("toast").hidden = true), 5500);
}
function confirmBox(title, text, yes) {
  const d = $("confirm");
  $("dtitle").textContent = title;
  $("dtext").textContent = text;
  $("dyes").textContent = yes;
  return new Promise((resolve) => {
    d.returnValue = "cancel";
    d.onclose = () => resolve(d.returnValue === "yes");
    d.showModal();
  });
}
function chosen() {
  return o.cases.filter((r) =>
    view === "approval"
      ? r.status === "approval"
      : filter === "all" || r.status === filter || r.mode === filter,
  );
}
function chart(series, disk = false) {
  if (!series || series.length < 2)
    return note("Warming up", "At least two distinct samples are needed.");
  const vals = series.map((r) => r[3]).filter((v) => v != null),
    lo = disk ? Math.max(0, Math.floor(Math.min(...vals)) - 1) : 0,
    hi = disk ? Math.ceil(Math.max(...vals)) + 1 : 100;
  if (disk && !vals.length) return "";
  const x = (t) =>
      42 + (540 * (t - series[0][0])) / (series.at(-1)[0] - series[0][0] || 1),
    y = (v) => 109 - (93 * (v - lo)) / (hi - lo);
  let svg =
    '<svg class="plot" viewBox="0 0 600 134" role="img" aria-label="Telemetry over time">';
  for (let v of [lo, (lo + hi) / 2, hi])
    svg += `<path d="M42 ${y(v)}H583" stroke="#dae6e8"/><text x="0" y="${y(v) + 4}" fill="#647985" font-size="11">${fmt(v, 1)}</text>`;
  for (let i of disk ? [3] : [1, 2]) {
    const color = i === 2 ? "#9163c9" : "#08796e";
    let path = "",
      last = 0;
    for (const r of series) {
      if (r[i] != null)
        path +=
          (r[0] - last > 125 ? "M" : "L") +
          x(r[0]).toFixed(1) +
          " " +
          y(r[i]).toFixed(1) +
          " ";
      last = r[i] == null ? 0 : r[0];
    }
    svg += `<path d="${path}" stroke="${color}" fill="none" stroke-width="2.25" stroke-linejoin="round"/>`;
  }
  return (
    svg +
    `<g fill="#647985" font-size="11"><text x="42" y="127">${clock(series[0][0])}</text><text x="583" y="127" text-anchor="end">${clock(series.at(-1)[0])} UTC</text></g></svg>`
  );
}
function readings(s) {
  return (
    '<div class="data">' +
    [
      ["CPU", s.cpu, "%"],
      ["Memory", s.ram, "%"],
      ["Free GiB", s.free, ""],
      ["Search", s.service, ""],
    ]
      .map(
        ([k, v, u]) =>
          `<div><small>${k}</small><b>${typeof v === "string" ? escape(v) : fmt(v, 1) + (v == null ? "" : u)}</b></div>`,
      )
      .join("") +
    "</div>"
  );
}
function details(r) {
  const demo = r.mode === "demo",
    tasks = r.tickets,
    waiting = r.status === "approval",
    disk = r.kind === "space";
  const stamp = demo ? "Synthetic PC" : "Live Windows";
  const tag = waiting
    ? `<div class="note warm gap"><b>${demo ? "Approve the lab repair" : "Start Windows Search once?"}</b><p>${demo ? "Build a disposable SQLite lookup index. No Windows service is touched." : "Only if Search should run. Existing rights are required. Indexing may increase CPU and disk activity."} Expires at ${clock(r.expires)} UTC.</p>
 <div class="row gap">${r.central_id ? "Approval is reserved for central IT." : button("approve", demo ? "Approve lab repair" : "Review live start", "primary", "", o.freeze || o.now >= r.expires)}${button("reject", "Reject & escalate")}</div></div>`
    : "";
  const outcome = tasks
    .map((t) =>
      note(
        t.receipt
          ? (demo ? "Test receipt " : "Ticket ") + t.receipt
          : t.attempts >= 5
            ? "Delivery on hold"
            : "Awaiting receipt",
        r.finding.team +
          " • " +
          r.finding.next_step +
          (t.last_error ? " Last result: " + t.last_error : ""),
        t.receipt ? "gap" : "warm gap",
      ),
    )
    .join("");
  const f = r.model.disk;
  return `<div class="stack"><article class="card">
 <div class="between"><span class="tagline">${escape(r.dev)} &nbsp; / &nbsp; ${stamp}</span><div class="row">${pill(r.priority, r.priority === "P2" ? "red" : "")}${status(r.status)}</div></div>
 <h2 class="headline">${escape(r.finding.title)}</h2><p>${escape(r.finding.evidence)}</p>${tag}${outcome}
 ${readings(r.latest)}<div class="between"><small>Observation before action · ${clock(r.latest.t)} UTC</small><small>${disk ? "Disk free · GiB" : "CPU in teal · Memory in violet"}</small></div>
 ${chart(r.series, disk)}
 ${disk && f.eta_h != null ? note("Time to 5 GiB", fmt(f.eta_h, 1) + " hours at " + f.slope + " GiB/h if the trend holds. Fit R² " + f.r2 + ".", "aqua") : ""}
 <details><summary>View signals and model scores</summary>${pre({ sample: r.latest, additional: r.health, models: r.model })}</details>
 </article>
 <article class="card"><div class="between"><h2>Agent decisions</h2>${pill(r.engine + " · " + (r.tokens || 0) + " model tokens", "blue")}</div>
 <div class="gap">${r.steps.map((x) => `<div class="step ${/fail|denied|abstain|rejected|unknown/i.test(x.detail) ? "bad" : ""}"><div class="between"><b>${escape(x.agent)}</b><time>${x.ms ? fmt(x.ms) + " ms · " : ""}${clock(x.at)}</time></div><p>${escape(x.detail)}</p></div>`).join("")}</div>
 ${r.kb ? `<div class="note gap"><b>${escape(r.kb.id)} · ${escape(r.kb.title)}</b><p>${escape(r.kb.text)}</p></div>` : ""}
 <details><summary>MCP responses and runbook ranking</summary>${pre({ facts: r.facts, articles: r.ranked, policy: r.version, proposed: r.proposal })}</details>
 <div class="gap between"><small>${escape(r.cid)}</small>${button("export", "Export case JSON")}</div></article>
 <article class="card"><div class="between"><h2>Ask about this case</h2>${pill("Read only", "green")}</div><p>Answers use this case and its approved runbook. No commands are accepted.</p>
 <div class="row gap">${["Why was this flagged?", "What was verified?", "Ticket status", "Safety limits"].map((x) => button("prompt", x, "chip", x)).join("")}</div>
 ${r.chat
   .slice(-3)
   .map((c) => note("Question • " + c.topic, c.answer, "gap"))
   .join("")}
 <form class="row gap" id="ask"><input id="question" placeholder="Ask about the evidence or next step" aria-label="Case question" maxlength="300" required><button class="primary">Ask</button></form>
 <div class="thin"></div><div class="between"><small>Analyst feedback</small><div class="row">${["useful", "false_alarm", "uncertain"].map((x) => button("feedback", x.replace("_", " "), "chip " + (r.feedback[0]?.label === x ? "on" : ""), x)).join("")}</div></div></article></div>`;
}
function incidents() {
  const rows = chosen(),
    count = (x) => o.cases.filter((c) => c.status === x).length;
  return (
    heading(
      view === "approval" ? "Approval queue" : "Incident review",
      view === "approval"
        ? "Each decision applies once. Local approval lasts 5 minutes. Central review lasts up to 15 minutes with fresh readings."
        : "Inspect the evidence, review actions and verify recovery.",
      scButtons(),
    ) +
    `<div class="metrics">${metric("Awaiting approval", count("approval"), "One-time decisions")}${metric("Recovered", count("recovered"), "Both checks passed", "teal")}${metric("IT review", count("review"), "Active escalations")}${metric("Unacknowledged", o.stats.pending || 0, "Queued or held for IT")}</div>
 <div class="split"><aside class="card flush"><div class="pad"><div class="between"><h2>Cases</h2><small>${rows.length} shown</small></div>
 ${
   view === "approval"
     ? ""
     : `<select id="filter" class="listfilter" aria-label="Case filter">${Object.entries(
         {
           all: "All cases",
           live: "Windows only",
           demo: "Lab only",
           review: "IT review",
           recovered: "Recovered",
           approval: "Awaiting approval",
           quiet: "Signal quiet",
         },
       )
         .map(
           ([k, v]) =>
             `<option value="${k}" ${k === filter ? "selected" : ""}>${v}</option>`,
         )
         .join("")}</select>`
 }</div>
 <div class="list">${rows.map((r) => `<button class="case ${selected === r.cid ? "selected" : ""}" data-do="case" data-value="${r.cid}"><div class="between"><span class="tagline">${escape(r.dev)}</span>${status(r.status)}</div><strong>${escape(r.finding.title)}</strong><div class="between muted"><span>${r.priority} · ${escape(r.specialist || "Triage")}</span><span>${clock(r.opened)} UTC</span></div></button>`).join("")}</div></aside>
 ${record ? details(record) : note("No matching cases", "Run a scenario or collect a Windows observation. Open the scenario lab to see tests that should not trigger an incident.")}</div>
 <p class="hint">At most 120 recent cases. Awaiting approvals are listed first. A LAB receipt belongs to the local mock desk. A quiet signal does not close an external ticket.</p>`
  );
}

function windowsPage() {
  const s = o.history.at(-1);
  return (
    heading(
      "Windows monitoring",
      "Read native signals from this computer. No remote targeting.",
      `<div class="row">${button("scan", "Scan once", "primary", "", !o.windows)}${button("watch", o.watching ? "Stop monitor" : "Start 60s monitor", "", "", !o.windows)}</div>`,
    ) +
    note(
      o.windows ? "Local PC · " + o.alias : "Live probes require Windows",
      o.windows
        ? "The monitor runs only while this process is open. Allow at least 45 seconds between scans. " +
            o.monitor +
            (o.uplink ? " · Fleet delivery · " + o.uplink : "")
        : "You can use all lab scenarios here. Run the same package on Windows to collect live evidence.",
      "mb " + (o.windows ? "aqua" : "warm"),
    ) +
    `<div class="cols"><section class="card"><h2>Latest observation</h2>${s ? readings(s) + chart(o.history.map((v) => [v.t, v.cpu, v.ram, v.free])) + `<small>${o.history.length} samples · Last recorded ${new Date(s.t * 1000).toISOString()}</small>${pre({ sample: s, health: o.health })}` : "<p>No stored observations yet. The lab never populates this chart.</p>"}</section>
 <section class="card"><h2>Active permissions</h2>
 ${[
   [
     "Windows Search",
     o.search ? "Operator approval required" : "Start disabled",
   ],
   ["App lookup index", o.index ? "Limited build permitted" : "Build disabled"],
   [
     "Ticket delivery",
     o.gateway ? "Approved gateway configured" : "Local queue only",
   ],
   ["Model calls", o.cloud ? "OpenAI · " + o.model : "Off · local decisions"],
   ["Global freeze", o.freeze ? "Active" : "Off"],
 ]
   .map(
     ([a, b]) =>
       `<div class="thin"></div><div class="between"><b>${a}</b>${pill(b)}</div>`,
   )
   .join("")}
 <p class="gap">The native sensor collects CPU, RAM, disk capacity, Search configuration and filtered event counts. It does not collect filenames, application contents or event messages.</p>
 <div class="gap">${button("livefilter", "View live cases")}</div></section></div>` +
    note(
      "Capture evidence for review",
      "Close the console if desired and run Windows_Evidence.cmd in the project folder. It saves real observations in the evidence directory without changing Windows or sending tickets.",
    )
  );
}
function labPage() {
  return (
    heading(
      "Scenario lab",
      "Run the same graph on isolated synthetic inputs. Each test uses a new alias.",
    ) +
    note(
      "Scope of the sandbox",
      "Search scenarios build and query a private SQLite fixture. The real Windows service adapter and external ticket gateway are never used for lab cases. If model mode is on, new lab cases can use model calls.",
      "mb aqua",
    ) +
    (o.lab
      ? note(
          "Last run · " + o.scenarios[o.lab.scenario],
          o.lab.result + "  " + o.lab.device,
          "mb",
        )
      : "") +
    '<div class="grid">' +
    Object.entries(o.scenarios)
      .map(
        ([k, v]) =>
          `<article class="card scene"><span class="label">${["approval", "timeout", "broken"].includes(k) ? "Approval test" : ["disabled", "boot", "healthy", "spike"].includes(k) ? "Negative control" : k === "cache" ? "Automatic action" : "Detection & policy"}</span><h2>${escape(v)}</h2>${button("demo", "Run test", "", k)}</article>`,
      )
      .join("") +
    "</div>"
  );
}
function fleetPage() {
  const f = o.fleet;
  return (
    heading(
      "Fleet replay",
      "One five-minute synthetic window on this computer.",
      button("fleet", "Replay 60,000 devices", "primary"),
    ) +
    `<div class="metrics">${metric("Steady ingress", "200/s", "2 KiB every five minutes")}${metric("Daily summaries", "17.28M", "All devices online")}${metric("Raw payload", "35.39 GB", "Per day before overhead")}${metric("5× burst", "1,000/s", "2.048 MB/s raw")}</div>
 <div class="cols"><article class="card"><h2>Replay result</h2>${
   f
     ? `<div class="data">${Object.entries(f)
         .map(
           ([k, v]) =>
             `<div><small>${escape(k.replaceAll("_", " "))}</small><b>${fmt(v, 3)}</b></div>`,
         )
         .join(
           "",
         )}</div>${note("Shared incident detected", fmt(f.linked_devices) + " PCs share the same synthetic site, build and crash signature. Route one parent and keep " + f.individual_cases + " urgent disk cases separate.", "aqua")}`
     : "<p>Start the replay to measure local deduplication, ordering and incident grouping.</p>"
 }</article>
 <article class="card"><h2>What this proves</h2><p>Replay 60,720 envelopes. Retain the latest sequence per device and collapse matching signatures when at least 20 devices share a cohort.</p><div class="thin"></div>
 <h3>Production path</h3><p>Signed endpoint service → authenticated gateway → partitioned event stream → fleet correlation → policy service → one-use device action → verification and IT handoff.</p><div class="gap">${note("Capacity still needs validation", "No PCs are contacted. This exercise excludes real network latency, queue throughput, model calls, external tickets and operating system overhead.", "warm")}</div></article></div>`
  );
}
function rulesPage() {
  return (
    heading(
      "Guardrails",
      "Executable policy " +
        escape(o.policy) +
        " · " +
        o.tools.length +
        " scoped MCP tools.",
    ) +
    `<div class="cols"><section class="card"><h2>Execution boundaries</h2><div class="gap">${note("Automatic", "Only the application’s own missing lookup index can be built automatically. Live builds need a separate launch grant.", "aqua")}</div>
 ${note("Approval required", "One Windows Search start needs eligible paired observations, fresh checks, a 30-minute launch grant, one operator decision and no attempt in 24 hours.", "warm gap")}
 ${note("Excluded", "No free-form shell, process termination, reboot, deletion, security changes or driver changes. Model recommendations cannot create new actions.", "rose gap")}</section>
 <section class="card"><h2>Read-only tools</h2><p>A per-case MCP session exposes minimized evidence and reviewed articles. No write tools or device selector are available.</p><div class="row gap">${o.tools.map((x) => pill(x, "blue")).join("")}</div><div class="thin"></div><h3>Uncertainty goes to IT</h3><p>Missing observations, an invalid model response, interrupted execution, a failed probe or an expired approval produce a review case. There is no blind action retry.</p></section></div>
 <h2 class="mb">Approved runbooks</h2><div class="grid">${o.kb.map((k) => `<article class="card"><div class="between"><span class="tagline">${k.id}</span>${pill(k.action)}</div><h3 class="gap">${escape(k.title)}</h3><p>${escape(k.text)}</p></article>`).join("")}</div>`
  );
}
function audit() {
  return (
    heading(
      "Audit trail",
      "Latest 80 decisions across lab and live operations. Times in UTC.",
    ) +
    '<section class="card flush">' +
    o.events
      .map(
        (e) =>
          `<button class="entry" data-do="case" data-value="${e.cid}" ${o.cases.some((x) => x.cid === e.cid) ? "" : "disabled"}><span>${clock(e.at)}</span><span>${escape(e.cid)}</span><b>${escape(e.agent)}</b><span>${escape(e.detail)}</span></button>`,
      )
      .join("") +
    "</section>"
  );
}
function render() {
  const n = o.cases.filter((r) => r.status === "approval").length;
  $("nav").innerHTML = pages
    .map(
      ([k, label, path], i) =>
        (i === 0 || i === 3
          ? `<span class="label">${i ? "Validation" : "Operations"}</span>`
          : "") +
        `<button data-do="page" data-value="${k}" class="navitem ${view === k ? "on" : ""}"><svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="1.7" fill="none" stroke-linejoin="round" stroke-linecap="round"><path d="${path}"/></svg>${label}${k === "approval" && n ? "<b>" + n + "</b>" : ""}</button>`,
    )
    .join("");
  $("railstatus").innerHTML =
    "<b>" +
    (o.cloud ? "Model mode" : "Local reasoning") +
    "</b>" +
    escape(o.cloud ? o.model : "No API key required");
  $("status").innerHTML =
    pill(o.watching ? "Monitoring Windows" : "On demand", "green") +
    " " +
    pill(
      o.freeze
        ? "Actions frozen"
        : o.gateway
          ? "IT gateway on"
          : "Local tickets",
      o.freeze ? "red" : "",
    );
  $("freeze").textContent = o.freeze ? "Release freeze" : "Freeze actions";
  $("freeze").className = o.freeze ? "danger" : "warn";
  $("body").innerHTML =
    (o.showcase
      ? note(
          "Synthetic walkthrough",
          "Temporary tickets and device evidence. No live collection or external delivery.",
          "mb warm",
        )
      : "") +
    (o.freeze
      ? note(
          "Execution frozen",
          "New effects are blocked. Read-only monitoring and IT escalation continue.",
          "rose mb",
        )
      : "") +
    (o.cloud
      ? note(
          "External model enabled",
          "Sanitized case facts are sent to your configured OpenAI model.",
          "mb warm",
        )
      : "") +
    {
      incidents,
      approval: incidents,
      lab: labPage,
      windows: windowsPage,
      fleet: fleetPage,
      rules: rulesPage,
      audit,
    }[view]();
}
async function refresh(auto = false) {
  const x = await api("overview");
  const sign = JSON.stringify([
    x.events[0],
    x.history.at(-1),
    x.freeze,
    x.watching,
    x.uplink,
    x.stats,
    x.cases.map((c) => c.receipt),
    x.search,
  ]);
  if (
    auto &&
    (sign === lastSignature ||
      busy ||
      document.activeElement?.tagName === "INPUT" ||
      $("confirm").open)
  )
    return;
  lastSignature = sign;
  o = x;
  if (view === "incidents" || view === "approval") {
    let rows = chosen();
    if (!rows.some((r) => r.cid === selected)) selected = rows[0]?.cid || "";
    record = selected ? await api("cases/" + selected) : null;
  }
  const scroll = document.querySelector(".list")?.scrollTop || 0;
  render();
  if (document.querySelector(".list"))
    document.querySelector(".list").scrollTop = scroll;
}
async function command(act, v) {
  if (busy && act !== "freeze") return;
  const bypass = busy && act === "freeze";
  busy = true;
  try {
    switch (act) {
      case "page":
        view = v;
        filter = "all";
        window.scrollTo(0, 0);
        break;
      case "case":
        selected = v;
        if (view !== "approval") view = "incidents";
        filter = "all";
        break;
      case "livefilter":
        filter = "live";
        view = "incidents";
        break;
      case "freeze": {
        if (
          o.freeze &&
          !(await confirmBox(
            "Release the freeze?",
            "Previously granted permissions still apply until they expire.",
            "Release",
          ))
        )
          return;
        await api("freeze", { value: !o.freeze });
        break;
      }
      case "demo": {
        sortScene = v || $("scenario").value;
        toast("Running the incident graph…");
        const r = await api("demo", { scenario: sortScene });
        if (r.cases.length) {
          selected = r.cases[0];
          view = "incidents";
          filter = "all";
          window.scrollTo(0, 0);
        } else view = "lab";
        toast(r.result);
        break;
      }
      case "approve":
      case "reject": {
        const cur = record;
        if (
          act === "approve" &&
          !(await confirmBox(
            cur.mode === "demo"
              ? "Approve this lab repair?"
              : "Authorize Windows Search start?",
            cur.dev +
              " · " +
              cur.cid +
              ". " +
              (cur.mode === "demo"
                ? "Build a private test index and check two results."
                : "Only proceed with explicit IT authorization. Indexing can use CPU and disk. One start, then two queries."),
            "Approve once",
          ))
        )
          return;
        toast("Applying the decision and checking the outcome…");
        await api("cases/" + cur.cid + "/decision", {
          decision: act,
          nonce: cur.nonce,
        });
        view = "incidents";
        filter = "all";
        toast("Decision recorded. Inspect the outcome and agent trail.");
        break;
      }
      case "question":
      case "prompt":
        await api("cases/" + selected + "/question", { question: v });
        break;
      case "feedback":
        await api("cases/" + selected + "/feedback", { label: v });
        toast("Feedback recorded locally.");
        break;
      case "export": {
        const data = await api("cases/" + selected + "/export");
        const a = document.createElement("a");
        a.href = URL.createObjectURL(
          new Blob([JSON.stringify(data, null, 2)], {
            type: "application/json",
          }),
        );
        a.download = selected + ".json";
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 3000);
        return;
      }
      case "scan":
        toast("Reading local Windows counters and logs…");
        toast((await api("scan", {})).result);
        break;
      case "watch":
        await api("watch", { value: !o.watching });
        break;
      case "fleet":
        toast("Processing synthetic envelopes…");
        await api("fleet", {});
        toast("Replay complete.");
        break;
    }
    await refresh();
  } catch (e) {
    toast(e.message);
    try {
      await refresh();
    } catch {}
  } finally {
    if (!bypass) busy = false;
  }
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("button[data-do]");
  if (b && !b.disabled) command(b.dataset.do, b.dataset.value || "");
});
document.addEventListener("change", (e) => {
  if (e.target.id === "filter") {
    filter = e.target.value;
    command("refresh", "");
  }
  if (e.target.id === "scenario") sortScene = e.target.value;
});
document.addEventListener("submit", (e) => {
  if (e.target.id === "ask") {
    e.preventDefault();
    const q = $("question").value.trim();
    if (q) command("question", q);
  }
});
refresh().catch(() => {
  $("body").innerHTML = note(
    "Console authorization required",
    "Launch the app from the project folder and open the private URL printed in the terminal.",
    "warm",
  );
});
setInterval(() => {
  if (!busy && o)
    refresh(true).catch(() =>
      toast("Connection lost. Check the terminal and refresh."),
    );
}, 5000);
