"""Eight read-only MCP capabilities bound to ONE minimized evidence snapshot.
The same server is used via MCP in-process or as a synthetic stdio demonstration.
"""

import asyncio
import json
from datetime import timedelta

from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

from .catalog import KB, article, retrieve

READS = (
    "resource_snapshot",
    "event_window",
    "disk_projection",
    "workload_distance",
    "search_configuration",
    "past_outcomes",
    "rank_articles",
    "approved_article",
)


def server(s):
    app = FastMCP("DeskPulse evidence")
    row = s["latest"]

    @app.tool()
    def resource_snapshot() -> dict:
        """Current CPU and RAM percentages, system GiB and monitoring gaps."""
        return {k: row[k] for k in ("cpu", "ram", "free", "partial")}

    @app.tool()
    def event_window() -> dict:
        """Filtered application, service and storage counts over 15 min and shutdowns over 24 h."""
        return {
            **{k: row[k] for k in ("app", "scm", "storage")},
            "shutdowns_24h": s["health"].get("unexpected_24h"),
        }

    @app.tool()
    def disk_projection() -> dict:
        """Read the linear trend and quality checks."""
        return s["model"]["disk"]

    @app.tool()
    def workload_distance() -> dict:
        """Inspect the novelty model's support and scores."""
        return s["model"]["knn"]

    @app.tool()
    def search_configuration() -> dict:
        """Read startup type, state, and boot age of Windows Search."""
        return {k: row[k] for k in ("mode", "service", "uptime")}

    @app.tool()
    def past_outcomes() -> dict:
        """Number of recent cases in the same family on this device."""
        return s["prior"]

    @app.tool()
    def rank_articles() -> dict:
        """BM25 retrieval on the approved incident signature and operation terms."""
        return {
            "ranked": retrieve(s["finding"]["title"] + " " + KB[s["finding"]["key"]][4])
        }

    @app.tool()
    def approved_article() -> dict:
        """Return the reviewed runbook matching this symptom family."""
        return article(s["finding"]["key"])

    return app


async def _query(s, names):
    if len(names) > 5 or not set(names) <= set(READS):
        raise ValueError("Tool budget or scope")
    async with create_connected_server_and_client_session(
        server(s), read_timeout_seconds=timedelta(seconds=3)
    ) as client:
        available = {t.name for t in (await client.list_tools()).tools}
        if available != set(READS):
            raise ValueError("Unexpected tool manifest")
        out = {}
        for name in names:
            r = await client.call_tool(name, {})
            if r.isError:
                raise RuntimeError("Read failed")
            value = r.structuredContent
            if value is None:
                value = json.loads(r.content[0].text)
            if not isinstance(value, dict) or len(json.dumps(value)) > 2200:
                raise ValueError("Invalid tool result")
            out[name] = value
        return out


def ask(s, *names):
    return asyncio.run(asyncio.wait_for(_query(s, names), timeout=9))
