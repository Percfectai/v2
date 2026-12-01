"""Keep-alive health endpoint.

External pings hit /healthz every 15 minutes so Render free-tier never sleeps.
The route is lightweight and does not touch Supabase or Stripe.
"""
from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, jsonify

ka = Blueprint("keep_alive", __name__)


def init_app(flask_app) -> None:
    if ka.name not in getattr(flask_app, "blueprints", {}):
        flask_app.register_blueprint(ka)


@ka.route("/healthz", methods=["GET"])
def healthz():
    return jsonify({
        "ok": True,
        "service": "percfectai",
        "ts": datetime.now(timezone.utc).isoformat(),
    }), 200
