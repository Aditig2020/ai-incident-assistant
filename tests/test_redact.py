from assistant.redact import redact


def test_redacts_common_secrets():
    text = "\n".join([
        "dsn=postgres://saveaahar:hunter2@db:5432/saveaahar",
        "Authorization: Bearer abcdefghijklmnop",
        '{"password": "s3cret", "token":"xyz123"}',
        "bot 123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "key AKIAABCDEFGHIJKLMNOP",
    ])
    out = redact(text)
    for secret in ["hunter2", "abcdefghijklmnop", "s3cret", "xyz123", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "AKIAABCDEFGHIJKLMNOP"]:
        assert secret not in out
    assert "postgres://saveaahar:[REDACTED]@db" in out


def test_leaves_normal_text_alone():
    text = "GET /api/targets 503 in 12ms"
    assert redact(text) == text
