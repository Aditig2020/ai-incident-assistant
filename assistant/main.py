"""HTTP service: Alertmanager webhook in, explanation out to Telegram and an incidents page."""

from __future__ import annotations

import asyncio
import html
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Response
from fastapi.responses import HTMLResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

from . import telegram
from .alerts import Alert, Webhook
from .analyst import Analyst
from .config import Settings
from .context import Collector
from .store import Store

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format='{"level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}')
log = logging.getLogger("assistant")

ALERTS = Counter("assistant_alerts_received_total", "Alerts received from Alertmanager", ["status"])
ANALYSES = Counter("assistant_analyses_total", "Explanations produced", ["source"])
ANALYSIS_SECONDS = Histogram("assistant_analysis_seconds", "Time to explain one alert", buckets=(1, 2, 5, 10, 20, 40, 60, 90, 120))
TELEGRAM = Counter("assistant_telegram_messages_total", "Telegram messages", ["result"])


class Service:
    def __init__(self, settings: Settings, store: Store, http: httpx.AsyncClient, kube: httpx.AsyncClient | None):
        self.s = settings
        self.store = store
        self.http = http
        self.collector = Collector(settings, http, kube)
        self.analyst = Analyst(settings, http)
        self._sem = asyncio.Semaphore(2)  # a laptop model handles one or two at a time

    async def handle_firing(self, alert: Alert, incident_id: int) -> None:
        async with self._sem:
            evidence = (await self.collector.collect(alert)).render()
            with ANALYSIS_SECONDS.time():
                analysis = await self.analyst.explain(alert, evidence)
            ANALYSES.labels(analysis.source).inc()
            text = telegram.format_firing(alert.name, alert.severity, alert.namespace,
                                          alert.annotations.get("summary", ""), analysis.text, analysis.source)
            sent = await telegram.send(self.s, self.http, text)
            if self.s.telegram_enabled:
                TELEGRAM.labels("sent" if sent else "failed").inc()
            self.store.save_analysis(incident_id, analysis.text, analysis.source, analysis.model, evidence, sent)
            log.info("explained %s with %s in %.1fs", alert.name, analysis.source, analysis.seconds)

    async def handle_resolved(self, alert: Alert) -> None:
        row = self.store.resolve(alert.key, alert.endsAt.isoformat() if alert.endsAt else None)
        if not row:
            return
        minutes = None
        try:
            minutes = (datetime.fromisoformat(row["resolved_at"]) - datetime.fromisoformat(row["started_at"])).total_seconds() / 60
        except (TypeError, ValueError):
            pass
        sent = await telegram.send(self.s, self.http, telegram.format_resolved(alert.name, alert.namespace, minutes))
        if self.s.telegram_enabled:
            TELEGRAM.labels("sent" if sent else "failed").inc()


def create_app(service: Service | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if service is None:
            settings = Settings()
            http = httpx.AsyncClient()
            kube = Collector.kube_client()
            app.state.service = Service(settings, Store(os.path.join(settings.data_dir, "incidents.db")), http, kube)
            log.info("started: model=%s telegram=%s namespaces=%s", settings.ollama_model,
                     settings.telegram_enabled, settings.namespaces)
            yield
            await http.aclose()
            if kube:
                await kube.aclose()
        else:
            app.state.service = service
            yield

    app = FastAPI(title="AI incident assistant", lifespan=lifespan)

    def svc() -> Service:
        return app.state.service

    @app.get("/healthz")
    def healthz():
        svc().store.ping()
        return {"status": "ok"}

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/alertmanager")
    async def alertmanager(hook: Webhook, background: BackgroundTasks):
        """Answer Alertmanager at once; collecting evidence and asking the model run afterwards."""
        accepted = 0
        for alert in hook.alerts:
            ALERTS.labels(alert.status).inc()
            if alert.status == "firing":
                incident_id = svc().store.open_incident(
                    alert.key, alert.name, alert.severity, alert.namespace,
                    alert.annotations.get("summary", ""), alert.startsAt.isoformat() if alert.startsAt else None)
                if incident_id is None:
                    continue  # repeat notification for an incident we already explained
                background.add_task(svc().handle_firing, alert, incident_id)
                accepted += 1
            elif alert.status == "resolved":
                background.add_task(svc().handle_resolved, alert)
        return {"accepted": accepted}

    @app.get("/api/incidents")
    def incidents(limit: int = 50):
        return {"incidents": svc().store.list(min(max(limit, 1), 200))}

    @app.get("/api/incidents/{incident_id}")
    def incident(incident_id: int):
        row = svc().store.get(incident_id)
        if not row:
            raise HTTPException(404, "incident not found")
        return row

    @app.get("/", response_class=HTMLResponse)
    @app.get("/incidents", response_class=HTMLResponse)
    def page():
        return render_page(svc().store.list(50))

    return app


def render_page(rows: list[dict]) -> str:
    e = html.escape
    cards = []
    for r in rows:
        state = "firing" if r["status"] == "firing" else "resolved"
        analysis = r.get("analysis") or "Collecting evidence and asking the model…"
        by = {"llm": f"local model {r.get('model') or ''}", "rules": "rules (model unavailable)"}.get(r.get("analysis_source") or "", "")
        cards.append(f"""
<article class="{state}">
  <header><span class="badge">{e(state)}</span> <strong>{e(r['alertname'])}</strong>
    <span class="muted">{e(r['severity'])} · {e(r['namespace'] or '–')} · started {e(r.get('started_at') or '')}</span></header>
  <p>{e(r['summary'])}</p>
  <pre>{e(analysis)}</pre>
  <details><summary>Evidence the model saw{(' · explained by ' + e(by)) if by else ''}</summary><pre>{e(r.get('evidence') or '')}</pre></details>
</article>""")
    body = "".join(cards) or '<p class="muted">No incidents yet. Run make break in the platform repo to release a faulty version and watch it get rolled back.</p>'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="15">
<title>Incidents</title><style>
:root{{color-scheme:dark;font:15px/1.5 system-ui,sans-serif;background:#0b0d0c;color:#e8efe9}}
main{{max-width:900px;margin:0 auto;padding:24px}} h1{{margin:0 0 4px}} .muted{{color:#8a9a90;font-size:13px}}
article{{background:#141816;border:1px solid #26302b;border-left:4px solid #ff7b7b;border-radius:10px;padding:14px 16px;margin:14px 0}}
article.resolved{{border-left-color:#9ef0c0;opacity:.8}} .badge{{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:#ffcf70}}
article.resolved .badge{{color:#9ef0c0}} pre{{white-space:pre-wrap;background:#0b0d0c;border:1px solid #26302b;border-radius:8px;padding:10px;font-size:13px}}
summary{{cursor:pointer;color:#8a9a90}}
</style></head><body><main><h1>Incidents</h1>
<p class="muted">Alerts from Prometheus, explained from the cluster's own evidence by a local AI model,
or by built-in rules when no model is running. Refreshes every 15 seconds.</p>
{body}</main></body></html>"""


app = create_app()
