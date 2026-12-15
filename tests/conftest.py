import json

import httpx
import pytest

from assistant.config import Settings


class FakeUpstreams:
    """One MockTransport that plays Prometheus, Ollama, Telegram, the SaveAahar API and the Kubernetes API."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.ollama_reply: str | None = (
            "Likely cause: Version v3 has demo fault injection on.\nEvidence:\n- 60% 503s on the canary\nNext steps:\n- make fix"
        )
        self.fault_injection = True
        self.telegram_ok = True

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        host, path = request.url.host, request.url.path
        if path == "/api/v1/query":
            return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": [
                {"metric": {"component": "api", "fault_injection": "true", "namespace": "saveaahar", "version": "v3"}, "value": [0, "1"]},
                {"metric": {"component": "api", "fault_injection": "false", "namespace": "saveaahar", "version": "v2"}, "value": [0, "1"]}]}})
        if path == "/api/chat":
            if self.ollama_reply is None:
                raise httpx.ConnectError("ollama down")
            return httpx.Response(200, json={"message": {"role": "assistant", "content": self.ollama_reply}})
        if host == "api.telegram.org":
            return httpx.Response(200 if self.telegram_ok else 401, json={"ok": self.telegram_ok})
        if path == "/version":
            return httpx.Response(200, json={"version": "v3", "pod": "saveaahar-api-7d9-abc", "faultInjection": self.fault_injection})
        if path.endswith("/pods"):
            return httpx.Response(200, json={"items": [
                {"metadata": {"name": "saveaahar-api-7d9-abc"}, "status": {"phase": "Running", "containerStatuses": [
                    {"ready": True, "restartCount": 0, "state": {"running": {}}}]}},
                {"metadata": {"name": "saveaahar-worker-xyz"}, "status": {"phase": "Running", "containerStatuses": [
                    {"ready": False, "restartCount": 3, "state": {"waiting": {"reason": "CrashLoopBackOff"}}}]}},
            ]})
        if path.endswith("/events"):
            return httpx.Response(200, json={"items": [
                {"type": "Warning", "reason": "BackOff", "message": "Back-off restarting failed container",
                 "lastTimestamp": "2026-12-14T10:00:00Z", "involvedObject": {"kind": "Pod", "name": "saveaahar-worker-xyz"}}]})
        if path.endswith("/log"):
            return httpx.Response(200, text="\n".join([
                json.dumps({"level": "INFO", "msg": "tick"}),
                json.dumps({"level": "ERROR", "msg": "db connect failed", "dsn": "postgres://saveaahar:hunter2@db:5432/saveaahar"}),
            ]))
        return httpx.Response(404)


@pytest.fixture
def upstreams():
    return FakeUpstreams()


@pytest.fixture
def clients(upstreams):
    transport = httpx.MockTransport(upstreams.handler)
    http = httpx.AsyncClient(transport=transport)
    kube = httpx.AsyncClient(transport=transport, base_url="https://kubernetes.default.svc")
    return http, kube


@pytest.fixture
def settings(tmp_path):
    return Settings(
        prometheus_url="http://prom:9090", ollama_url="http://ollama:11434", ollama_model="test-model",
        ollama_timeout=5, telegram_token="123456:" + "A" * 35, telegram_chat_id="42",
        data_dir=str(tmp_path), namespaces=["saveaahar"],
        extra_context_urls=["http://saveaahar-api.saveaahar.svc:8080/version"], log_lines=20,
    )
