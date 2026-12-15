from assistant.alerts import Alert


def test_expr_and_key_from_payload():
    a = Alert.model_validate({
        "status": "firing",
        "labels": {"alertname": "SaveAaharAPIHighErrorRate", "namespace": "saveaahar", "severity": "critical"},
        "startsAt": "2026-12-14T10:00:00Z",
        "fingerprint": "abc",
        "generatorURL": "http://prom/graph?g0.expr=sum%28rate%28x%5B2m%5D%29%29+%3E+0.2&g0.tab=1",
    })
    assert a.expr == "sum(rate(x[2m])) > 0.2"
    assert a.key.startswith("abc@2026-12-14T10:00:00")
    assert a.severity == "critical"
