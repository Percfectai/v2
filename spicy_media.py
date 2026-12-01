"""
spicy_media.py — SpicyAPI task creation with callback.

Called by studio_jobs_spicy. Creates the task on SpicyAPI, passes callBackUrl
pointing at /api/spicy/callback, and returns the task ID immediately.
No polling, no local download, no public storage.
"""
from __future__ import annotations

import os
import requests

SPICY_BASE = "https://api.spicyapi.ai/api/v1"


def create_task_with_callback(
    model: str,
    input_payload: dict,
    kind: str,
    user_id: int,
    cost: int,
    api_key: str,
    metadata: dict | None = None,
) -> dict:
    """Create a SpicyAPI task with callBackUrl. Returns {task_id}."""
    if not api_key:
        raise RuntimeError("No SpicyAPI key available")

    public_base = (os.environ.get("PUBLIC_BASE_URL") or "https://percfectai.com").rstrip("/")
    callback_url = f"{public_base}/api/spicy/callback"

    payload = {
        "model": model,
        "input": input_payload,
        "callBackUrl": callback_url,
        "metadata": metadata or {},
    }
    # Attach expected cost if the API supports it
    if cost:
        payload["expectedCost"] = str(cost)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    r = requests.post(
        f"{SPICY_BASE}/jobs/createTask",
        headers=headers,
        json=payload,
        timeout=30,
    )
    data = r.json()
    if r.status_code not in (200, 202) or data.get("code") not in (200, None):
        raise RuntimeError(f"SpicyAPI createTask failed: {r.status_code} {data.get('msg') or data}")

    task_id = (data.get("data") or {}).get("taskId") or data.get("taskId")
    if not task_id:
        raise RuntimeError("SpicyAPI returned no taskId")

    return {"task_id": task_id, "state": "accepted"}
