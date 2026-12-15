"""Send a message with the Telegram Bot API."""

from __future__ import annotations

import logging

import httpx

from .config import Settings

log = logging.getLogger(__name__)
LIMIT = 4000  # Telegram allows 4096 characters per message


async def send(settings: Settings, http: httpx.AsyncClient, text: str) -> bool:
    if not settings.telegram_enabled:
        return False
    try:
        r = await http.post(
            f"https://api.telegram.org/bot{settings.telegram_token}/sendMessage",
            json={"chat_id": settings.telegram_chat_id, "text": text[:LIMIT], "disable_web_page_preview": True},
            timeout=15,
        )
        r.raise_for_status()
        return True
    except Exception as e:  # noqa: BLE001
        # Never log the URL: it contains the bot token.
        log.warning("telegram send failed: %s", type(e).__name__)
        return False


def format_firing(alert_name: str, severity: str, namespace: str, summary: str, analysis: str, source: str) -> str:
    icon = "🔴" if severity == "critical" else "🟠"
    by = "local AI model" if source == "llm" else "rules (AI model unavailable)"
    return (
        f"{icon} {alert_name} [{severity}]" + (f" in {namespace}" if namespace else "") + "\n"
        f"{summary}\n\n{analysis}\n\nExplained by {by}."
    )


def format_resolved(alert_name: str, namespace: str, minutes: float | None) -> str:
    took = f" after {minutes:.0f} min" if minutes is not None else ""
    return f"✅ {alert_name}" + (f" in {namespace}" if namespace else "") + f" resolved{took}."
