"""httpx.AsyncClient helpers — per-call timeout enforcement.

Catches a common mistake where learners set the timeout at the session
level (once across the whole AsyncClient lifecycle) instead of per
.get/.post call. The session-level timeout still applies but does not
fire per call, so slow upstreams can starve faster ones.
"""

import logging
import time
from typing import Any

import httpx

logger = logging.getLogger("coordinator.upstream")


def _elapsed_ms(start_ms: float) -> int:
    """Return elapsed time in milliseconds from a perf_counter ms timestamp."""
    return int(round((time.perf_counter() * 1000) - start_ms))


async def call_upstream(
    service: str,
    url: str,
    payload: dict[str, Any],
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Call one upstream service and return an UpstreamResult-shaped dict."""
    start_ms = time.perf_counter() * 1000

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s)) as client:
            response = await client.post(url, json=payload)

        latency_ms = _elapsed_ms(start_ms)
        status_code = getattr(response, "status_code", 200)

        try:
            body = response.json()
        except Exception:
            body = {"raw": getattr(response, "text", "")}

        if status_code >= 400:
            result = {
                "service": service,
                "status": "error",
                "latency_ms": latency_ms,
                "error": f"upstream returned HTTP {status_code}",
                "status_code": status_code,
                "result": body,
            }
        else:
            result = {
                "service": service,
                "status": "ok",
                "latency_ms": latency_ms,
                "status_code": status_code,
                "result": body,
                "payload": body,
            }

    except httpx.TimeoutException as exc:
        latency_ms = _elapsed_ms(start_ms)
        result = {
            "service": service,
            "status": "timeout",
            "latency_ms": latency_ms,
            "error": str(exc) or "upstream request timed out",
        }

    except Exception as exc:
        latency_ms = _elapsed_ms(start_ms)
        result = {
            "service": service,
            "status": "error",
            "latency_ms": latency_ms,
            "error": str(exc),
        }

    logger.info(
        "upstream_call service=%s status=%s latency_ms=%s",
        result["service"],
        result["status"],
        result["latency_ms"],
    )

    return result