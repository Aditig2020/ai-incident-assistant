"""Settings from environment variables. Secrets come from a Kubernetes Secret, never from Git."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _list(name: str, default: str = "") -> list[str]:
    return [p.strip() for p in os.getenv(name, default).split(",") if p.strip()]


@dataclass(frozen=True)
class Settings:
    prometheus_url: str = field(default_factory=lambda: os.getenv(
        "PROMETHEUS_URL", "http://kps-prometheus.monitoring.svc:9090"))
    ollama_url: str = field(default_factory=lambda: os.getenv(
        "OLLAMA_URL", "http://host.docker.internal:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "llama3.2:3b"))
    ollama_timeout: float = field(default_factory=lambda: float(os.getenv("OLLAMA_TIMEOUT", "90")))
    telegram_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))
    telegram_chat_id: str = field(default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", ""))
    data_dir: str = field(default_factory=lambda: os.getenv("DATA_DIR", "/data"))
    # Namespaces whose pods, logs and events the assistant may read (read-only RBAC).
    namespaces: list[str] = field(default_factory=lambda: _list("WATCH_NAMESPACES", "saveaahar"))
    # Extra read-only JSON endpoints worth showing the model, e.g. the break-it switch.
    extra_context_urls: list[str] = field(default_factory=lambda: _list(
        "EXTRA_CONTEXT_URLS", "http://saveaahar-api.saveaahar.svc:8080/version"))
    log_lines: int = field(default_factory=lambda: int(os.getenv("LOG_LINES", "60")))

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_token and self.telegram_chat_id)
