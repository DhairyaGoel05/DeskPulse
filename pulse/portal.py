"""Role-checked employee intake and local IT workflow. No route to the executor."""

import os
import re
import threading
import time
from collections import defaultdict, deque
from typing import Literal
from urllib.parse import urlsplit
from fastapi import APIRouter, Request
from pydantic import Field, BaseModel, ConfigDict
from . import support
from .intake import TEAMS, SERVICES, CATEGORIES, assistant, clean, ranked
from .delivery import Gateway, deliver
from .store import now


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Ask(Strict):
    description: str = Field(min_length=4, max_length=1200)
    follow: Literal["", "yes", "no"] = ""
    previous: str = Field(default="", max_length=20)


class Write(Strict):
    nonce: str = Field(pattern="^[a-f0-9]{32}$")


class Ticket(Write):
    description: str = Field(min_length=4, max_length=1200)
    kind: Literal["incident", "service", "callback"] = "incident"
    origin: Literal["direct", "assistant", "contact", "catalog"] = "direct"
    service: Literal["", "access", "software", "hardware", "account", "general"] = ""
    window: Literal["Next available", "Morning", "Afternoon"] = "Next available"
    impact: Literal["blocked", "limited", "minor"] = "limited"
    attach: bool = False
    external: bool = False


class Edit(Write):
    revision: int = Field(ge=1)
    action: Literal[
        "comment",
        "reopen",
        "confirm",
        "rate",
        "reply",
        "assign",
        "note",
        "resolve",
        "escalate",
        "wait",
        "approve",
        "deny",
    ]
    text: str = Field(max_length=1200, default="")
    rating: int | None = Field(default=None, ge=1, le=5)
    team: str = Field(default="", max_length=70)


class Mark(Strict):
    seq: int = Field(ge=1)


def contacts():
    result = {}
    for key, pattern in [
        ("phone", r"\+?[\d ()-]{5,28}"),
        ("email", r"[\w.+\-]{1,64}@[\w.-]{1,170}\.[A-Za-z]{2,20}"),
    ]:
        v = os.getenv("DESKPULSE_HELP_" + key.upper(), "")
        if v and re.fullmatch(pattern, v, re.ASCII):
            result[key] = v
    v = os.getenv("DESKPULSE_HELP_PORTAL", "")
    try:
        x = urlsplit(v)
        if (
            x.scheme == "https"
            and x.hostname
            and not (x.username or x.password or x.query or x.fragment)
            and re.fullmatch(r"https://[A-Za-z0-9_.:/~-]{1,320}", v)
        ):
            result["portal"] = v
    except ValueError:
        pass
    return result


class ServiceGateway(Gateway):
    mode = "support"


class DeskWorker:
    """A slow HTTPS endpoint cannot block device collection or the SLA sweep."""

    def __init__(self, store, external):
        self.store = store
        self.gateway = ServiceGateway() if external else None
        self.stop = threading.Event()
        self.deadline_error = ""
        self.delivery_error = ""
        self.threads = []

    @property
    def fault(self):
        return " · ".join(
            msg for msg in (self.deadline_error, self.delivery_error) if msg
        )

    def start(self):
        for name, func in [
            ("support-deadlines", self.deadlines),
            ("request-delivery", self.delivery),
        ]:
            if name == "request-delivery" and not self.gateway:
                continue
            thread = threading.Thread(target=func, name=name, daemon=True)
            self.threads.append(thread)
            thread.start()

    def close(self):
        self.stop.set()
        for th in self.threads:
            th.join(timeout=12)

    def deadlines(self):
        while not self.stop.is_set():
            try:
                support.sweep(self.store, now())
                self.deadline_error = ""
            except Exception as e:
                self.deadline_error = "Deadline worker: " + type(e).__name__
            self.stop.wait(15)

    def delivery(self):
        while not self.stop.is_set():
            try:
                with self.store.db() as db:
                    deliver(db, self.gateway, now(), limit=1)
                self.delivery_error = ""
            except Exception as e:
                self.delivery_error = "Support outbox: " + type(e).__name__
            self.stop.wait(3)


def endpoints(ops, worker, desk):
    store = ops.store
    graph = assistant(ops.advisor)
    routes = APIRouter(prefix="/api/support")
    calls = defaultdict(deque)
    limiter = threading.Lock()

    def employee(req):
        user = req.state.owner
        if user is None:
            raise PermissionError()
        return user

    @routes.get("/home")
    def home(req: Request):
        user = req.state.owner
        t = now()
        return dict(
            role="it" if user is None else "employee",
            now=t,
            tickets=support.listing(store, user, t),
            device=support.device(store, user, t),
            monitor=worker.watching if user in (support.OWNER, None) else False,
            contact={} if store.showcase else contacts(),
            showcase=store.showcase,
            teams=TEAMS if user is None else [],
            services=SERVICES,
            categories=CATEGORIES,
            model=ops.advisor.enabled,
            dispatch=bool(desk.gateway),
            windows=os.name == "nt" and not store.showcase,
            worker_error=desk.fault if user is None else "",
        )

    @routes.post("/ask")
    def ask(req: Request, p: Ask):
        user = employee(req)
        desc = clean(p.description, 4)
        with limiter:
            queue = calls[user]
            while queue and queue[0] < time.monotonic() - 60:
                queue.popleft()
            if len(queue) >= 12:
                raise ValueError(
                    "Advice limit reached. You can still contact IT directly."
                )
            queue.append(time.monotonic())
        result = graph.invoke(
            {"text": desc, "follow": p.follow, "previous": p.previous}
        )
        return result["response"]

    @routes.post("/match")
    def match(req: Request, p: Ask):
        user = employee(req)
        cats = ranked(clean(p.description, 4))
        return [
            v
            for v in support.listing(store, user, now())
            if v["category"] in cats and v["status"] in support.ACTIVE
        ][:4]

    @routes.post("/tickets")
    def create(req: Request, p: Ticket):
        return support.create(store, employee(req), p, now(), bool(desk.gateway))

    @routes.get("/tickets/{ref}")
    def ticket(req: Request, ref: str):
        return support.describe(store, req.state.owner, ref, now())

    @routes.post("/tickets/{ref}")
    def change(req: Request, ref: str, p: Edit):
        user = req.state.owner
        support.change(store, user, ref, p, now())
        return support.describe(store, user, ref, now())

    @routes.post("/tickets/{ref}/seen")
    def seen(req: Request, ref: str, p: Mark):
        support.read_mark(store, employee(req), ref, p.seq)
        return {"saved": True}

    return routes
