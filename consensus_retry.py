"""Persist provider embargoes and distinguish a checked empty source from an unfinished lookup."""
import re
import sqlite3
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

import requests

DATA_DIR = ContextVar("consensus_data", default=None)
HOSTS = {"factset": "markets.businessinsider.com", "spglobal": "stockanalysis.com", "yahoo": "finance.yahoo.com"}
FALLBACK_SECONDS = 3600


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds") if epoch else ""


class ProviderWait(requests.exceptions.RetryError):
    def __init__(self, host, until, basis):
        self.until, self.basis = until, basis
        super().__init__(f"{host} · {basis} · {utc(until)}")


def _store(data):
    return Path(data) / "consensus" / "_state" / "providers.sqlite3"


def gates(data):
    if data is None or not _store(data).is_file():
        return {}
    with sqlite3.connect(_store(data)) as db:
        try:
            return {host: (deadline, basis) for host, deadline, basis in db.execute("SELECT host, until, basis FROM embargo")}
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return {}
            raise


def embargo(data, host, until, basis):
    if data is None:
        return
    path = _store(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS embargo(host TEXT PRIMARY KEY, until REAL NOT NULL, basis TEXT NOT NULL)")
        db.execute("INSERT INTO embargo VALUES(?,?,?) ON CONFLICT(host) DO UPDATE SET until=excluded.until,"
                   "basis=excluded.basis WHERE excluded.until>embargo.until", (host, until, basis))


def states(raw):
    """Reconstruct pre-state-machine snapshots without requesting the provider again."""
    result = {k: dict(s) for k, s in raw.get("provider_states", {}).items()}
    stamp = raw.get("checked_epoch") or 0
    day = raw.get("checked") or ""
    for key, values in raw.get("sources", {}).items():
        result.setdefault(key, dict(status="ready" if values else "no_coverage", checked=day, checked_epoch=stamp))
    for key, message in raw.get("errors", {}).items():
        if key in raw.get("provider_states", {}):
            continue
        s = dict(checked=day, checked_epoch=stamp)
        if re.search(r"\b429\b|Retry-After", str(message), re.I):
            s.update(status="retry", retry_epoch=stamp + FALLBACK_SECONDS, basis="기존 요청 제한 기록 · 서버 시각 미기록")
        elif str(message).startswith(("404 ", "410 ")):
            s.update(status="no_coverage")
        else:
            s.update(status="error")
        result[key] = s
    return result


def inspect(raw, holds=None):
    items = states(raw)
    waiting = {}
    for key, value in items.items():
        if value.get("status") != "retry":
            continue
        host_gate = (holds or {}).get(HOSTS.get(key), (0, ""))
        deadline, basis = max((value.get("retry_epoch", 0), value.get("basis", "")), host_gate, key=lambda p: p[0])
        waiting[key] = {"at": utc(deadline), "epoch": deadline, "basis": basis}
    soonest = min((s["epoch"] for s in waiting.values()), default=0)
    status = raw.get("status", "pending")
    if status != "ready" and waiting:
        status = "retry"
    elif status == "error" and items and all(s["status"] in {"ready", "no_coverage"} for s in items.values()):
        status = "no_coverage"
    return dict(status=status, first_pass_complete=bool(raw.get("checked")), retry_sources=sorted(waiting),
                retry_at=utc(soonest), retry_epoch=soonest, provider_retries=waiting)


def next_attempt(raw, info):
    if info["retry_sources"]:
        # Revisit the unblocked providers on the ordinary daily cycle if a long embargo spans several days.
        daily = raw.get("checked_epoch", 0) + 86400
        transport = [s.get("checked_epoch", 0) + 3600 for s in states(raw).values() if s.get("status") == "error"]
        return min(info["retry_epoch"], daily, *transport)
    return raw.get("checked_epoch", 0) + (3600 if info["status"] == "error" else 86400)
