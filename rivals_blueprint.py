"""Eternal Rivals routes — admin-only 3D board and agent queue."""
from __future__ import annotations

import threading

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

rivals_bp = Blueprint("rivals", __name__)

_RIVALS_AGENT_LOCK = threading.Lock()
_RIVALS_AGENT_SEQ = 0
_RIVALS_AGENT_QUEUE: list = []
_RIVALS_ALLOWED_ACTIONS = frozenset({
    "move", "turn", "idle",
    "attack_light", "attack_heavy", "block", "dodge", "hit_react", "ko",
    "set_health",
})


def init_app(flask_app) -> None:
    if rivals_bp.name not in getattr(flask_app, "blueprints", {}):
        flask_app.register_blueprint(rivals_bp)


def _rivals_require_admin():
    if not current_user.is_authenticated:
        return None
    if not getattr(current_user, "is_admin", False):
        return None
    return current_user


@rivals_bp.route("/studios/3d/rivals")
@rivals_bp.route("/studios/3d/board")
@login_required
def rivals_board():
    if _rivals_require_admin() is None:
        return "Not found.", 404
    return current_app.send_static_file("rivals/board.html")


@rivals_bp.route("/studios/3d/agent/command", methods=["POST"])
@login_required
def rivals_agent_command():
    if _rivals_require_admin() is None:
        return jsonify({"error": "Not found."}), 404
    data = request.get_json(silent=True) or {}
    action = str(data.get("action") or "").strip()
    if action not in _RIVALS_ALLOWED_ACTIONS:
        return jsonify({"error": "Invalid action."}), 400
    global _RIVALS_AGENT_SEQ
    with _RIVALS_AGENT_LOCK:
        _RIVALS_AGENT_SEQ += 1
        cmd = {
            "id": _RIVALS_AGENT_SEQ,
            "character_id": data.get("character_id"),
            "action": action,
            "params": data.get("params") or {},
        }
        _RIVALS_AGENT_QUEUE.append(cmd)
    return jsonify({"ok": True, "id": cmd["id"]})


@rivals_bp.route("/studios/3d/agent/commands", methods=["GET"])
@login_required
def rivals_agent_commands():
    if _rivals_require_admin() is None:
        return jsonify({"error": "Not found."}), 404
    with _RIVALS_AGENT_LOCK:
        cmds = list(_RIVALS_AGENT_QUEUE)
        _RIVALS_AGENT_QUEUE.clear()
    return jsonify({"ok": True, "commands": cmds})
