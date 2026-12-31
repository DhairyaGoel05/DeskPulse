"use strict";
const el = (id) => document.getElementById(id);
const key = location.hash.slice(1) || sessionStorage.getItem("fleet");
if (key) {
  sessionStorage.setItem("fleet", key);
  history.replaceState(null, "", "/");
}
let ticketOffset = 0,
  tickets = [];
let offset = 0,
  device = "",
  mode = "active",
  cluster = "",
  reviewOffset = 0,
  reviews = [],
  busy = false;
const esc = (x) =>
  String(x ?? "").replace(
    /[<>&"']/g,
    (c) =>
      ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const clock = (t) => (t ? new Date(t * 1000).toLocaleString() : "Never");
async function api(url, body) {
  const r = await fetch(url, {
    method: body ? "POST" : "GET",
    headers: {
      authorization: "Bearer " + key,
      "content-type": "application/json",
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok)
    throw Error(
      r.status === 409
        ? "A newer update exists. Refresh this queue."
        : "Request failed. Check the current operator session.",
    );
  return r.json();
}
const label = (t, n) =>
  '<div class="stat"><small>' +
  t +
  "</small><b>" +
  n.toLocaleString() +
  "</b></div>";
const cell = (x) => "<td>" + x + "</td>";
const fields = {
  crash: "Application crashes",
  storage: "Storage errors",
  load: "Resource pressure",
  space: "Disk space",
  power: "Unexpected restart",
  coverage: "Incomplete readings",
  search: "Windows Search",
  services: "Service termination",
  cache: "Diagnostic index",
  untrusted: "Rejected input",
};
function render(data) {
  el("demo").hidden = !data.demo;
  el("stamp").textContent = "Updated " + clock(data.now);
  el("summary").textContent =
    data.online.toLocaleString() +
    " devices reported in the last 31 minutes · " +
    data.pending.toLocaleString() +
    " awaiting first report";
  el("stats").innerHTML =
    label("Enrolled devices", data.enrolled) +
    label("Late reports", data.overdue) +
    label("Queue entries", data.queue_count) +
    label("Priority 2", data.urgent);
  const cases = ["active", "history"].includes(mode);
  el("subject").textContent =
    (cases ? "Incidents" : "Devices") + (device ? " · " + device : "");
  el("backGroup").hidden = !cluster;
  if (cluster) el("subject").textContent = "Crash group · " + cluster;
  el("groups").textContent =
    data.active === 0
      ? "No active incidents across the fleet"
      : data.active.toLocaleString() +
        " active device incidents · " +
        data.groups
          .slice(0, 4)
          .map((g) => fields[g.family] + " " + g.devices)
          .join("   ·   ");
  const head = cases
    ? [
        "Device",
        "Condition",
        "Component",
        "Priority",
        "Status",
        "Last reading",
        "Action",
      ]
    : ["Device", "Last reading", "CPU", "RAM", "Free GiB", "Coverage"];
  const rows = data.rows
    .map((r) => {
      const d =
        '<button class="textbtn" data-id="' +
        esc(r.device) +
        '">' +
        esc(r.device) +
        "</button>";
      const stamp = esc(clock(r.observed));
      if (cases && r.members > 1) {
        const jump =
          '<button class="textbtn" data-cluster="' +
          esc(r.parent) +
          '">' +
          r.members.toLocaleString() +
          " devices</button>";
        const bulk =
          r.snapshot && r.open_members
            ? ' <button class="textbtn" data-bulk="' +
              esc(r.parent) +
              '" data-snapshot="' +
              esc(r.snapshot) +
              '" data-count="' +
              Number(r.open_members) +
              '" data-label="' +
              esc(r.component) +
              '">Acknowledge all</button>'
            : "";
        return (
          "<tr>" +
          [
            jump,
            esc(fields.crash),
            esc(r.component),
            esc(r.severity),
            esc(r.state),
            stamp,
            '<button data-cluster="' +
              esc(r.parent) +
              '">View group</button>' +
              bulk,
          ]
            .map(cell)
            .join("") +
          "</tr>"
        );
      }
      const parts = cases
        ? [
            d,
            esc(fields[r.family]),
            esc(r.component || "—"),
            '<span class="pill ' +
              (r.severity === "P2" ? "bad" : "") +
              '">' +
              esc(r.severity) +
              "</span>",
            esc(r.state),
            stamp,
            r.state === "Open"
              ? '<button class="textbtn" data-ack="' +
                esc(r.device) +
                '" data-family="' +
                esc(r.family) +
                '" data-rev="' +
                Number(r.revision) +
                '">Acknowledge</button>'
              : "—",
          ]
        : [
            d,
            stamp,
            r.cpu === null ? "—" : r.cpu + "%",
            r.ram === null ? "—" : r.ram + "%",
            r.free ?? "—",
            !r.observed ? "Pending" : r.partial ? "Partial" : "Complete",
          ];
      return "<tr>" + parts.map(cell).join("") + "</tr>";
    })
    .join("");
  el("rows").innerHTML = rows
    ? "<table><thead><tr>" +
      head.map((n) => "<th>" + n + "</th>").join("") +
      "</tr></thead><tbody>" +
      rows +
      "</tbody></table>"
    : '<div class="empty">No matching records</div>';
  el("page").textContent = data.rows.length
    ? offset + 1 + "–" + (offset + data.rows.length)
    : "No results";
  el("prev").disabled = !offset;
  el("next").disabled = !data.more;
  tickets = data.tickets;
  el("eventTickets").hidden = !tickets.length && !ticketOffset;
  el("backTickets").disabled = !ticketOffset;
  el("moreTickets").disabled = !data.tickets_more;
  el("moreTickets").parentElement.hidden = !ticketOffset && !data.tickets_more;
  el("ticketList").innerHTML = tickets
    .map((r, i) => {
      const control = r.pending
        ? "<b>Waiting for device</b>"
        : r.can_queue
          ? '<button data-close-ticket="' + i + '">Close ticket</button>'
          : "<small>Waiting for a fresh scan</small>";
      return (
        '<div class="line"><div><b>' +
        esc(r.ref) +
        "</b> · " +
        esc(r.device) +
        " · " +
        esc(fields[r.family]) +
        "<p>Last signal " +
        esc(clock(r.last_event)) +
        "</p></div>" +
        control +
        "</div>"
      );
    })
    .join("");
  reviews = data.reviews;
  el("reviews").hidden = !reviews.length && !reviewOffset;
  el("reviewNote").textContent = data.demo
    ? "Simulation only · no device action"
    : "Decisions expire at the time shown";
  el("backReviews").disabled = !reviewOffset;
  el("moreReviews").disabled = !data.review_more;
  el("backReviews").parentElement.hidden = !reviewOffset && !data.review_more;
  el("approvals").innerHTML = reviews
    .map((r, i) => {
      const actions = r.choice
        ? "<b>" +
          (r.choice === "approve"
            ? "Approval recorded · awaiting device receipt"
            : "Rejection recorded · awaiting device receipt") +
          "</b>"
        : '<button data-vote="reject" data-row="' +
          i +
          '">Reject</button> <button class="primary" data-vote="approve" data-row="' +
          i +
          '">Approve once</button>';
      return (
        '<div class="line"><div><b>' +
        esc(r.device) +
        "</b> · " +
        esc(r.episode) +
        "<p>CPU " +
        r.cpu +
        "% · Memory " +
        r.ram +
        "% · " +
        r.free +
        " GiB free</p><small>Expires " +
        esc(clock(r.expires)) +
        "</small></div><div>" +
        actions +
        "</div></div>"
      );
    })
    .join("");
  el("history").hidden = !device;
  el("history").innerHTML =
    '<div class="between"><h2>Device history</h2><button data-id="">Clear filter</button></div>' +
    data.events
      .map(
        (e) =>
          '<div class="line"><span>' +
          esc(fields[e.family]) +
          " · " +
          esc(e.event) +
          "</span><small>" +
          esc(clock(e.at)) +
          "</small></div>",
      )
      .join("");
}
async function reload(ack, vote, batch, closeTicket) {
  if (busy) return;
  busy = true;
  try {
    if (batch || closeTicket || vote || ack) el("notice").hidden = true;
    if (batch) {
      const saved = await api("/v1/groups/ack", batch);
      el("notice").textContent =
        "Acknowledged " +
        saved.acknowledged +
        " open cases. Each device history was updated.";
      el("notice").hidden = false;
    }
    if (closeTicket) {
      await api("/v1/tickets/close", closeTicket);
      el("notice").textContent =
        "Closure requested for " +
        closeTicket.ref +
        ". Check the device history for confirmation.";
      el("notice").hidden = false;
    }
    if (ack) await api("/v1/ack", ack);
    if (vote) await api("/v1/decision", vote);
    const q = new URLSearchParams({
      device,
      mode,
      offset,
      parent: cluster,
      review_offset: reviewOffset,
      ticket_offset: ticketOffset,
    });
    render(await api("/v1/overview?" + q));
    el("error").hidden = true;
  } catch (e) {
    el("error").textContent = e.message;
    el("error").hidden = false;
  } finally {
    busy = false;
  }
}
function reset() {
  if (busy) return;
  cluster = "";
  reviewOffset = 0;
  ticketOffset = 0;
  mode = el("mode").value;
  device = el("device").value.trim();
  offset = 0;
  reload();
}
el("search").onsubmit = (e) => {
  e.preventDefault();
  reset();
};
el("mode").onchange = reset;
el("backGroup").onclick = reset;
el("backTickets").onclick = () => {
  if (!busy) {
    ticketOffset = Math.max(0, ticketOffset - 50);
    reload();
  }
};
el("moreTickets").onclick = () => {
  if (!busy) {
    ticketOffset += 50;
    reload();
  }
};
el("backReviews").onclick = () => {
  if (!busy) {
    reviewOffset = Math.max(0, reviewOffset - 50);
    reload();
  }
};
el("moreReviews").onclick = () => {
  if (!busy) {
    reviewOffset += 50;
    reload();
  }
};
el("refresh").onclick = () => reload();
el("next").onclick = () => {
  if (!busy) {
    offset += 50;
    reload();
  }
};
el("prev").onclick = () => {
  if (!busy) {
    offset = Math.max(0, offset - 50);
    reload();
  }
};
document.addEventListener("click", (e) => {
  const d = e.target.dataset;
  if (busy || !d) return;
  if (d.bulk) {
    if (
      window.confirm(
        "Acknowledge all " +
          d.count +
          " open cases for " +
          d.label +
          " in " +
          d.bulk +
          "? This records a history entry on each PC and leaves the tickets open.",
      )
    ) {
      reload(null, null, {
        parent: d.bulk,
        snapshot: d.snapshot,
        confirmed: true,
      });
    }
    return;
  }
  if (d.closeTicket !== undefined) {
    const r = tickets[Number(d.closeTicket)];
    if (!r || r.pending || !r.can_queue) return;
    if (
      window.confirm(
        "Close " +
          r.ref +
          " for " +
          r.device +
          " after IT review? The device will verify that the event is still quiet.",
      )
    ) {
      const { device, family, episode, revision, last_event, ref } = r;
      reload(null, null, null, {
        device,
        family,
        episode,
        revision,
        last_event,
        ref,
        confirmed: true,
      });
    }
    return;
  }
  if (d.cluster) {
    cluster = d.cluster;
    offset = 0;
    reload();
  }
  if (d.vote) {
    const r = reviews[Number(d.row)];
    if (!r || r.choice) return;
    if (
      !window.confirm(
        (d.vote === "approve"
          ? "Approve one WSearch start for "
          : "Reject the WSearch request for ") +
          r.device +
          " (" +
          r.episode +
          ")?",
      )
    )
      return;
    reload(null, {
      action: "start_search",
      decision: d.vote,
      device: r.device,
      episode: r.episode,
      expires: r.expires,
      request_id: r.request_id,
    });
  }
  if (d.ack)
    reload({ device: d.ack, family: d.family, revision: Number(d.rev) });
  if (d.id !== undefined) {
    el("device").value = d.id;
    reset();
  }
});
reload();
setInterval(() => {
  if (!document.hidden) reload();
}, 15000);
