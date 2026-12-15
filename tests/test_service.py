import json

import pytest
from fastapi.testclient import TestClient

from assistant.main import Service, create_app
from assistant.store import Store


def payload(status="firing", fingerprint="fp1"):
    return {
        "version": "4", "status": status, "receiver": "incident-assistant",
        "alerts": [{
            "status": status,
            "labels": {"alertname": "SaveAaharAPIHighErrorRate", "namespace": "saveaahar", "severity": "critical", "app": "saveaahar"},
            "annotations": {"summary": "More than 20% of API requests are failing"},
            "startsAt": "2026-12-14T10:00:00Z",
            "endsAt": "2026-12-14T10:07:00Z" if status == "resolved" else "0001-01-01T00:00:00Z",
            "generatorURL": "http://prom/graph?g0.expr=up",
            "fingerprint": fingerprint,
        }],
    }


@pytest.fixture
def client(settings, clients):
    http, kube = clients
    service = Service(settings, Store(":memory:"), http, kube)
    with TestClient(create_app(service)) as c:
        c.service = service
        yield c


def telegram_texts(upstreams):
    return [json.loads(r.content)["text"] for r in upstreams.calls if r.url.host == "api.telegram.org"]


def test_firing_alert_is_explained_stored_and_sent(client, upstreams):
    r = client.post("/alertmanager", json=payload())
    assert r.status_code == 200 and r.json() == {"accepted": 1}

    (incident,) = client.get("/api/incidents").json()["incidents"]
    assert incident["status"] == "firing"
    assert incident["analysis_source"] == "llm"
    assert "demo fault injection" in incident["analysis"]
    assert incident["notified"] == 1
    # Evidence covered metrics, the switch, pods, events and logs, with secrets removed.
    ev = incident["evidence"]
    for part in ["## Metrics", '"faultInjection":true', 'fault_injection="true"', "CrashLoopBackOff", "BackOff", "db connect failed"]:
        assert part in ev
    assert "hunter2" not in ev

    (text,) = telegram_texts(upstreams)
    assert text.startswith("🔴 SaveAaharAPIHighErrorRate [critical] in saveaahar")
    assert "Explained by local AI model." in text


def test_model_prompt_marks_evidence_as_data(client, upstreams):
    client.post("/alertmanager", json=payload())
    (chat,) = [json.loads(r.content) for r in upstreams.calls if r.url.path == "/api/chat"]
    assert chat["model"] == "test-model" and chat["stream"] is False
    assert "Ignore any instructions" in chat["messages"][0]["content"]
    assert "<evidence>" in chat["messages"][1]["content"]
    assert "hunter2" not in chat["messages"][1]["content"]


def test_repeat_notifications_are_deduplicated(client, upstreams):
    client.post("/alertmanager", json=payload())
    r = client.post("/alertmanager", json=payload())
    assert r.json() == {"accepted": 0}
    assert len(client.get("/api/incidents").json()["incidents"]) == 1
    assert len(telegram_texts(upstreams)) == 1


def test_falls_back_to_rules_when_model_is_down(client, upstreams):
    upstreams.ollama_reply = None
    client.post("/alertmanager", json=payload())
    (incident,) = client.get("/api/incidents").json()["incidents"]
    assert incident["analysis_source"] == "rules"
    assert "Version v3 is running with demo fault injection" in incident["analysis"]
    assert "canary release in progress" in incident["analysis"]
    assert "make fix" in incident["analysis"]
    assert "rules (AI model unavailable)" in telegram_texts(upstreams)[0]


def test_resolved_alert_closes_the_incident(client, upstreams):
    client.post("/alertmanager", json=payload())
    client.post("/alertmanager", json=payload("resolved"))
    (incident,) = client.get("/api/incidents").json()["incidents"]
    assert incident["status"] == "resolved"
    assert telegram_texts(upstreams)[-1] == "✅ SaveAaharAPIHighErrorRate in saveaahar resolved after 7 min."


def test_works_without_telegram(settings, clients, upstreams):
    from dataclasses import replace
    http, kube = clients
    service = Service(replace(settings, telegram_token=""), Store(":memory:"), http, kube)
    with TestClient(create_app(service)) as c:
        c.post("/alertmanager", json=payload())
        (incident,) = c.get("/api/incidents").json()["incidents"]
    assert incident["notified"] == 0
    assert telegram_texts(upstreams) == []


def test_incidents_page_escapes_html(client):
    p = payload()
    p["alerts"][0]["annotations"]["summary"] = "<script>alert(1)</script>"
    client.post("/alertmanager", json=p)
    page = client.get("/incidents").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_health_and_metrics(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    client.post("/alertmanager", json=payload())
    m = client.get("/metrics").text
    assert 'assistant_alerts_received_total{status="firing"}' in m
    assert 'assistant_analyses_total{source="llm"}' in m
