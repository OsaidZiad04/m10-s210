"""Multi-service coordinator — Stretch Thu (Honors Track).

The coordinator exposes a single POST /answer endpoint. On each call it:
1. Calls the classifier service to identify which downstream service(s)
   should answer the question.
2. Fans out to the selected service(s) via httpx.AsyncClient with a
   per-call timeout.
3. Aggregates the responses and returns a single AnswerResponse.
4. If any upstream returns a 5xx or times out, the coordinator returns
   200 with `partial: true` and a per-service attribution payload —
   never a 5xx that would lose the working upstream's response.
"""

import asyncio
import logging
import os
import time
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException

from .models import AnswerRequest, AnswerResponse
from .upstream import call_upstream

app = FastAPI(title="Stretch Thu — Multi-Service Coordinator")

logger = logging.getLogger("coordinator.main")

CLASSIFIER_URL = os.getenv(
    "CLASSIFIER_URL",
    "http://classifier_svc:8001/classify",
)

SERVICE_URLS = {
    "nlp_svc": os.getenv("NLP_SVC_URL", "http://nlp_svc:8002/extract"),
    "kg_svc": os.getenv("KG_SVC_URL", "http://kg_svc:8003/kg/query"),
    "rag_svc": os.getenv("RAG_SVC_URL", "http://rag_svc:8004/rag/answer"),
}

SERVICE_TIMEOUTS = {
    "nlp_svc": 5.0,
    "kg_svc": 5.0,
    "rag_svc": 10.0,
}


def _elapsed_ms(start_ms: float) -> int:
    return int(round((time.perf_counter() * 1000) - start_ms))


def _payload_for_service(service: str, question: str) -> dict[str, Any]:
    """Build the downstream request body for each service."""
    if service == "nlp_svc":
        return {"text": question}

    return {"question": question}


async def _classify(question: str) -> list[dict[str, Any]]:
    """Call the classifier service and return its route list."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
        response = await client.post(CLASSIFIER_URL, json={"question": question})
        response.raise_for_status()
        data = response.json()

    routes = data.get("routes", [])
    if not isinstance(routes, list):
        return []

    return routes


def _selected_services(routes: list[dict[str, Any]]) -> list[str]:
    """Extract valid service names from classifier routes."""
    services: list[str] = []

    for route in routes:
        service = route.get("service")
        if service in SERVICE_URLS and service not in services:
            services.append(service)

    return services


@app.post("/answer", response_model=AnswerResponse)
async def answer(req: AnswerRequest) -> AnswerResponse:
    """Classify → fan out → aggregate → respond."""
    request_start_ms = time.perf_counter() * 1000

    try:
        routes = await _classify(req.question)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "classifier_unavailable",
                "message": str(exc),
            },
        ) from exc

    services = _selected_services(routes)

    if not services:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "no_routes",
                "message": "Classifier did not return any valid service routes.",
            },
        )

    tasks = [
        call_upstream(
            service=service,
            url=SERVICE_URLS[service],
            payload=_payload_for_service(service, req.question),
            timeout_s=SERVICE_TIMEOUTS.get(service, 5.0),
        )
        for service in services
    ]

    upstream_results = await asyncio.gather(*tasks)

    results: dict[str, dict[str, Any] | None] = {}
    responded: list[str] = []
    failed: list[str] = []

    for upstream in upstream_results:
        service = upstream.get("service")
        status = upstream.get("status")

        if status == "ok":
            responded.append(service)
            results[service] = upstream.get("payload", upstream.get("result"))
        else:
            failed.append(service)
            results[service] = None

    total_latency_ms = _elapsed_ms(request_start_ms)

    logger.info(
        "coordinator_request services=%s responded=%s failed=%s partial=%s latency_ms=%s",
        services,
        responded,
        failed,
        bool(failed and responded),
        total_latency_ms,
    )

    if not responded:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "all_upstreams_failed",
                "services": services,
                "results": results,
            },
        )

    return AnswerResponse(
        results=results,
        partial=bool(failed and responded),
        responded=responded,
    )


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}