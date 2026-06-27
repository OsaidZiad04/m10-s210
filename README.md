# Stretch Thu — Multi-Service Coordinator (Honors Track)

> Honors Track — for learners who have completed all core Module 10 assignments, are On Track or Advanced, and are attending consistently.

This repository implements the Module 10 Stretch assignment: a **multi-service coordinator** that routes a user question to one or more downstream microservices, aggregates their responses, and handles partial upstream failure gracefully.

## Objective

The original Module 10 Lab backend is decomposed into independent services:

* `nlp_svc` — NLP extraction service
* `kg_svc` — Knowledge Graph query service
* `rag_svc` — Retrieval-Augmented Generation service
* `classifier_svc` — query classifier / route selector
* `coordinator` — orchestration layer that calls the classifier, fans out to selected services, aggregates results, and returns a single response

The coordinator pattern follows this flow:

```text
User question
    ↓
coordinator /answer
    ↓
classifier_svc /classify
    ↓
selected downstream services
    ↓
aggregate responses
    ↓
AnswerResponse
```

## Architecture

```text
Client
  |
  | POST /answer
  v
Coordinator Service :8000
  |
  | POST /classify
  v
Classifier Service :8001
  |
  | routes selected services
  v
+----------------+----------------+----------------+
| nlp_svc :8002  | kg_svc :8003   | rag_svc :8004 |
| POST /extract  | POST /kg/query | POST /rag/answer |
+----------------+----------------+----------------+
```

## Services

| Service          |   Port | Endpoint           | Purpose                                                                         |
| ---------------- | -----: | ------------------ | ------------------------------------------------------------------------------- |
| `coordinator`    | `8000` | `POST /answer`     | Orchestrates classification, fan-out, aggregation, and partial failure handling |
| `classifier_svc` | `8001` | `POST /classify`   | Selects which downstream service(s) should answer a question                    |
| `nlp_svc`        | `8002` | `POST /extract`    | NLP extraction endpoint                                                         |
| `kg_svc`         | `8003` | `POST /kg/query`   | Knowledge Graph query endpoint                                                  |
| `rag_svc`        | `8004` | `POST /rag/answer` | RAG answer endpoint                                                             |

Each service also exposes:

```text
GET /healthz
```

## Coordinator behavior

For every `POST /answer` request, the coordinator:

1. Calls `classifier_svc` to determine selected routes.
2. Fans out concurrently to the selected downstream services.
3. Applies per-call timeouts:

   * `nlp_svc`: 5 seconds
   * `kg_svc`: 5 seconds
   * `rag_svc`: 10 seconds
4. Aggregates successful responses into `results`.
5. Records successful services in `responded`.
6. Returns `partial: true` if at least one selected upstream failed while another succeeded.
7. Returns `503` only if all selected upstream services fail.

Response shape:

```json
{
  "results": {
    "kg_svc": {
      "cypher": "MATCH (n) RETURN n",
      "rows": [],
      "count": 0,
      "service": "kg_svc"
    },
    "rag_svc": {
      "answer": "A mocked grounded answer [1].",
      "citations": [
        {
          "chunk_id": 1,
          "score": 0.9
        }
      ],
      "confidence": 0.9,
      "service": "rag_svc"
    }
  },
  "partial": false,
  "responded": [
    "kg_svc",
    "rag_svc"
  ]
}
```

## Local setup

Create and activate a virtual environment.

### Windows PowerShell

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### macOS/Linux

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

> Python 3.11 is recommended for this project.

## Run tests

```bash
pytest -q
```

Expected result:

```text
6 passed
```

## Run the Docker Compose stack

Build and start all five services:

```bash
docker compose up -d --build
```

Check service health:

```bash
docker compose ps
```

Expected services:

```text
classifier_svc   healthy   8001
coordinator      healthy   8000
kg_svc           healthy   8003
nlp_svc          healthy   8002
rag_svc          healthy   8004
```

## Health checks

Each service exposes `/healthz`.

Examples:

```bash
curl http://localhost:8000/healthz
curl http://localhost:8001/healthz
curl http://localhost:8002/healthz
curl http://localhost:8003/healthz
curl http://localhost:8004/healthz
```

Expected response:

```json
{
  "status": "ok"
}
```

## Coordinator happy-path demo

Send a question to the coordinator:

### Windows PowerShell

```powershell
$body = @{ question = "What recipes use ginger?" } | ConvertTo-Json

Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/answer `
  -ContentType "application/json" `
  -Body $body | ConvertTo-Json -Depth 10
```

### macOS/Linux

```bash
curl -s -X POST http://localhost:8000/answer \
  -H "Content-Type: application/json" \
  -d '{"question":"What recipes use ginger?"}' | jq
```

Example output:

```json
{
  "results": {
    "kg_svc": {
      "cypher": "MATCH (n) RETURN n",
      "rows": [],
      "count": 0,
      "service": "kg_svc"
    },
    "rag_svc": {
      "answer": "A mocked grounded answer [1].",
      "citations": [
        {
          "chunk_id": 1,
          "score": 0.9
        }
      ],
      "confidence": 0.9,
      "service": "rag_svc"
    }
  },
  "partial": false,
  "responded": [
    "kg_svc",
    "rag_svc"
  ]
}
```

## Partial failure demo

The coordinator should continue returning successful upstream results even when one selected service fails.

Stop `rag_svc`:

```bash
docker compose stop rag_svc
```

Send the same request again:

```powershell
$body = @{ question = "What recipes use ginger?" } | ConvertTo-Json

Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/answer `
  -ContentType "application/json" `
  -Body $body | ConvertTo-Json -Depth 10
```

Example partial response:

```json
{
  "results": {
    "kg_svc": {
      "cypher": "MATCH (n) RETURN n",
      "rows": [],
      "count": 0,
      "service": "kg_svc"
    },
    "rag_svc": null
  },
  "partial": true,
  "responded": [
    "kg_svc"
  ]
}
```

Restore `rag_svc`:

```bash
docker compose start rag_svc
docker compose ps
```

## Structured logging

The coordinator and upstream helper emit structured request logs.

`coordinator/upstream.py` logs one line per upstream call, including:

```text
service
status
latency_ms
```

`coordinator/main.py` logs one line per coordinator request, including:

```text
selected services
responded services
failed services
partial flag
total latency
```

This makes routing and partial-failure behavior observable.

## Cost / benefit of the microservice split

Splitting the backend into `nlp_svc`, `kg_svc`, and `rag_svc` makes each capability independently deployable, testable, and observable. It also allows the coordinator to route only to the services needed for a specific question and to recover gracefully when one upstream fails.

The cost is additional operational complexity: more Dockerfiles, more service health checks, more network calls, more failure modes, and more coordination logic. For this domain, the split is useful because NLP, KG, and RAG behave like separate tools, which maps naturally to the future multi-agent capstone pattern.

## Submission notes

The PR description should include:

* One-paragraph summary of the coordinator design
* One-paragraph cost / benefit note on the microservice split
* Confirmation that `docker compose up -d --build` brings the stack up healthy
* Output of the partial-failure test
* PR URL submitted in TalentLMS → Module 10 → Stretch Thu

## Cleanup

Stop the stack:

```bash
docker compose down
```

## License

This repository is provided for educational use only. See [LICENSE](LICENSE) for terms.
