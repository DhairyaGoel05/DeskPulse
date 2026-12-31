"""End-to-end validation on loopback only. All credentials and data are temporary.
Optional TEST_DATABASE_URL must point to a local throwaway PostgreSQL test database.
"""

import argparse
import asyncio
import json
import os
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from pulse.hub import Database, app_for, digest


@contextmanager
def isolated():
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        with TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "bench.db")
            try:
                yield db
            finally:
                db.close()
        return
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    opts = conninfo_to_dict(dsn)
    if opts.get("host") != "127.0.0.1" or "hostaddr" in opts or "service" in opts:
        raise ValueError("Use a disposable local test database.")
    name = "synthetic_" + secrets.token_hex(10)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA " + name)
        try:
            db = Database(None, make_conninfo(dsn, options="-c search_path=" + name))
            try:
                yield db
            finally:
                db.close()
        finally:
            conn.execute("DROP SCHEMA " + name + " CASCADE")


def seed(db, n):
    keys = [secrets.token_hex(32) for _ in range(n)]
    records = [(f"LAB-{i:06d}", digest(key)) for i, key in enumerate(keys)]
    with db.tx(True) as q:
        for i in range(0, n, 500):
            batch = records[i : i + 500]
            q(
                "INSERT INTO fleet_devices(device,digest) VALUES "
                + ",".join("(?,?)" for _ in batch),
                tuple(v for row in batch for v in row),
            )
    return keys


async def verify(url, admin, keys, concurrency):
    latencies = []
    ids = iter(enumerate(keys))
    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=40) as web:

        async def writer():
            for i, key in ids:
                alerts = []
                if i % 100 == 0:
                    alerts = [
                        dict(
                            family="crash",
                            severity="P3",
                            episode=f"DP-{i:014X}",
                            components=["Editor.exe"],
                        )
                    ]
                elif i % 1000 == 1:
                    alerts = [
                        dict(family="space", severity="P2", episode=f"DP-{i:014X}")
                    ]
                p = dict(
                    device=f"LAB-{i:06d}",
                    seq=1,
                    observed=int(time.time()),
                    partial=False,
                    cpu=20.0,
                    ram=45.0,
                    free=4.0 if i % 1000 == 1 else 80.0,
                    alerts=alerts,
                )
                start = time.monotonic()
                r = await web.post(
                    "/v1/reports", headers={"Authorization": "Bearer " + key}, json=p
                )
                r.raise_for_status()
                assert r.json() == {"result": "accepted", "seq": 1}
                latencies.append(time.monotonic() - start)
                if len(latencies) % 10000 == 0:
                    print("Persisted", len(latencies), flush=True)

        start = time.monotonic()
        await asyncio.gather(*(writer() for _ in range(concurrency)))
        seconds = time.monotonic() - start
        response = await web.get(
            "/v1/overview", headers={"Authorization": "Bearer " + admin}
        )
        response.raise_for_status()
        info = response.json()
        n = len(keys)
        expected = len(range(0, n, 100)) + len(range(1, n, 1000))
        assert (
            info["enrolled"] == len(latencies) == n
            and info["pending"] == 0
            and info["active"] == expected
        )
        crashes = len(range(0, n, 100))
        assert info["queue_count"] == expected - crashes + 1
        acknowledged = 0
        if crashes > 1:
            group = (
                next(r for r in info["rows"] if r["family"] == "crash")
                if info["urgent"] < 50
                else (
                    await web.get(
                        "/v1/overview?offset=" + str(info["urgent"]),
                        headers={"Authorization": "Bearer " + admin},
                    )
                ).json()["rows"][0]
            )
            assert group["members"] == crashes and group["component"] == "Editor.exe"
            members = set()
            for offset in range(0, crashes, 50):
                page = await web.get(
                    "/v1/overview",
                    params={"offset": offset, "parent": group["parent"]},
                    headers={"Authorization": "Bearer " + admin},
                )
                members.update(r["device"] for r in page.json()["rows"])
            assert members == {f"LAB-{i:06d}" for i in range(0, n, 100)}
            batch = await web.post(
                "/v1/groups/ack",
                headers={"Authorization": "Bearer " + admin},
                json={
                    "parent": group["parent"],
                    "snapshot": group["snapshot"],
                    "confirmed": True,
                },
            )
            batch.raise_for_status()
            acknowledged = batch.json()["acknowledged"]
            assert acknowledged == crashes
        return dict(
            acknowledged=acknowledged,
            devices=n,
            queue_count=info["queue_count"],
            crash_members=crashes,
            accepted=len(latencies),
            active=info["active"],
            urgent=info["urgent"],
            concurrency=concurrency,
            seconds=round(seconds, 2),
            reports_per_second=round(n / seconds, 2),
            p95_ms=round(1000 * sorted(latencies)[int(0.95 * n)], 1),
        )


def run(n, concurrency):
    with isolated() as db, socket.socket() as sock:
        backend = "PostgreSQL" if db.pool else "SQLite"
        keys = seed(db, n)
        admin = secrets.token_hex(32)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app_for(db, admin, demo=True),
                host="127.0.0.1",
                port=port,
                access_log=False,
                log_level="error",
                proxy_headers=False,
            )
        )
        runner = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        runner.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("Test server did not start")
            result = asyncio.run(
                verify(f"http://127.0.0.1:{port}", admin, keys, concurrency)
            )
            with db.tx() as q:
                history = {
                    r["device"]
                    for r in q(
                        "SELECT device FROM fleet_events WHERE event LIKE ?",
                        ("Acknowledged via %",),
                    )
                }
                assert history == (
                    {f"LAB-{i:06d}" for i in range(0, n, 100)}
                    if result["acknowledged"]
                    else set()
                )
                result["ack_history"] = len(history)
            return dict(
                scope="Single local HTTP process, synthetic device identities, one report each. Enrollment and setup excluded.",
                backend=backend,
                **result,
            )
        finally:
            server.should_exit = True
            runner.join(timeout=45)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--devices", type=int, default=100)
    p.add_argument("--concurrency", type=int, default=12)
    args = p.parse_args()
    if not 1 <= args.devices <= 60000 or not 1 <= args.concurrency <= 32:
        p.error("Use 1 to 60000 synthetic devices and 1 to 32 concurrent clients.")
    print(json.dumps(run(args.devices, args.concurrency), indent=2))
