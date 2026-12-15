import asyncio
import dataclasses

from assistant.alerts import Alert
from assistant.analyst import Analyst
from assistant.config import Settings


def test_empty_model_url_uses_rules_without_network():
    settings = dataclasses.replace(Settings(), ollama_url="")
    analyst = Analyst(settings, http=None)  # the HTTP client must never be touched
    alert = Alert(status="firing",
                  labels={"alertname": "SaveAaharAPIHighErrorRate", "namespace": "saveaahar"},
                  annotations={"summary": "API errors are high"})
    out = asyncio.run(analyst.explain(alert, 'saveaahar_build_info{version="v3"} 1'))
    assert out.source == "rules"
    assert out.text
