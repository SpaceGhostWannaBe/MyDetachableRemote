"""Admin panel back end: overview, network scans, TV health, log and reports."""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import re
import time
from pathlib import Path
from typing import Any

from . import APP_NAME, __version__, netscan
from .config import config_dir
from .drivers import TVError
from .manager import Manager
from .netscan import tcp_check

log = logging.getLogger(__name__)
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (\w+) ([\w.]+): (.*)$")


def _fmt_time(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "never"


class Admin:
    def __init__(self, manager: Manager, lan_url: str | None = None) -> None:
        self.manager = manager
        self.lan_url = lan_url
        self.started = time.time()
        self.scan_task: asyncio.Task | None = None
        self.progress: dict[str, Any] | None = None
        self.last_scan: dict[str, Any] | None = None
        self.last_error: str | None = None

    # ---------------------------------------------------------------- overview
    def log_path(self) -> Path:
        return config_dir() / "tvcommander.log"

    async def overview(self) -> dict[str, Any]:
        net = await asyncio.to_thread(netscan.network_info)
        gw_ms = None
        if net["gateway"]:
            for port in (53, 80, 443):
                gw_ms = await tcp_check(net["gateway"], port, 1.0)
                if gw_ms is not None:
                    break
        tvs = [tv.health() for tv in self.manager.sorted_tvs()]
        log_file = self.log_path()
        latest = self.latest_scan()
        return {
            "app": {"name": APP_NAME, "version": __version__, "python": platform.python_version(),
                    "os": platform.platform(terse=True), "started": self.started,
                    "uptime_s": round(time.time() - self.started), "data_dir": str(config_dir()),
                    "log_file": str(log_file),
                    "log_bytes": log_file.stat().st_size if log_file.exists() else 0,
                    "lan_url": self.lan_url},
            "network": {**net, "gateway_ms": round(gw_ms, 1) if gw_ms is not None else None},
            "tvs": {"total": len(tvs), "online": sum(1 for t in tvs if t["reachable"]),
                    "paired_connections": sum(1 for t in tvs for c in t["connections"] if c["paired"]),
                    "commands_ok": sum(t["commands"]["ok"] for t in tvs),
                    "commands_failed": sum(t["commands"]["failed"] for t in tvs)},
            "last_scan": self.scan_summary(latest) if latest else None,
            "scanning": self.scanning,
        }

    def tv_health(self) -> list[dict[str, Any]]:
        return [tv.health() for tv in self.manager.sorted_tvs()]

    # ---------------------------------------------------------------- network scans
    @property
    def scanning(self) -> bool:
        return self.scan_task is not None and not self.scan_task.done()

    def latest_scan(self) -> dict[str, Any] | None:
        if self.last_scan is None:
            scans = netscan.load_scans()
            self.last_scan = scans[0] if scans else None
        return self.last_scan

    @staticmethod
    def scan_summary(s: dict[str, Any]) -> dict[str, Any]:
        return {"id": s["id"], "started": s["started"], "duration_s": s["duration_s"], "network": s["network"],
                **s["summary"]}

    def history(self) -> list[dict[str, Any]]:
        return [self.scan_summary(s) for s in netscan.load_scans()]

    def known_tvs(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for tv in self.manager.tvs.values():
            entry = {"id": tv.id, "name": tv.label}
            if tv.rec.get("host"):
                out[tv.rec["host"]] = entry
            if tv.rec.get("mac"):
                out[tv.rec["mac"]] = entry
        return out

    def start_scan(self, network: str | None = None) -> None:
        if self.scanning:
            return

        def progress(phase: str, done: int, total: int) -> None:
            self.progress = {"phase": phase, "done": done, "total": total}
            self.manager.emit({"type": "netscan", "state": "running", **self.progress})

        async def run() -> None:
            self.last_error = None
            progress("Starting", 0, 0)
            try:
                result = await netscan.run_scan(self.manager.session, network, self.known_tvs(), progress,
                                                previous=self.latest_scan())
                await asyncio.to_thread(netscan.save_scan, result)
                self.last_scan = result
                self.manager.emit({"type": "netscan", "state": "done", "id": result["id"]})
            except Exception as err:  # noqa: BLE001
                self.last_error = str(err) if isinstance(err, (TVError, ValueError)) else f"Scan failed: {err!r}"
                log.warning("Network scan failed: %s", self.last_error)
                self.manager.emit({"type": "netscan", "state": "error", "error": self.last_error})
            finally:
                self.progress = None

        self.scan_task = asyncio.create_task(run())

    # ---------------------------------------------------------------- log
    def log_tail(self, lines: int = 400) -> list[dict[str, str]]:
        path = self.log_path()
        if not path.exists():
            return []
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 400_000))
            text = fh.read().decode("utf-8", errors="replace")
        out: list[dict[str, str]] = []
        for raw in text.splitlines():
            m = LOG_LINE.match(raw)
            if m:
                out.append({"time": m.group(1), "level": m.group(2), "source": m.group(3), "message": m.group(4)})
            elif out:  # continuation line (tracebacks, multi-line scan results)
                out[-1]["message"] += "\n" + raw
        return out[-max(1, min(lines, 2000)):]

    # ---------------------------------------------------------------- reports
    async def report(self) -> dict[str, Any]:
        overview = await self.overview()
        return {"generated": time.time(), "overview": overview, "tvs": self.tv_health(),
                "network_scan": self.latest_scan(),
                "recent_problems": [e for e in self.log_tail(1500) if e["level"] in ("WARNING", "ERROR")][-50:]}

    @staticmethod
    def report_text(r: dict[str, Any]) -> str:
        o, a, n = r["overview"], r["overview"]["app"], r["overview"]["network"]
        out = [f"{a['name']} report", "=" * 40, f"Generated: {_fmt_time(r['generated'])}", "",
               "APP", f"  Version {a['version']}, Python {a['python']}, {a['os']}",
               f"  Running since {_fmt_time(a['started'])}", f"  Data folder: {a['data_dir']}",
               f"  Phone/tablet access: {a['lan_url'] or 'off'}", "",
               "THIS PC'S NETWORK", f"  Computer name: {n['hostname']}"]
        for i in n["interfaces"]:
            out.append(f"  {i['name']}: {i['ip']}/{i['prefix']} (network {i['network']})")
        gw = n["gateway"] or "unknown"
        out.append(f"  Router: {gw}" + (f", answers in {n['gateway_ms']} ms" if n.get("gateway_ms") is not None else ""))
        out += ["", f"TVS ({o['tvs']['online']} of {o['tvs']['total']} online)"]
        for t in r["tvs"]:
            c = t["commands"]
            state = "online" if t["reachable"] else ("offline" if t["reachable"] is False else "unknown")
            out.append(f"  {t['name']} - {t['brand'] or ''} {t['model'] or ''} at {t['host']} (MAC {t['mac'] or 'unknown'})")
            out.append(f"    Status: {state}, power {t['power']}, last seen {_fmt_time(t['last_seen'])}, "
                       f"went offline {t['went_offline']}x this session")
            out.append(f"    Commands: {c['ok']} ok, {c['failed']} failed"
                       + (f", average {c['avg_ms']} ms" if c["avg_ms"] is not None else ""))
            if c["last_error"]:
                out.append(f"    Last error: {c['last_error']['message']} ({c['last_error']['what']}, "
                           f"{_fmt_time(c['last_error']['time'])})")
            for conn in t["connections"]:
                s = conn["stats"]
                out.append(f"    - {conn['label']}: {conn['status']}"
                           + (f" ({conn['error']})" if conn.get("error") else "")
                           + f", {s['ok']} ok / {s['failed']} failed")
        scan = r.get("network_scan")
        out.append("")
        if scan:
            sm = scan["summary"]
            out += [f"NETWORK SCAN of {scan['network']} ({_fmt_time(scan['started'])}, {scan['duration_s']} s)",
                    f"  {sm['devices']} devices, {sm['new']} new since the scan before, {sm['gone']} gone",
                    f"  Findings: {sm['high']} high, {sm['medium']} medium", ""]
            for h in scan["hosts"]:
                name = h.get("name") or h.get("hostname") or ""
                ports = ", ".join(f"{p} {h['port_names'].get(str(p), '')}".strip() for p in h["ports"]) or "none"
                out.append(f"  {h['ip']:<15} {h.get('mac') or '':<17}  {h['label']}" + (f" - {name}" if name else "")
                           + ("  [NEW]" if h.get("new") else ""))
                extra = [x for x in (h.get("manufacturer"), h.get("model")) if x]
                if extra:
                    out.append(f"  {'':<15} {'':<17}  {' '.join(extra)}")
                out.append(f"  {'':<15} {'':<17}  Open ports: {ports}")
            if scan.get("gone"):
                out += ["", "  Not seen this time:"]
                out += [f"    {g['ip']} {g.get('name') or g.get('label') or ''}" for g in scan["gone"]]
            out += ["", "SECURITY FINDINGS"]
            if not scan["findings"]:
                out.append("  None.")
            for f in scan["findings"]:
                out.append(f"  [{f['severity'].upper()}] {f['host']} {f.get('device') or ''}: {f['title']}")
                out.append(f"      {f['detail']}")
        else:
            out.append("NETWORK SCAN: none run yet")
        out += ["", "RECENT WARNINGS AND ERRORS FROM THE LOG"]
        if not r["recent_problems"]:
            out.append("  None.")
        for e in r["recent_problems"]:
            out.append(f"  {e['time']} {e['level']}: {e['message'].splitlines()[0]}")
        return "\n".join(out) + "\n"

    async def save_report(self) -> dict[str, str]:
        r = await self.report()
        folder = config_dir() / "reports"
        folder.mkdir(exist_ok=True)
        stem = "report-" + time.strftime("%Y%m%d-%H%M%S")
        txt, js = folder / f"{stem}.txt", folder / f"{stem}.json"
        txt.write_text(self.report_text(r), encoding="utf-8")
        js.write_text(json.dumps(r, indent=1), encoding="utf-8")
        log.info("Saved admin report to %s", txt)
        return {"folder": str(folder), "text": str(txt), "json": str(js)}
