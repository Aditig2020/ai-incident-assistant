"""Gather evidence for an alert: metrics, pod health, recent warnings and logs.

Everything here is read-only. The assistant's ServiceAccount can only get and list
pods, pod logs and events in the namespaces it watches.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .alerts import Alert
from .config import Settings
from .redact import redact

log = logging.getLogger(__name__)

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
MAX_CONTEXT_CHARS = 7000
_INTERESTING = re.compile(r'(?i)("level":"(warn|error)"|\berror\b|\bfail|\bpanic|\btimed? ?out\b|\brefused\b|\b5\d\d\b)')

# Extra PromQL that helps explain each SaveAahar alert. {ns} is the alert's namespace.
_VERSIONS = 'max by (version, component, fault_injection) (saveaahar_build_info{{namespace="{ns}"}})'
_ROLLOUT = 'max by (name, phase) (rollout_info{{namespace="{ns}"}})'
_ERRORS_BY_ROUTE = ('sum by (route, status_code) (rate(saveaahar_http_request_duration_seconds_count'
                    '{{namespace="{ns}",status_code=~"5.."}}[5m]))')
_ERRORS_BY_VERSION = ('sum by (rollouts_pod_template_hash) (rate(saveaahar_http_request_duration_seconds_count'
                      '{{namespace="{ns}",status_code=~"5.."}}[5m])) / sum by (rollouts_pod_template_hash) '
                      '(rate(saveaahar_http_request_duration_seconds_count{{namespace="{ns}"}}[5m]))')
_API = [_VERSIONS, _ROLLOUT, _ERRORS_BY_ROUTE, _ERRORS_BY_VERSION]
RELATED_QUERIES: dict[str, list[str]] = {
    "SaveAaharAPIHighErrorRate": _API,
    "SaveAaharErrorBudgetFastBurn": _API,
    "SaveAaharErrorBudgetSlowBurn": _API,
    "SaveAaharAPISlow": [
        _VERSIONS,
        _ROLLOUT,
        'histogram_quantile(0.95, sum by (le, route) (rate(saveaahar_http_request_duration_seconds_bucket{{namespace="{ns}"}}[5m])))',
    ],
    "SaveAaharAPIDown": [
        _VERSIONS,
        'kube_pod_container_status_waiting_reason{{namespace="{ns}"}} > 0',
    ],
    "SaveAaharWorkerStalled": [
        'time() - saveaahar_worker_last_run_timestamp_seconds{{namespace="{ns}"}}',
        'sum by (step) (increase(saveaahar_worker_errors_total{{namespace="{ns}"}}[15m]))',
    ],
    "SaveAaharWorkerMissing": [
        'kube_deployment_status_replicas_available{{namespace="{ns}"}}',
    ],
    "SaveAaharNotificationsFailing": [
        'sum by (channel, result) (increase(saveaahar_notifications_sent_total{{namespace="{ns}"}}[30m]))',
    ],
    "SaveAaharFoodExpiringUnclaimed": [
        'sum by (from_status) (increase(saveaahar_listings_expired_total{{namespace="{ns}"}}[6h]))',
        'sum(increase(saveaahar_listings_claimed_total{{namespace="{ns}"}}[6h]))',
    ],
}


@dataclass
class Evidence:
    metrics: list[str] = field(default_factory=list)
    pods: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def render(self) -> str:
        parts = []
        for title, items in (
            ("Metrics", self.metrics), ("Pods", self.pods), ("Recent warning events", self.events),
            ("App settings", self.extra), ("Log lines", self.logs),
            ("Could not collect", self.errors),
        ):
            if items:
                parts.append(f"## {title}\n" + "\n".join(items))
        text = redact("\n\n".join(parts) or "No evidence could be collected.")
        if len(text) > MAX_CONTEXT_CHARS:
            text = text[:MAX_CONTEXT_CHARS] + "\n[truncated]"
        return text


class Collector:
    def __init__(self, settings: Settings, http: httpx.AsyncClient, kube: httpx.AsyncClient | None):
        self.s = settings
        self.http = http
        self.kube = kube

    @classmethod
    def kube_client(cls) -> httpx.AsyncClient | None:
        """In-cluster API client, or None when running outside Kubernetes."""
        token_file = SA_DIR / "token"
        if not token_file.exists():
            return None
        return httpx.AsyncClient(
            base_url="https://kubernetes.default.svc",
            headers={"Authorization": f"Bearer {token_file.read_text().strip()}"},
            verify=str(SA_DIR / "ca.crt"),
            timeout=10,
        )

    async def collect(self, alert: Alert) -> Evidence:
        ev = Evidence()
        ns = alert.namespace or (self.s.namespaces[0] if self.s.namespaces else "default")
        queries = ([alert.expr] if alert.expr else []) + [
            q.format(ns=ns) for q in RELATED_QUERIES.get(alert.name, [])
        ]
        for q in queries:
            await self._prom(q, ev)
        for url in self.s.extra_context_urls:
            await self._extra(url, ev)
        if self.kube is not None and ns in self.s.namespaces:
            await self._kube(ns, ev)
        elif self.kube is None:
            ev.errors.append("Kubernetes API not available (running outside the cluster)")
        return ev

    async def _prom(self, query: str, ev: Evidence) -> None:
        try:
            r = await self.http.get(f"{self.s.prometheus_url}/api/v1/query", params={"query": query}, timeout=10)
            r.raise_for_status()
            result = r.json()["data"]["result"]
        except Exception as e:  # noqa: BLE001 - evidence is best effort
            ev.errors.append(f"Prometheus query failed: {type(e).__name__}")
            return
        if not result:
            ev.metrics.append(f"{query}\n  -> no data")
            return
        lines = []
        for series in result[:8]:
            labels = {k: v for k, v in series.get("metric", {}).items() if k not in ("__name__", "prometheus", "job", "endpoint", "instance", "service", "container")}
            value = series.get("value", [None, "?"])[1]
            shown = "{" + ", ".join(f'{k}="{v}"' for k, v in sorted(labels.items())) + "}"
            lines.append(f"  {shown} = {_fmt(value)}")
        ev.metrics.append(f"{query}\n" + "\n".join(lines))

    async def _extra(self, url: str, ev: Evidence) -> None:
        try:
            r = await self.http.get(url, timeout=5)
            r.raise_for_status()
            ev.extra.append(f"{url}: {json.dumps(r.json(), separators=(',', ':'))[:500]}")
        except Exception as e:  # noqa: BLE001
            ev.errors.append(f"{url} unreachable: {type(e).__name__}")

    async def _kube(self, ns: str, ev: Evidence) -> None:
        assert self.kube is not None
        try:
            pods = (await self.kube.get(f"/api/v1/namespaces/{ns}/pods")).raise_for_status().json()["items"]
        except Exception as e:  # noqa: BLE001
            ev.errors.append(f"Listing pods failed: {type(e).__name__}")
            pods = []
        suspects = []
        for p in pods:
            name = p["metadata"]["name"]
            statuses = p.get("status", {}).get("containerStatuses", []) or []
            ready = all(c.get("ready") for c in statuses) if statuses else False
            restarts = sum(c.get("restartCount", 0) for c in statuses)
            waiting = [c["state"]["waiting"].get("reason", "") for c in statuses if "waiting" in c.get("state", {})]
            phase = p.get("status", {}).get("phase", "?")
            line = f"{name}: {phase}, ready={ready}, restarts={restarts}"
            if waiting:
                line += f", waiting={','.join(waiting)}"
            ev.pods.append(line)
            score = (0 if ready else 2) + (1 if restarts else 0)
            suspects.append((score, name, restarts))
        try:
            events = (await self.kube.get(f"/api/v1/namespaces/{ns}/events",
                                          params={"fieldSelector": "type=Warning"})).raise_for_status().json()["items"]
            events.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "", reverse=True)
            for e in events[:10]:
                obj = e.get("involvedObject", {})
                ev.events.append(f"{obj.get('kind')}/{obj.get('name')}: {e.get('reason')} - {e.get('message', '')[:200]}")
        except Exception as e:  # noqa: BLE001
            ev.errors.append(f"Listing events failed: {type(e).__name__}")
        # Logs from the pods most likely involved: not ready or restarted first.
        for _, name, restarts in sorted(suspects, reverse=True)[:5]:
            await self._logs(ns, name, ev, previous=False)
            if restarts:
                await self._logs(ns, name, ev, previous=True)

    async def _logs(self, ns: str, pod: str, ev: Evidence, previous: bool) -> None:
        assert self.kube is not None
        try:
            r = await self.kube.get(f"/api/v1/namespaces/{ns}/pods/{pod}/log",
                                    params={"tailLines": self.s.log_lines, "previous": str(previous).lower()})
            r.raise_for_status()
        except Exception:  # noqa: BLE001 - e.g. no previous container
            return
        lines = [ln for ln in r.text.splitlines() if ln.strip()]
        picked = [ln for ln in lines if _INTERESTING.search(ln)][-8:] or lines[-3:]
        tag = f"{pod}{' (previous container)' if previous else ''}"
        ev.logs.extend(f"[{tag}] {ln[:300]}" for ln in picked)


def _fmt(value: str) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{f:.4g}"
