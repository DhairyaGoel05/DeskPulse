"""Durable graph with a bounded AI plane, separate policy and a two-capability executor."""

import os
import sqlite3
import threading
import time
from dataclasses import asdict
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import telemetry, windows
from .catalog import KB, VERSION, article, extra
from .delivery import Gateway, LocalDesk, deliver
from .detection import (
    Sample,
    analyse,
    below_clear_threshold,
    continuous,
    safe_for_start,
)
from .reasoning import Advisor, explain
from .fleet_policy import REVIEW_WINDOW, FRESH
from .ticket_sync import aged_out
from .store import Store, compact, now, token


class Flow(TypedDict, total=False):
    cid: str
    dev: str
    mode: str
    scenario: str
    finding: dict
    health: dict
    model: dict
    latest: dict
    prior: dict
    signals: dict
    facts: dict
    tokens: int
    route: str
    reason: str
    capability: str
    version: str
    nonce: str
    expires: int
    approved: bool
    effect: str
    specialist: str
    assessment: str


class Operations:
    def __init__(
        self, root, enable_search=False, enable_index=False, send=False, ai=False
    ):
        self.store = Store(root)
        self.publisher = None
        self.allow_search = enable_search and os.name == "nt"
        self.allow_index = enable_index and os.name == "nt"
        self.search_deadline = time.monotonic() + 1800
        self.advisor = Advisor(ai)
        self.gateway = Gateway() if send else None
        self.lock = threading.RLock()
        self.check = sqlite3.connect(
            self.store.root / "checkpoints.db", check_same_thread=False
        )
        flow = StateGraph(Flow)
        for name in (
            "supervisor",
            "capacity",
            "reliability",
            "integrity",
            "planner",
            "guard",
            "approval",
            "executor",
            "verifier",
            "recover",
            "escalate",
        ):
            flow.add_node(name, getattr(self, name))
        flow.add_edge(START, "supervisor")
        flow.add_conditional_edges(
            "supervisor",
            lambda s: s["specialist"],
            {k: k for k in ("capacity", "reliability", "integrity")},
        )
        for branch in ("capacity", "reliability", "integrity"):
            flow.add_edge(branch, "planner")
        flow.add_edge("planner", "guard")
        for name, targets in [
            ("guard", ["approval", "executor", "escalate"]),
            ("approval", ["executor", "escalate"]),
            ("executor", ["verifier", "escalate"]),
            ("verifier", ["recover", "escalate"]),
        ]:
            flow.add_conditional_edges(
                name, lambda s: s["route"], {v: v for v in targets}
            )
        for name in ("recover", "escalate"):
            flow.add_edge(name, END)
        self.graph = flow.compile(checkpointer=SqliteSaver(self.check))
        self.reconcile()

    def close(self):
        if self.publisher:
            self.publisher.sender.close_notice()
        self.check.close()

    def cfg(self, cid):
        return {"configurable": {"thread_id": cid}, "recursion_limit": 14}

    def event(self, s, agent, msg, elapsed=0):
        self.store.event(s["cid"], agent, msg, elapsed)

    def supervisor(self, s):
        f = s["finding"]
        branch = (
            "capacity"
            if f["key"] in ("load", "space")
            else "integrity"
            if f["key"] in ("untrusted", "cache", "coverage", "storage")
            else "reliability"
        )
        self.event(
            s,
            "Supervisor",
            branch.title()
            + " investigation selected. "
            + f["priority"]
            + " • "
            + f["title"],
        )
        self.store.update(s["cid"], specialist=branch)
        return {"tokens": 0, "specialist": branch}

    def assess(self, s, interpret):
        result = self.diagnostics(s)
        if not result.get("facts"):
            return result
        verdict = interpret(result["facts"])
        result["assessment"] = verdict
        self.event(s, s["specialist"].title() + " agent", verdict)
        self.store.update(s["cid"], assessment=verdict)
        return result

    def capacity(self, s):
        def infer(f):
            if "disk_projection" in f and s["finding"]["key"] == "space":
                d = f["disk_projection"]
                if s["latest"]["free"] <= 10:
                    return "A current capacity limit takes precedence over the trend."
                if d.get("eta_h") is not None:
                    return "Forecast supported by bucket coverage and slope. Check for one-time downloads."
                return "Insufficient history. No projection can be defended."
            if f.get("workload_distance", {}).get("flag"):
                return "At least ten minutes of unusual CPU or RAM usage relative to the device baseline."
            return "A hard resource threshold was sustained. Check scheduled work."

        return self.assess(s, infer)

    def integrity(self, s):
        def infer(f):
            k = s["finding"]["key"]
            if k == "cache":
                return "Only an app-owned derived index is eligible for rebuilding."
            if k == "storage":
                return "Possible disk or file-system problem. A specific hardware cause remains unconfirmed."
            if k == "coverage":
                return "Monitoring is incomplete. Do not rely on absent counts."
            return "Unknown fields were excluded before inference. No free-text log instructions were kept."

        return self.assess(s, infer)

    def reliability(self, s):
        def infer(f):
            if s["finding"]["key"] == "search":
                config = f["search_configuration"]
                if config["mode"] != "Auto" or config["service"] != "Stopped":
                    raise ValueError("Service mismatch")
                return "Search is configured for automatic startup but twice observed stopped. Check maintenance intent."
            return "The event window shows recurrence. Check for a shared build or service dependency before remediation."

        return self.assess(s, infer)

    def diagnostics(self, s):
        t = time.perf_counter()
        try:
            facts, label, n = self.advisor.investigate(s)
            self.event(
                s,
                "Diagnostics",
                label + ". MCP reads: " + ", ".join(facts),
                1000 * (time.perf_counter() - t),
            )
            self.store.update(s["cid"], facts=facts, tokens=n)
            return {"facts": facts, "tokens": n}
        except Exception as e:
            self.event(
                s,
                "Diagnostics",
                "Evidence call unavailable (" + type(e).__name__ + "). No automation.",
            )
            return {"facts": {}, "reason": "Missing or invalid diagnostic result."}

    def planner(self, s):
        t = time.perf_counter()
        try:
            if not s["facts"]:
                raise ValueError("Insufficient facts")
            action, kb, ranked, n, label = self.advisor.plan(s)
            self.store.update(
                s["cid"],
                kb=kb,
                ranked=ranked["rank_articles"]["ranked"],
                tokens=s["tokens"] + n,
                proposal=action,
                facts={**s["facts"], **ranked.get("additional", {})},
                followup=ranked.get("followup", ""),
                plan_summary=label,
            )
            self.event(
                s,
                "Planner",
                label + ". " + kb["id"] + " • " + action,
                1000 * (time.perf_counter() - t),
            )
            return {
                "capability": action,
                "tokens": s["tokens"] + n,
                "reason": label if action == "review" and self.advisor.enabled else "",
            }
        except Exception as e:
            self.event(
                s, "Planner", "Abstained (" + type(e).__name__ + "). Review required."
            )
            return {
                "capability": "review",
                "reason": s.get("reason", "Runbook or model response unavailable."),
            }

    def fresh_approval(self, r):
        if not r.get("central_id"):
            return 0 <= now() - r["latest"]["t"] <= 300
        return bool(
            self.publisher
            and self.publisher.decision_handler
            and self.publisher.scope == r["central_scope"]
            and 0 <= now() - r["confirmed_at"] <= FRESH
        )

    def central_decision(self, decision):
        """Bind a typed vote to one live checkpoint. Never accept an instruction or a nonce over HTTP."""
        with self.lock:
            r = self.store.case(decision.episode)
            if (
                not self.publisher
                or not self.publisher.decision_handler
                or decision.device != self.publisher.sender.device
                or decision.request_id != r.get("central_id")
                or decision.expires != r["expires"]
                or now() >= r["expires"]
                or decision.action != "start_search"
                or r["kind"] != "search"
                or r["mode"] != "live"
                or r["dev"] != self.store.get("alias")
                or r["status"] != "approval"
                or not self.fresh_approval(r)
            ):
                raise ValueError("Stale or mismatched review.")
            self.store.event(
                r["cid"], "Fleet IT", "Central decision received: " + decision.decision
            )
            return self.decide(r["cid"], r["nonce"], decision.decision, central=True)

    def veto(self, s, preflight=False):
        r = self.store.case(s["cid"])
        if self.store.get("freeze") != "0":
            return "Global freeze is active"
        if (
            r["mode"] != s["mode"]
            or r["dev"] != s["dev"]
            or r["kind"] != s["finding"]["key"]
        ):
            return "Identity mismatch"
        if s["version"] != VERSION or r.get("kb") != article(r["kind"]):
            return "Policy or citation mismatch"
        if s["capability"] != KB[r["kind"]][2] or s["capability"] not in (
            "start_search",
            "build_index",
        ):
            return "Capability is outside the allowlist"
        if r["competing"]:
            return "Another condition requires review"
        other = self.store.rows(
            """SELECT i.status,i.kind,i.quiet,i.last_event FROM incidents i LEFT JOIN requests q ON q.monitor_id=i.cid
                 WHERE i.dev=? AND i.cid<>? AND (i.status IN ('analysis','executing','approval','review')
                  OR (i.status='quiet' AND i.kind IN ('storage','crash','services','power','untrusted')
                      AND q.status IN ('Open','In progress','Waiting')))""",
            s["dev"],
            s["cid"],
        )
        if any(
            not aged_out(row, r.get("confirmed_at", r["latest"]["t"]), now())
            for row in other
        ):
            return "A competing incident is active"
        if self.store.rows(
            "SELECT 1 FROM claims WHERE dev=? AND capability=? AND at>?",
            s["dev"],
            s["capability"],
            now() - 86400,
        ):
            return "24-hour attempt budget already used"
        if not self.fresh_approval(r):
            return "Evidence is stale or clock skewed"
        if now() >= r["expires"]:
            return "Approval window expired"
        if r["health"].get("unexpected_24h") is None:
            return "Power log unavailable"
        a = Sample(**r["latest"])
        if (
            a.gaps()
            or a.storage
            or a.scm
            or a.app >= 3
            or a.cpu >= 80
            or a.ram >= 85
            or a.free <= 10
        ):
            return "Resource or telemetry gate denied"
        if r["mode"] == "live" and r["dev"] != self.store.get("alias"):
            return "Device mismatch"
        if s["capability"] == "start_search":
            if not r["pair_ok"] or not safe_for_start(a):
                return "Two qualifying Search observations required"
            if r["mode"] == "live" and (
                not self.allow_search or time.monotonic() >= self.search_deadline
            ):
                return "Live service starts are disabled or the launch grant expired"
            if r["mode"] == "live":
                denial = windows.search_permission()
                if denial:
                    return denial
            if preflight and not s.get("approved"):
                return "Operator approval missing"
        elif r["mode"] == "live" and not self.allow_index:
            return "Live cache builds are disabled"
        if preflight and r["mode"] == "live":
            fresh, health = telemetry.capture()
            if (
                not 0 <= now() - fresh.t <= 45
                or fresh.gaps()
                or health.get("unexpected_24h") is None
                or health["unexpected_24h"] >= 2
            ):
                return "Fresh observation unavailable"
            if fresh.app and any(row["kind"] == "crash" for row in other):
                # A single new crash can reset the quiet period between approval and execution.
                self.store.observe_events(r["dev"], fresh, health)
                return "Fresh application crash requires review"
            if s["capability"] == "start_search" and not safe_for_start(fresh):
                return "Changed service state or resource pressure"
            if (
                fresh.cpu >= 80
                or fresh.ram >= 85
                or fresh.free <= 10
                or fresh.app >= 3
                or fresh.storage
                or fresh.scm
            ):
                return "Fresh headroom or event gate failed"
        return None

    def guard(self, s):
        if s.get("reason"):
            reason = s["reason"]
        elif s["capability"] == "review":
            reason = "Human review only for this condition"
        else:
            reason = self.veto(s)
        path = (
            "escalate"
            if reason
            else ("approval" if s["capability"] == "start_search" else "executor")
        )
        msg = reason or (
            "Awaiting one-time approval"
            if path == "approval"
            else "App-owned index only. Automatic repair permitted"
        )
        self.event(s, "Guardrails", msg)
        self.store.update(s["cid"], gate=msg)
        return {"route": path, "reason": reason or ""}

    def approval(self, s):
        # No side effects before interrupt. LangGraph re-enters the node on resume.
        x = interrupt(
            {
                "cid": s["cid"],
                "action": s["capability"],
                "dev": s["dev"],
                "expires": s["expires"],
            }
        )
        ok = (
            x.get("decision") == "approve"
            and x.get("nonce") == s["nonce"]
            and x.get("cid") == s["cid"]
            and now() < s["expires"]
            and self.store.get("freeze") == "0"
        )
        msg = (
            "Approval confirmed for one attempt"
            if ok
            else "Approval denied, frozen or expired"
        )
        self.event(s, "Operator", msg)
        self.store.update(s["cid"], gate=msg)
        return {
            "route": "executor" if ok else "escalate",
            "reason": msg,
            "approved": ok,
        }

    def index_path(self, s):
        if s["mode"] == "live":
            return self.store.root / "lookup.db"
        return self.store.root / ("fixture-" + s["cid"] + ".db")

    def missing_index(self):
        """The observation path must never create or initialize the repair target."""
        from contextlib import closing

        path = self.store.root / "lookup.db"
        if not path.exists():
            return True
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            return not bool(
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name='lookup_by_term'"
                ).fetchone()
            )

    def catalog(self, path, broken=False):
        from contextlib import closing

        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS directory(code TEXT PRIMARY KEY,term TEXT)"
            )
            db.execute("INSERT OR IGNORE INTO directory VALUES('KB-101','search')")
            if not broken:
                db.execute("INSERT OR IGNORE INTO directory VALUES('KB-202','space')")
            return not bool(
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name='lookup_by_term'"
                ).fetchone()
            )

    def executor(self, s):
        from contextlib import closing

        t = time.perf_counter()
        denied = self.veto(s, True)
        if denied:
            return {"route": "escalate", "reason": denied}
        if not self.store.reserve(s["cid"], s["capability"], VERSION):
            return {
                "route": "escalate",
                "reason": "Duplicate reservation, freeze or cooldown",
            }
        self.event(
            s, "Executor", "Committed unique attempt before performing the action."
        )
        if (
            self.store.get("freeze") != "0"
            or now() >= s["expires"]
            or not self.fresh_approval(self.store.case(s["cid"]))
        ):
            return {
                "route": "escalate",
                "reason": "Final freeze or expiry check denied",
            }
        if s["mode"] == "demo" or s["capability"] == "build_index":
            if s["scenario"] == "timeout":
                raise TimeoutError("Lab fault")
            path = self.index_path(s)
            if not self.catalog(path, s["scenario"] == "broken"):
                return {
                    "route": "escalate",
                    "reason": "Index already exists. Avoided a redundant write.",
                }
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE INDEX lookup_by_term ON directory(term)")
            result = (
                "Built the test index in a local SQLite fixture."
                if s["mode"] == "demo"
                else "Built DeskPulse's own diagnostic lookup index."
            )
            effect = "index"
        else:
            if (
                not self.allow_search
                or time.monotonic() >= self.search_deadline
                or not s.get("approved")
                or self.store.get("freeze") != "0"
            ):
                return {"route": "escalate", "reason": "Launch permission unavailable"}
            try:
                result = windows.SearchStart().start()
            except OSError as e:
                if (
                    isinstance(e, PermissionError)
                    or getattr(e, "winerror", None) == 5
                    or e.errno in (13,)
                ):
                    result = windows.START_DENIED
                else:
                    result = "Could not confirm the WSearch start. IT must check service permissions, state and dependencies. Do not retry."
            if result != "Start requested":
                return {"route": "escalate", "reason": result}
            effect = "search"
        self.event(s, "Executor", result, 1000 * (time.perf_counter() - t))
        return {"effect": effect, "route": "verifier"}

    def verifier(self, s):
        from contextlib import closing

        for i, key in enumerate(("search", "space"), 1):
            t = time.perf_counter()
            if s["effect"] == "search":
                ok = windows.SearchStart().verify()
                check = "Running + local index query"
            else:
                with closing(sqlite3.connect(self.index_path(s))) as db:
                    x = db.execute(
                        "SELECT code FROM directory INDEXED BY lookup_by_term WHERE term=?",
                        (key,),
                    ).fetchone()
                    ok = x == (KB[key][0],)
                check = "Indexed lookup of " + key
            self.event(
                s,
                "Verifier",
                f"Probe {i}/2 • {check} • " + ("passed" if ok else "failed"),
                1000 * (time.perf_counter() - t),
            )
            if not ok:
                return {
                    "route": "escalate",
                    "reason": f"Functional verification failed on probe {i}. No repeat.",
                }
        return {"route": "recover"}

    def recover(self, s):
        self.event(
            s, "Recovery", "Two probes passed. Watch for recurrence inside 24 hours."
        )
        self.store.update(s["cid"], "recovered", gate="Verified by two probes")
        return {}

    def escalate(self, s):
        self.store.escalate(s["cid"], s["reason"])
        return {}

    def flush(self):
        with self.lock, self.store.db() as db:
            desk = LocalDesk(self.store.root / "test-desk.db")
            try:
                deliver(db, desk, now(), limit=20)
                if self.gateway:
                    deliver(db, self.gateway, now())
            finally:
                desk.db.close()

    def invoke(self, cid, value):
        try:
            self.graph.invoke(value, config=self.cfg(cid), durability="sync")
            snap = self.graph.get_state(self.cfg(cid))
            if snap.interrupts:
                self.store.update(cid, "approval")
            elif self.store.case(cid)["status"] in (
                "analysis",
                "executing",
                "approval",
            ):
                self.store.escalate(
                    cid, "Unexpected graph termination. Inspect the attempt journal."
                )
        except Exception as e:
            self.store.escalate(
                cid,
                "Outcome unknown (" + type(e).__name__ + "). Do not retry the effect.",
            )
        r = self.store.case(cid)
        if r["scenario"] == "offline":
            with self.store.db() as db:
                db.execute(
                    "UPDATE outbox SET attempts=1,after_ts=?,last_error='SimulatedTimeout' WHERE case_id=? AND attempts=0",
                    (now() + 60, cid),
                )
        self.flush()

    def decide(self, cid, nonce, decision, *, central=False):
        with self.lock:
            r = self.store.case(cid)
            if (
                r["status"] != "approval"
                or nonce != r["nonce"]
                or (decision == "approve" and bool(r.get("central_id")) != central)
                or decision not in ("approve", "reject")
            ):
                raise ValueError("Invalid, stale or already used decision")
            self.invoke(
                cid, Command(resume=dict(cid=cid, nonce=nonce, decision=decision))
            )
            return self.store.detail(cid)

    def reconcile(self, startup=True):
        with self.lock:
            for r in self.store.rows(
                "SELECT cid,status,expires FROM incidents WHERE status IN ('approval','analysis','executing')"
            ):
                cid = r["cid"]
                if r["status"] == "approval" and now() >= r["expires"]:
                    self.store.escalate(
                        cid, "Approval expired. No action was performed."
                    )
                elif startup:
                    try:
                        paused = bool(self.graph.get_state(self.cfg(cid)).interrupts)
                    except Exception:
                        paused = False
                    if (
                        paused
                        and r["status"] in ("analysis", "approval")
                        and now() < r["expires"]
                    ):
                        self.store.update(cid, "approval")
                    else:
                        self.store.escalate(
                            cid,
                            "Interrupted operation. Inspect local evidence before considering a retry.",
                        )
            self.flush()

    def window(self, dev, mode, scenario, rows, health):
        with self.lock:
            rows = [telemetry.normalized(s) for s in rows]
            if not rows or not all(telemetry.valid(s) for s in rows):
                raise ValueError("Invalid telemetry")
            if any(b.t <= a.t for a, b in zip(rows, rows[1:])):
                raise ValueError("Replay or ordering error")
            findings, model = analyse(rows)
            findings.extend(extra(health))
            if mode == "live":
                self.store.observe_events(dev, rows[-1], health)
            existing = {
                r["kind"]: r
                for r in self.store.rows(
                    "SELECT cid,status,kind,quiet,priority FROM incidents WHERE dev=? AND status IN ('analysis','approval','executing','review')",
                    dev,
                )
            }
            active = {f.key for f in findings}
            for kind, r in existing.items():
                if r["status"] == "approval":
                    pending = self.store.case(r["cid"])
                    invalid = (
                        kind not in active
                        or len(active) > 1
                        or now() >= pending["expires"]
                    )
                    if pending.get("central_id"):
                        invalid |= (
                            not self.publisher
                            or not self.publisher.decision_handler
                            or pending["central_scope"] != self.publisher.scope
                            or not continuous(rows, 2)
                            or not all(safe_for_start(x) for x in rows[-2:])
                            or not 0 <= rows[-1].t - pending["confirmed_at"] <= FRESH
                            or health.get("unexpected_24h") is None
                            or self.store.get("freeze") != "0"
                            or not self.allow_search
                            or time.monotonic() >= self.search_deadline
                        )
                        if not invalid:
                            self.store.update(r["cid"], confirmed_at=rows[-1].t)
                    if invalid:
                        self.store.escalate(
                            r["cid"], "New evidence invalidated pending approval."
                        )
                if r["status"] != "review":
                    continue
                quiet = (
                    kind not in active
                    and not rows[-1].gaps()
                    and (
                        (kind == "power" and health.get("unexpected_24h") == 0)
                        or kind in ("cache", "untrusted")
                        or (
                            kind != "power"
                            and below_clear_threshold(kind, rows[-1], model)
                        )
                    )
                )
                self.store.mark_observation(r["cid"], rows[-1].t, quiet)
            ids = []
            for f in findings:
                if f.key in existing:
                    r = existing[f.key]
                    if f.priority < r["priority"]:
                        with self.store.db() as db:
                            db.execute(
                                "UPDATE incidents SET priority=? WHERE cid=?",
                                (f.priority, r["cid"]),
                            )
                        self.store.update(
                            r["cid"], finding=asdict(f), latest=asdict(rows[-1])
                        )
                        self.store.escalate(
                            r["cid"], "Priority raised. Update the existing case."
                        )
                    ids.append(r["cid"])
                    continue
                cid = "DP-" + token()[:14].upper()
                t = now()
                count = self.store.rows(
                    "SELECT COUNT(*) AS n FROM incidents WHERE dev=? AND kind=? AND opened>?",
                    dev,
                    f.key,
                    t - 86400,
                )[0]["n"]
                central = bool(
                    mode == "live"
                    and f.key == "search"
                    and self.publisher
                    and self.publisher.decision_handler
                )
                expires = t + (REVIEW_WINDOW if central else 300)
                state = {
                    "cid": cid,
                    "dev": dev,
                    "mode": mode,
                    "scenario": scenario,
                    "finding": asdict(f),
                    "health": health,
                    "model": model,
                    "latest": asdict(rows[-1]),
                    "prior": {"count": count},
                    "signals": {
                        "two_safe_stopped_search_readings": continuous(rows, 2)
                        and all(safe_for_start(x) for x in rows[-2:]),
                        "recent_reading": 0
                        <= t - rows[-1].t
                        <= (FRESH if central else 300),
                        "complete_reading": not rows[-1].gaps()
                        and health.get("unexpected_24h") is not None,
                        "other_finding": len(findings) > 1,
                        "derived_index_missing": health.get("index_missing") is True,
                    },
                    "version": VERSION,
                    "nonce": token(),
                    "expires": expires,
                }
                payload = {
                    k: v
                    for k, v in state.items()
                    if k not in ("cid", "dev", "mode", "scenario", "expires")
                }
                if central:
                    payload.update(
                        central_id=token(),
                        central_scope=self.publisher.scope,
                        confirmed_at=rows[-1].t,
                    )
                payload.update(
                    competing=len(findings) > 1,
                    pair_ok=state["signals"]["two_safe_stopped_search_readings"],
                    series=[[x.t, x.cpu, x.ram, x.free] for x in rows[-121:]],
                    engine="OpenAI" if self.advisor.enabled else "Local",
                )
                with self.store.db() as db:
                    db.execute(
                        """INSERT INTO incidents(cid,dev,mode,kind,scenario,status,opened,changed,expires,priority,payload)
                       VALUES (?,?,?,?,?,'analysis',?,?,?,?,?)""",
                        (
                            cid,
                            dev,
                            mode,
                            f.key,
                            scenario,
                            t,
                            t,
                            expires,
                            f.priority,
                            compact(payload),
                        ),
                    )
                    if f.key in ("crash", "services", "storage", "power"):
                        db.execute(
                            "UPDATE incidents SET last_event=? WHERE cid=?",
                            (rows[-1].t, cid),
                        )
                ids.append(cid)
                self.invoke(cid, state)
            self.flush()
            return {
                "device": dev,
                "cases": ids,
                "sample": asdict(rows[-1]),
                "model": model,
                "result": f"{len(ids)} case(s)"
                if ids
                else "No confirmed issue. No action taken.",
            }

    def demo(self, name):
        rows, h = telemetry.synth(name, now())
        return self.window("LAB-" + token()[:5].upper(), "demo", name, rows, h)

    def scan(self):
        with self.lock:
            dev = self.store.get("alias")
            s, h = telemetry.capture()
            history = self.store.history(dev)
            if history and history[-1]["t"] > s.t:
                self.store.correct_clock(dev, s.t)
                for r in self.store.rows(
                    "SELECT cid FROM incidents WHERE dev=? AND status='approval'", dev
                ):
                    self.store.escalate(
                        r["cid"],
                        "Clock correction invalidated pending approval. IT review required.",
                    )
                history = self.store.history(dev)
            old = [Sample(**r) for r in history if 0 <= s.t - r["t"] <= 7200]
            if old and s.t - old[-1].t < 45:
                raise ValueError("Wait 45 seconds between observations")
            h["index_missing"] = self.missing_index() if self.allow_index else False
            # An optional power channel failure is a coverage gap, never a healthy zero.
            if h.get("unexpected_24h") is None:
                from dataclasses import replace

                s = replace(s, partial=tuple(s.partial) + ("power",))
            self.store.record(dev, asdict(s))
            self.store.set("last_health", compact(h))
            result = self.window(dev, "live", "windows", old + [s], h)
            if self.publisher:
                try:
                    self.publisher.enqueue(s)
                except Exception as exc:
                    self.publisher.state = (
                        "Fleet buffer unavailable · " + type(exc).__name__
                    )
                    self.store.event("SYSTEM", "Fleet", self.publisher.state)
            return result

    def chat(self, cid, q):
        r = self.store.detail(cid)
        topic, answer = explain(r, q, self.advisor)
        with self.store.db() as db:
            db.execute(
                "INSERT INTO messages(cid,topic,answer,at) VALUES(?,?,?,?)",
                (cid, topic, answer, now()),
            )
            db.execute(
                "DELETE FROM messages WHERE cid=? AND n NOT IN (SELECT n FROM messages WHERE cid=? ORDER BY n DESC LIMIT 10)",
                (cid, cid),
            )
        return {"topic": topic, "answer": answer}
