"use strict";
const $ = (id) => document.getElementById(id);
const it = location.pathname === "/desk";
const sessionKey = it ? "deskpulse" : "pulseEmployee";
const credential = location.hash.slice(1) || sessionStorage.getItem(sessionKey);
if (credential) {
  sessionStorage.setItem(sessionKey, credential);
  history.replaceState(null, "", location.pathname);
}
const svgPaths = {
  help: "M4 4H20V17H10L5 21V17H4Z M8 9H16M8 13H13",
  ticket:
    "M3 5H21V9A3 3 0 0 0 21 15V19H3V15A3 3 0 0 0 3 9Z M14 5V8 M14 11V13 M14 16V19",
  service: "M3 7L12 3L21 7V17L12 21L3 17Z M3 7L12 11L21 7 M12 11V21 M8 5L16 9",
  contact:
    "M3 14V11A9 9 0 0 1 21 11V15 M3 12H7V18H5Q3 18 3 16Z M21 12H17V18H19Q21 18 21 16Z M19 18Q18 22 12 21",
  desk: "M3 4H21V17H3Z M8 21H16 M12 17V21 M6 10H9L11 7L14 14L16 10H18",
  next: "M4 12H20 M14 6L20 12L14 18",
  back: "M20 12H4 M10 6L4 12L10 18",
  refresh:
    "M4 11A8 8 0 0 1 18 6L20 9M20 4V9H15 M20 13A8 8 0 0 1 6 18L4 15M4 20V15H9",
  plus: "M12 4V20 M4 12H20",
  person: "M4 21Q4 14 12 14Q20 14 20 21 M12 11A4 4 0 1 0 12 3A4 4 0 1 0 12 11Z",
  lock: "M5 10H19V21H5Z M8 10V7A4 4 0 0 1 16 7V10 M12 14V17",
  check: "M4 12L9 17L20 6",
};
const ico = (n, w = 19) =>
  `<svg aria-hidden="true" width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${svgPaths[n]}"/></svg>`;
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const btn = (a, l, cl = "", v = "", icon = "") =>
  `<button type="button" data-act="${a}" data-v="${esc(v)}" class="${cl}">${icon ? ico(icon) : ""}${esc(l)}</button>`;
const pill = (l, cl = "") => `<span class="pill ${cl}">${esc(l)}</span>`;
const statusTag = (s) =>
  pill(
    s,
    ["Closed", "Resolved"].includes(s)
      ? "good"
      : s === "Waiting"
        ? "amber"
        : "",
  );
const box = (t, p, cl = "") =>
  `<div class="box ${cl}"><b>${esc(t)}</b>${esc(p)}</div>`;
const kv = (l, v) =>
  `<div class="line"><span>${esc(l)}</span><b>${esc(v)}</b></div>`;
const opts = (o, s) =>
  Object.entries(o)
    .map(
      ([k, v]) =>
        `<option value="${esc(k)}" ${k === s ? "selected" : ""}>${esc(v)}</option>`,
    )
    .join("");
const nonce = () => crypto.randomUUID().replaceAll("-", "");
const when = (t) =>
  t
    ? new Date(t * 1000).toLocaleString(undefined, {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";
const active = (t) => !["Resolved", "Closed"].includes(t.status);
const stat = (label, val) =>
  `<div class="stat"><small>${esc(label)}</small><b>${esc(val)}</b></div>`;
const heroArt = `<svg class="art" viewBox="0 0 490 350" fill="none" aria-hidden="true"><g stroke="#67d7bd" stroke-width="1">${[53, 77, 99, 125, 153, 184, 218].map((r, i) => `<circle cx="294" cy="173" r="${r}" stroke-opacity="${0.36 - 0.039 * i}"/>`).join("")}<path d="M115 173H241L262 148L279 209L305 115L330 189L349 164L360 173H466" stroke="#8aebcf" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><g fill="#83d8c0"><circle cx="294" cy="74" r="5"/><circle cx="396" cy="245" r="5"/><circle cx="141" cy="173" r="4"/></g></g></svg>`;
const tile = (act, icon, l, t, c = "") =>
  `<button type="button" class="tile" data-act="${act}"><span class="square ${c}">${ico(icon, 24)}</span><span><b>${l}</b><small>${t}</small></span>${ico("next", 17)}</button>`;
let data,
  view = it ? "queue" : "home",
  ticket = null,
  desc = "",
  advice = null,
  matches = [],
  kind = "incident",
  origin = "direct",
  pending = false,
  toastId,
  requestId = nonce(),
  editId = nonce(),
  filter = "all",
  term = "",
  team = "",
  intentService = "",
  stale = false;
let liveSig = "";
function toast(t, bad = false) {
  const el = $("status");
  el.textContent = t;
  el.hidden = false;
  el.className = bad ? "bad" : "";
  clearTimeout(toastId);
  toastId = setTimeout(() => (el.hidden = true), 5400);
}
function confirmAction(t, p) {
  $("dtitle").textContent = t;
  $("dtext").textContent = p;
  const d = $("confirm");
  d.returnValue = "cancel";
  return new Promise((res) => {
    d.onclose = () => res(d.returnValue === "ok");
    d.showModal();
  });
}
async function api(path, body) {
  const r = await fetch("/api/support/" + path, {
    method: body ? "POST" : "GET",
    cache: "no-store",
    headers: {
      "x-desk-key": credential || "",
      "content-type": "application/json",
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const value = await r.json();
  if (!r.ok)
    throw new Error(
      value.error || "The service could not process the request.",
    );
  return value;
}
const openCount = () => data.tickets.filter(active).length;
function nav() {
  const unread = data.tickets.filter((v) => v.unread).length;
  const menu = it
    ? [
        ["queue", "Support queue"],
        ["insights", "Service insights"],
      ]
    : [
        ["home", "Help center"],
        ["mine", "My tickets"],
        ["health", "Device health"],
        ["contact", "Contact IT"],
      ];
  $("nav").innerHTML =
    menu
      .map(
        ([a, n]) =>
          `<button data-act="${a}" class="${view === a || (view === "detail" && a === (it ? "queue" : "mine")) ? "chosen" : ""}">${n}${a === "mine" && unread ? `<span class="count">${unread}</span>` : ""}</button>`,
      )
      .join("") + (it ? '<a class="link" href="/">Endpoint console</a>' : "");
  $("product").textContent = it ? "IT OPERATIONS" : "HELP CENTER";
  $("role").innerHTML =
    `<span class="av">${ico(it ? "lock" : "person", 17)}</span>${it ? "IT operator" : "Employee"}`;
}
const h = (title, subtitle, tools = "") =>
  `<div class="between head"><div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div><div class="row">${tools}</div></div>`;
const empty = (title, body, icon = "ticket") =>
  `<div class="empty"><span class="square">${ico(icon, 23)}</span><h3>${esc(title)}</h3><p>${esc(body)}</p></div>`;
const quick = (r) =>
  `<button class="quick" data-act="detail" data-v="${esc(r.ref)}"><span><strong>${r.unread && !it ? '<span class="unread"></span>' : ""}${esc(r.title)}</strong><small>${esc(r.ref)} &nbsp;·&nbsp; ${esc(r.team)} &nbsp;·&nbsp; ${when(r.updated)}</small></span>${statusTag(r.status)}</button>`;
const recent = () => [...data.tickets].sort((a, b) => b.updated - a.updated);
const formInput = (label, value = "") =>
  `<label>${label}<textarea id="desc" placeholder="Describe what you expected and what happened instead." required minlength="4" maxlength="1200">${esc(value)}</textarea></label>`;
function home() {
  return `<section class="hero">${heroArt}<div class="inside">
 <div class="kicker">Employee support</div><h1>How can we help?</h1>
 <p>Describe an issue for guided help, or go straight to IT below.</p>
 <form id="assistant" class="ask">${ico("help", 22)}<input aria-label="Describe your issue" autocomplete="off" id="desc" required minlength="4" maxlength="1200" placeholder="My microphone isn’t working in Teams"><button class="primary">Ask assistant ${ico("next", 17)}</button></form></div></section>
 <div class="grid">${tile("direct", "ticket", "Raise a ticket", "Report an issue directly to IT.")}${tile("service", "service", "Request a service", "Access, software or equipment.", "purple")}${tile("contact", "contact", "Contact IT", "Ask for a callback or find support.", "ocean")}</div>
 <div class="cols"><section class="card"><div class="between"><h2>Recent tickets</h2>${btn("mine", "View all", "textbtn")}</div>${recent().slice(0, 4).map(quick).join("") || empty("No tickets yet", "Your reports and issues detected on this PC will appear here.")}</section>
 <section class="card"><div class="between"><h2>This computer</h2>${ico("desk", 24)}</div><div class="topgap">${pill(data.monitor ? "Monitoring on" : "Monitoring off", data.monitor ? "good" : "")}</div>
 <p class="topgap">${data.device ? "Last reading " + when(data.device.t) + ". " + (data.device.partial ? "Some sources were unavailable." : "You can report an issue at any time.") : data.windows ? "Waiting for a Windows observation. You can ask for help now." : "Windows readings are unavailable on this host. Support still works."}</p>
 <div class="actions">${btn("health", "View device health", "textbtn", "", "next")}</div></section></div>`;
}
function health() {
  const s = data.device;
  const v = (val, u = "") => (val == null ? "Unknown" : String(val) + u);
  return (
    h(
      "Device health",
      "A device reading cannot tell whether every application works.",
      btn("refresh", "Refresh", "", "", "refresh"),
    ) +
    (s
      ? `<div class="stats">${stat("CPU", v(s.cpu, "%"))}${stat("Memory", v(s.ram, "%"))}${stat("Free space", v(s.free, " GiB"))}${stat("Windows Search", v(s.service))}</div>${box((data.showcase ? "Synthetic sample · " : "Windows reading · ") + when(s.t), s.stale ? "This sample is over five minutes old or its clock is inconsistent." : s.partial ? "Some measurements were incomplete." : "No event messages are displayed.", s.partial || s.stale ? "warm" : "mint")}`
      : box(
          "No Windows measurements yet",
          data.windows
            ? "The automatic monitor collects readings while the app is running. If paused, an operator can resume it."
            : "The native collector requires Windows. This does not restrict access to support.",
        )) +
    `<div class="card topgap"><h2>Issues found by the monitor</h2>${
      data.tickets
        .filter((r) => r.origin === "monitor")
        .map(quick)
        .join("") || "<p>No automatic referrals for this profile.</p>"
    }<div class="actions">${btn("direct", "Report another issue", "primary")}${btn("contact", "Contact IT")}</div></div>`
  );
}
function contact() {
  const c = data.contact;
  return (
    h("Contact IT", "You can request help without using the assistant.") +
    `<div class="cols equal"><section class="card stack"><span class="square">${ico("contact", 24)}</span><h2>Request a callback</h2><p>Describe your issue and choose when you prefer to be contacted. The local service desk will see a callback request. This pilot does not place phone calls.</p><div class="row">${btn("callback", "Request callback", "primary")}${btn("direct", "Raise a ticket")}</div></section>
 <section class="card stack"><h2>Other ways to reach IT</h2>${
   Object.keys(c).length
     ? (c.phone
         ? `<a class="link" href="tel:${esc(c.phone)}">${esc(c.phone)}</a>`
         : "") +
       (c.email
         ? `<a class="link" href="mailto:${esc(c.email)}">${esc(c.email)}</a>`
         : "") +
       (c.portal
         ? `<a class="link" rel="noopener noreferrer" href="${esc(c.portal)}" target="_blank">Open company support portal ↗</a>`
         : "") +
       btn("savecontact", "Save offline contact card")
     : box(
         "No company contacts configured",
         "Use your employer’s official helpdesk directory on another device. The local callback form still works.",
       )
 }
 <p class="hint">If your PC cannot start, use another device and a company-approved support channel. Keep private session links on this PC.</p></section></div>`
  );
}
function suggestions() {
  return matches.length
    ? `<div class="card stack"><h3>Possibly related tickets</h3><p>Open an existing ticket to add context, or continue if this is a separate issue.</p>${matches.map(quick).join("")}</div>`
    : "";
}
function guided() {
  return (
    h(
      "Guided support",
      "Your description stays local during triage. No ticket is created until you submit one.",
      btn("direct", "Skip to ticket", "", "", "ticket"),
    ) +
    `<div class="cols"><div class="card stack"><div class="msg mine"><b>Your issue</b>${esc(desc)}</div>
 <div class="msg it"><div class="kicker">DeskPulse assistant</div><h3>${esc(advice.title)}</h3><p>${esc(advice.advice)}</p>${advice.question ? `<p><b>${esc(advice.question)}</b></p><div class="row">${btn("follow", "Yes", "", "yes")}${btn("follow", "No", "", "no")}</div>` : ""}</div>
 <small>${esc(advice.reference)} · ${esc(advice.engine)} · Read-only guidance</small>
 <div class="actions">${btn("proceed", advice.requires_request ? "Review service request" : "Review ticket", "primary")}${btn("callback", "Request callback")}${btn("home", "Done")}</div></div>
 <div class="stack">${suggestions()}${box("Suggested team", advice.team + ". Support is available even when all device measurements look normal.", "mint")}
 <div class="card"><h3>Need another route?</h3><p>Contact IT directly or use the approved service catalog.</p><div class="actions">${btn("contact", "Contact IT")}${btn("service", "Request service")}</div></div></div></div>`
  );
}

function intake() {
  const callback = kind === "callback",
    service = kind === "service",
    s = data.device;
  const why = service
    ? "Enter a business reason. Security reports go to incident review. Other requests need a service decision."
    : callback
      ? "This request appears in the IT queue. The time is a preference."
      : "A missing or normal device reading never prevents you from contacting IT.";
  return (
    h(
      service
        ? "Request a service"
        : callback
          ? "Request a callback"
          : "Raise a ticket",
      why,
      btn("home", "Back to help", "textbtn", "", "back"),
    ) +
    `<div class="cols"><form class="card stack" id="newticket">
 ${service ? `<label>Service<select id="service">${opts(data.services, intentService)}</select></label>` : ""}
 ${callback ? '<label>Preferred callback window<select id="window"><option>Next available</option><option>Morning</option><option>Afternoon</option></select></label>' : ""}
 ${formInput(service ? "What do you need and why?" : "How can IT help?", desc)}
 <small>Exclude passwords, one-time codes, sensitive personal data and private links.</small>
 <label>Impact on your work<select id="impact"><option value="limited">I can work with limitations</option><option value="blocked">Work blocked</option><option value="minor">Minor inconvenience or planned request</option></select></label>
 ${s && !s.stale ? `<label class="check"><input type="checkbox" id="attach"><span>Attach the latest CPU, memory, free disk space and Search state. A timestamp and coverage flags are included.</span></label>` : ""}
 ${data.dispatch ? '<label class="check"><input type="checkbox" id="external"><span>Also send this report and any selected snapshot to the configured company gateway. Later comments stay local.</span></label>' : ""}
 <div class="row"><button class="primary" type="submit">${callback ? "Submit callback request" : service ? "Submit service request" : "Submit ticket"}</button>${btn("home", "Cancel")}</div></form>
 <div class="stack"><div id="related">${suggestions()}</div>
 ${box("What happens next", "DeskPulse assigns a local ticket ID and support team. Exact repeats return the open ticket. You can follow replies in My tickets.", "mint")}
 ${box(data.dispatch ? "Optional external delivery" : "Local pilot", data.dispatch ? "An external reference appears only after an acknowledgement." : "The ticket is stored on this computer for the IT operator. No external helpdesk, email or phone service is connected.")}
 </div></div>`
  );
}
function rowMatches(t) {
  return (
    (!team || team === t.team) &&
    (!term ||
      [t.title, t.ref, t.team, t.category, t.origin]
        .join(" ")
        .toLowerCase()
        .includes(term.toLowerCase())) &&
    (filter === "all" ||
      filter === t.status ||
      (filter === "active" && active(t)) ||
      (filter === "sla" && t.sla.includes("overdue")) ||
      (filter === "requests" && t.kind === "service") ||
      (filter === "monitor" && t.origin === "monitor") ||
      (filter === "unread" && t.unread))
  );
}
function rows() {
  const items = data.tickets.filter(rowMatches);
  if (!items.length)
    return empty(
      data.tickets.length ? "No matching tickets" : "No tickets yet",
      it
        ? "Employee reports and live monitor referrals will appear here. Synthetic lab cases stay in the endpoint console."
        : "Use Raise a ticket whenever something is not working.",
    );
  return `<div class="tbl"><table><thead><tr><th>Ticket</th><th>Priority</th><th>Team</th><th>Status</th><th>${it ? "SLA" : "Updated"}</th></tr></thead><tbody>${items.map((r) => `<tr><td><button class="textbtn" data-act="detail" data-v="${r.ref}">${r.unread && !it ? '<span class="unread"></span>' : ""}${esc(r.title)}</button><small>${esc(r.ref)} · ${esc(r.origin)}</small></td><td>${pill(r.priority, r.priority === "P2" ? "bad" : "")}</td><td>${esc(r.team)}</td><td>${statusTag(r.status)}</td><td class="${r.sla.includes("overdue") ? "badtext" : ""}">${it ? esc(r.sla) : when(r.updated)}${it && active(r) && !r.paused_at ? `<div class="time">Due ${when(r.replied ? r.fix_due : r.reply_due)}</div>` : ""}</td></tr>`).join("")}</tbody></table></div>`;
}
const overdue = () =>
  data.tickets.filter((r) => r.sla.includes("overdue")).length;
const stats = () =>
  `<div class="stats">${stat("Active tickets", openCount())}${stat("Work blocked or P2", data.tickets.filter((t) => active(t) && t.priority === "P2").length)}${stat("SLA overdue", overdue())}${stat("Pending decisions", data.tickets.filter((r) => r.approval === "Pending").length)}</div>`;
function queue() {
  const groups = [...new Set(data.tickets.map((t) => t.team))].sort();
  const filters = {
    all: "All tickets",
    active: "Active",
    Open: "Open",
    "In progress": "In progress",
    Waiting: "Waiting",
    Resolved: "Resolved",
    Closed: "Closed",
    requests: "Service requests",
    monitor: "From monitor",
    sla: "SLA overdue",
  };
  if (!it) filters.unread = "Unread";
  return (
    h(
      it ? "Support queue" : "My tickets",
      it
        ? "Employee requests and monitor referrals. Select a ticket to own it, reply or record a decision."
        : "Open a ticket for updates, confirm a resolution or reopen an issue.",
      (it &&
      data.showcase &&
      data.tickets.some((r) => r.origin === "monitor" && r.priority === "P3")
        ? btn("worsen", "Simulate critical disk space", "primary")
        : "") +
        btn("refresh", "Refresh", "", "", "refresh") +
        (it ? "" : btn("direct", "Raise a ticket", "primary", "", "plus")),
    ) +
    (it ? stats() : "") +
    `<div class="card"><div class="filters"><input placeholder="Search ticket IDs, categories or teams" aria-label="Search tickets" id="query" value="${esc(term)}"><select id="filter" aria-label="Status">${opts(filters, filter)}</select><select id="team" aria-label="Filter by team"><option value="">All teams</option>${opts(Object.fromEntries(groups.map((t) => [t, t])), team)}</select></div><div id="tickets">${rows()}</div></div>
 <p class="hint topgap">${it ? "SLA targets use elapsed time. An internal note is never counted as a public response. Open Endpoint console for monitoring, approvals, scenarios and fleet replay." : "Monitor referrals can appear without a manual request. Updates are stored in this local workspace."}</p>`
  );
}
function insights() {
  const list = data.tickets,
    ratings = list.filter((t) => t.rating).map((t) => t.rating),
    closed = list.filter((t) => t.status === "Closed");
  const reopened = list.filter((t) => t.reopens).length;
  const groups = Object.entries(data.categories)
    .map(([k, v]) => [
      v,
      list.filter((t) => active(t) && t.category === k).length,
    ])
    .filter((g) => g[1])
    .sort((a, b) => b[1] - a[1]);
  return (
    h(
      "Service insights",
      "Numbers reflect local support tickets. Monitoring lab examples are excluded.",
      btn("refresh", "Refresh", "", "", "refresh"),
    ) +
    stats() +
    `<div class="cols equal"><section class="card"><h2>Active categories</h2><p>Repeated topics can guide investigation. A shared category does not establish a common cause.</p>${groups.map(([k, v]) => kv(k, v)).join("") || empty("No active cases", "Create an employee ticket or wait for a live referral.")}</section>
 <section class="card"><h2>Service quality</h2>${kv("Confirmed closed", closed.length)}${kv("Reopened at least once", reopened)}${kv("Employee feedback", ratings.length ? (ratings.reduce((a, b) => a + b, 0) / ratings.length).toFixed(1) + "/5 (" + ratings.length + ")" : "No ratings yet")}${kv("Automatic referrals", list.filter((t) => t.origin === "monitor").length)}
 <div class="rule"></div><h3>First response / resolution</h3>${kv("P2", "15 minutes / 2 hours")}${kv("P3", "4 hours / 24 hours")}${kv("P4", "24 hours / 72 hours")}<p class="hint topgap">Open, active and waiting tickets continue to age. A missed target sends the case to the local Service lead queue. Production thresholds require IT approval.</p></section></div>`
  );
}
function controls(t) {
  if (it) {
    if (!active(t))
      return box(
        t.status === "Resolved"
          ? "Awaiting employee confirmation"
          : "Confirmed by employee",
        "Employees can reopen the same ticket if the issue returns.",
        "mint",
      );
    let actions = {
      reply: "Reply to employee",
      assign: "Take ownership or transfer",
      wait: "Ask for more information",
      note: "Add private IT note",
      resolve: "Propose resolution",
      escalate: "Escalate to service lead",
    };
    if (t.approval === "Pending") {
      delete actions.resolve;
      actions.approve = "Record service approval";
      actions.deny = "Decline service request";
    }
    if (t.escalation >= 2) delete actions.escalate;
    return `<form id="update" class="card stack"><h2>IT response</h2><label>Action<select id="action">${opts(actions, "reply")}</select></label><div id="assignment" hidden><label>Team<select id="assignteam">${opts(Object.fromEntries(data.teams.map((t) => [t, t])), t.team)}</select></label></div>
   <label id="labelText"><span id="noteLabel">Message to employee</span><textarea id="reply" maxlength="1200" required></textarea></label><p id="actHint" class="hint">This reply will appear in My tickets.</p><button class="primary">Save update</button></form>`;
  }
  if (active(t))
    return `<form id="update" class="card stack"><h2>Add information</h2><label>Message for IT<textarea id="reply" required maxlength="1200" placeholder="New detail about the same issue"></textarea></label><button class="primary">Add comment</button></form>`;
  return `<div class="card stack">${t.status === "Resolved" ? "<h2>Did this fix the problem?</h2>" + btn("confirm", "Yes, close ticket", "primary", "", "check") : "<h2>Closed by you</h2>"}
 ${t.status === "Closed" && !t.rating ? `<form class="stack" id="rating"><label>Rate this support experience<select id="ratingValue" required><option value="">Choose a rating</option>${[5, 4, 3, 2, 1].map((n) => `<option value="${n}">${n} out of 5</option>`).join("")}</select></label><button>Save rating</button></form>` : ""}
 <form class="stack" id="reopen"><label>Still having trouble?<textarea required maxlength="1200" id="reopenText" placeholder="What is still failing?"></textarea></label><button>Reopen ticket</button></form></div>`;
}
function detail() {
  const t = ticket;
  return (
    btn(
      it ? "queue" : "mine",
      it ? "Support queue" : "My tickets",
      "textbtn",
      "",
      "back",
    ) +
    `<div class="between head topgap"><div><span class="id">${esc(t.ref)}</span><h1>${esc(t.title)}</h1><p>${esc(t.team)} · Opened ${when(t.opened)}</p></div><div class="row">${statusTag(t.status)}${pill(t.priority, t.priority === "P2" ? "bad" : "")}${btn("refresh", "Refresh", "", "", "refresh")}</div></div>
 <div id="fresh"></div>
 ${!it && t.category === "security" ? box("Contact security directly", "Use your organization’s official security reporting channel immediately. This local record does not notify an on-call responder.", "warm") : ""}
 <div class="cols ticketcols"><div class="card stack">
 <h2>Conversation</h2><div class="msg mine"><b>${t.origin === "monitor" ? "Windows monitor" : "Employee report"}</b><div class="details">${esc(t.body)}</div></div>
 ${t.history.map((m) => `<div class="msg ${m.internal ? "private" : m.actor === "IT" ? "it" : m.actor === "Employee" ? "mine" : ""}"><div class="between"><strong>${esc(m.actor)} · ${esc(m.event)}</strong><span class="time">${when(m.at)}</span></div><div class="details">${esc(m.body)}</div></div>`).join("")}
 </div><div class="stack">${controls(t)}
 <section class="card"><h2>Ticket details</h2>${kv("Source", t.origin)}${kv("Impact", t.impact)}${it ? kv("Local profile", t.owner) : ""}${kv("Assignment", t.assignee || "Team queue")}${kv("First response", t.replied ? when(t.replied) : t.paused_at ? "Paused" : "Due " + when(t.reply_due))}${kv("Resolution target", t.paused_at ? "Paused" : when(t.fix_due))}${kv("SLA", t.sla)}${kv("Delivery", t.delivery)}
 ${t.kind === "service" ? kv("Service decision", t.approval) : ""}${t.rating ? kv("Feedback", t.rating + "/5") : ""}
 ${t.monitor_id ? `<a class="link topgap" href="/?case=${encodeURIComponent(t.monitor_id)}">View monitoring evidence</a>` : ""}
 ${t.snapshot ? `<h3 class="topgap">Shared reading</h3>${kv("Measured", when(t.snapshot.t))}${kv("CPU / RAM", (t.snapshot.cpu ?? "—") + "% / " + (t.snapshot.ram ?? "—") + "%")}${kv("Free GiB", t.snapshot.free ?? "—")}${kv("Search", t.snapshot.service ?? "—")}${kv("Partial reading", t.snapshot.partial ? "Yes" : "No")}` : ""}
 <p class="hint topgap">The ticket ID is local. An external reference appears only after a gateway receipt. Messages on this screen stay in the pilot.</p></section>
 </div></div>`
  );
}

function draw() {
  nav();
  $("body").innerHTML =
    (data.showcase
      ? '<div class="preview">Synthetic walkthrough · No Windows changes or external delivery · Temporary session</div>'
      : "") +
    (it && data.worker_error
      ? box("Background worker", data.worker_error, "warm")
      : "") +
    {
      home,
      mine: queue,
      queue,
      health,
      contact,
      form: intake,
      assist: guided,
      detail,
      insights,
    }[view]();
}
function reset() {
  desc = "";
  advice = null;
  matches = [];
  intentService = "";
  kind = "incident";
  origin = "direct";
  requestId = nonce();
}
function dashboard(x) {
  data = x;
  liveSig = JSON.stringify([x.tickets, x.device, x.monitor, x.worker_error]);
}
async function pull() {
  const x = await api("home");
  if (x.role !== (it ? "it" : "employee"))
    throw Error("Use the private URL for this role.");
  dashboard(x);
}
function changeView(next) {
  view = next;
  draw();
  window.scrollTo(0, 0);
}
async function openTicket(ref) {
  ticket = await api("tickets/" + ref);
  editId = nonce();
  stale = false;
  if (!it && ticket.history.length)
    await api("tickets/" + ref + "/seen", { seq: ticket.history.at(-1).seq });
  await pull();
  changeView("detail");
}
async function guide(answer) {
  advice = await api("ask", {
    description: desc,
    follow: answer,
    previous: answer ? advice.category : "",
  });
  matches = await api("match", { description: desc });
  changeView("assist");
}
async function create() {
  desc = $("desc").value.trim();
  const req = {
    description: desc,
    nonce: requestId,
    origin,
    kind,
    impact: $("impact").value,
    service: $("service")?.value || "",
    window: $("window")?.value || "Next available",
    attach: $("attach")?.checked || false,
    external: $("external")?.checked || false,
  };
  if (
    req.external &&
    !(await confirmAction(
      "Send to the configured IT gateway?",
      "IT will receive your report, assigned category and any selected snapshot. Confirm that you can share them.",
    ))
  )
    return;
  const result = await api("tickets", req);
  reset();
  await openTicket(result.ref);
  toast(
    result.duplicate
      ? "Existing ticket found. Check the impact and delivery status here."
      : "Saved in the local IT queue · " + result.ref,
  );
}
async function update(action, text = "", team = "", rating = null) {
  if (stale)
    throw Error("A newer update is available. Refresh before editing.");
  if (
    ["approve", "deny", "resolve", "confirm", "reopen", "escalate"].includes(
      action,
    ) &&
    !(await confirmAction(
      "Confirm this update?",
      action === "approve"
        ? "This records an IT review only. It cannot grant access or install software."
        : "The ticket history will record this decision.",
    ))
  )
    return;
  const result = await api("tickets/" + ticket.ref, {
    action,
    text,
    team,
    rating,
    nonce: editId,
    revision: ticket.revision,
  });
  await openTicket(result.ref);
  toast("Ticket updated.");
}
async function handle(a, v = "") {
  if (["home", "queue", "mine", "contact", "health", "insights"].includes(a)) {
    if (a === "home" || a === "mine" || a === "queue") reset();
    if (a === "mine" || a === "queue") {
      term = "";
      filter = "all";
      team = "";
    }
    await pull();
    changeView(a);
    return;
  }
  if (a === "worsen" && it && data.showcase) {
    const r = await fetch("/api/showcase/disk", {
      method: "POST",
      headers: { "x-desk-key": credential, "content-type": "application/json" },
      body: "{}",
    });
    if (!r.ok) throw Error("Walkthrough event unavailable.");
    await pull();
    filter = "all";
    term = "";
    team = "";
    draw();
    toast("The forecast is now a P2 incident. The ticket ID is unchanged.");
    return;
  }
  if (a === "refresh") {
    if (view === "detail") await openTicket(ticket.ref);
    else {
      await pull();
      draw();
    }
  } else if (a === "detail") await openTicket(v);
  else if (["direct", "service", "callback", "proceed"].includes(a)) {
    const fromAdvice = view === "assist";
    if (!fromAdvice) reset();
    kind =
      a === "service" || (a === "proceed" && advice?.requires_request)
        ? "service"
        : a === "callback"
          ? "callback"
          : "incident";
    origin =
      a === "callback"
        ? "contact"
        : a === "service"
          ? "catalog"
          : fromAdvice
            ? "assistant"
            : "direct";
    intentService =
      kind === "service" && advice?.category in data.services
        ? advice.category
        : "";
    if (fromAdvice && advice?.answer && !desc.includes("[Clarification]")) {
      const extra = " [Clarification] " + advice.asked + " — " + advice.answer;
      if (desc.length + extra.length <= 1200) desc += extra;
    }
    requestId = nonce();
    changeView("form");
  } else if (a === "follow") await guide(v);
  else if (a === "confirm") await update("confirm");
  else if (a === "savecontact") {
    let card = Object.entries(data.contact)
      .map(([k, v]) => k + "  " + v)
      .join("\n");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(
      new Blob(["IT support contacts\n\n" + card], { type: "text/plain" }),
    );
    link.download = "IT-support-contacts.txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 2500);
  }
}
async function lock(fn) {
  if (pending) return;
  pending = true;
  const b = document.querySelectorAll("main button,nav button");
  b.forEach((x) => (x.disabled = true));
  try {
    await fn();
  } catch (e) {
    toast(e.message, true);
  } finally {
    pending = false;
    b.forEach((x) => (x.disabled = false));
  }
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-act]");
  if (b) lock(() => handle(b.dataset.act, b.dataset.v));
});
document.addEventListener("submit", (ev) => {
  if (ev.target.method === "dialog" || ev.target.closest("dialog")) return;
  ev.preventDefault();
  const id = ev.target.id;
  lock(async () => {
    if (id === "assistant") {
      desc = $("desc").value.trim();
      await guide("");
    }
    if (id === "newticket") await create();
    if (id === "update")
      await update(
        it ? $("action").value : "comment",
        $("reply").value,
        $("assignteam")?.value || "",
      );
    if (id === "reopen") await update("reopen", $("reopenText").value);
    if (id === "rating")
      await update("rate", "", "", Number($("ratingValue").value));
  });
});
let timer;
document.addEventListener("input", (e) => {
  if (e.target.id === "query") {
    term = e.target.value;
    $("tickets").innerHTML = rows();
  }
  if (e.target.id === "desc" && view === "form") {
    const val = e.target.value.trim();
    clearTimeout(timer);
    matches = [];
    $("related").innerHTML = "";
    if (val.length >= 4)
      timer = setTimeout(async () => {
        try {
          const found = await api("match", { description: val });
          if (view === "form" && $("desc")?.value.trim() === val) {
            matches = found;
            $("related").innerHTML = suggestions();
          }
        } catch {
          /* Sensitive formats are also rejected on submit. */
        }
      }, 450);
  }
});
document.addEventListener("change", (e) => {
  if (e.target.id === "filter" || e.target.id === "team") {
    team = $("team").value;
    filter = $("filter").value;
    $("tickets").innerHTML = rows();
  }
  if (e.target.id === "action") {
    const key = e.target.value;
    $("assignment").hidden = key !== "assign";
    $("labelText").hidden = key === "assign";
    $("reply").required = !["assign", "escalate"].includes(key);
    $("noteLabel").textContent =
      key === "note" ? "Internal IT note" : "Message to employee";
    $("actHint").textContent =
      {
        note: "Only staff can see this note. It does not acknowledge the incident.",
        assign: "Transfers responsibility in the local team queue.",
        escalate: "Transfers the case to the service lead.",
        resolve: "The employee can confirm or reopen this proposal.",
        approve: "Records an IT decision only. No access is granted.",
        deny: "Provide a reason. The employee may ask for a review.",
      }[key] || "This reply will appear in My tickets.";
    $("reply").value = "";
  }
});
async function refresh() {
  if (pending || $("confirm").open) return;
  try {
    const old = liveSig;
    const x = await api("home");
    if (pending || x.role !== (it ? "it" : "employee")) return;
    dashboard(x);
    if (old === liveSig) return;
    nav();
    if (view === "detail") {
      const latest = data.tickets.find((t) => t.ref === ticket.ref);
      if (latest && latest.revision !== ticket.revision) {
        if (
          document.querySelector("textarea")?.value ||
          $("confirm").open ||
          ($("action")?.value && $("action").value !== "reply")
        ) {
          stale = true;
          $("fresh").innerHTML = box(
            "Ticket changed",
            "Save your draft elsewhere and refresh before replying.",
            "warm",
          );
        } else await lock(() => openTicket(ticket.ref));
      }
    } else if (view === "home" && $("desc")?.value) return;
    else if (view === "queue" || view === "mine") {
      if (document.activeElement?.id === "query")
        $("tickets").innerHTML = rows();
      else draw();
    } else if (!["form", "assist"].includes(view)) draw();
  } catch {
    toast(
      "Connection interrupted. Check the local app or reopen its current private URL.",
      true,
    );
  }
}
(async () => {
  try {
    await pull();
    draw();
    setInterval(refresh, 5500);
  } catch {
    $("body").innerHTML = box(
      "Session unavailable",
      "Open the current private link printed for this role. Restart DeskPulse if the local server has closed.",
      "warm",
    );
  }
})();
