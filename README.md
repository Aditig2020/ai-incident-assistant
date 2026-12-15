# AI incident assistant

When an alert fires, this service gathers the evidence and explains in plain language what is wrong,
the likely cause and the first thing to try. It runs inside the cluster, next to
[SaveAahar](https://github.com/Aditig2020/saveaahar), on the
[k8s-gitops-platform](https://github.com/Aditig2020/k8s-gitops-platform).

```mermaid
sequenceDiagram
  participant AM as Alertmanager
  participant AI as Assistant
  participant P as Prometheus
  participant K as Kubernetes API
  participant M as Local model (Ollama)
  participant T as Telegram
  AM->>AI: alert (app=saveaahar)
  AI->>P: running versions, rollout state, errors by route, worker health
  AI->>K: recent pod events and restarts
  AI->>AI: redact anything that looks like a secret
  AI->>M: alert + evidence
  M-->>AI: explanation (or built-in rules if no model)
  AI->>T: short message with the explanation
```

**Example.** A release with a fault reaches the canary step. The assistant reports that version v3 is
running with demo fault injection on, that the canary analysis failed and Argo Rollouts aborted it, that
the stable version is still serving, and how to make Git match (set the fault back to "0" in the
environment's values, or revert the release pull request).

## Design

- **No model needed.** With `OLLAMA_URL` empty or the model down, a rule engine explains the common
  cases (a faulty version, a canary in progress or aborted, pods not ready or restarting) and lists the
  first commands to run. The model only improves the wording.
- **Data stays in the cluster.** The model is a local Ollama, and logs and labels are redacted before
  they leave the process.
- **Read-only.** Its service account can only read pods, pod logs and events in the namespaces it watches. It
  suggests commands; it never runs them.
- **Observable itself.** `/metrics` for Prometheus, `/healthz`, and incident history on its own page and
  at `/api/incidents`.

## Run the tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest && ruff check .
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `WATCH_NAMESPACES` | `saveaahar` | Namespaces whose pods and events are read |
| `PROMETHEUS_URL` | the platform's Prometheus | Where evidence comes from |
| `EXTRA_CONTEXT_URLS` | SaveAahar's `/version` | Extra JSON endpoints included as evidence |
| `OLLAMA_URL` | Ollama on the host | Empty means rules only |
| `OLLAMA_MODEL` | `llama3.2:3b` | Any model Ollama has pulled |

Telegram is optional and reads `bot-token` and `chat-id` from the `telegram` Secret.

## Release

`release.yml` tests, scans and builds the image for amd64 and arm64, pushes it to GHCR, and updates the
image tag in `charts/incident-assistant/values-local.yaml`, which Argo CD picks up.
