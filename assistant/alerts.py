"""Alertmanager webhook payload (version 4)."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, Field


class Alert(BaseModel):
    status: str
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: datetime | None = None
    endsAt: datetime | None = None
    generatorURL: str = ""
    fingerprint: str = ""

    @property
    def name(self) -> str:
        return self.labels.get("alertname", "UnknownAlert")

    @property
    def namespace(self) -> str:
        return self.labels.get("namespace", "")

    @property
    def severity(self) -> str:
        return self.labels.get("severity", "none")

    @property
    def expr(self) -> str:
        """The PromQL expression that fired, taken from the Prometheus link in the alert."""
        if not self.generatorURL:
            return ""
        values = parse_qs(urlparse(self.generatorURL).query).get("g0.expr", [])
        return values[0] if values else ""

    @property
    def key(self) -> str:
        """One incident per alert firing: fingerprint plus start time."""
        start = self.startsAt.isoformat() if self.startsAt else ""
        return f"{self.fingerprint or self.name}@{start}"


class Webhook(BaseModel):
    version: str = "4"
    status: str
    receiver: str = ""
    groupKey: str = ""
    alerts: list[Alert] = Field(default_factory=list)
