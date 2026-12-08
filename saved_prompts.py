"""Saved Prompts API — user-specific prompt storage in Supabase."""
from flask import Blueprint, jsonify, request
from flask_login import login_required, current_user
from app_shared import supabase

bp = Blueprint("saved_prompts", __name__)

MAX_PROMPTS_PER_USER = 50


def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp, url_prefix="/api/saved-prompts")


@bp.route("/list", methods=["GET"])
@login_required
def list_prompts():
    """Get all saved prompts for current user."""
    try:
        res = (
            supabase.table("saved_prompts")
            .select("id,prompt_text,prompt_type,created_at")
            .eq("user_id", current_user.id)
            .order("created_at", desc=True)
            .execute()
        )
        prompts = res.data or []
        return jsonify({"status": "ok", "prompts": prompts}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@bp.route("/save", methods=["POST"])
@login_required
def save_prompt():
    """Save a new prompt for current user."""
    try:
        data = request.get_json() or {}
        prompt_text = (data.get("prompt_text") or "").strip()
        prompt_type = (data.get("prompt_type") or "").strip()

        if not prompt_text:
            return jsonify({"status": "error", "message": "Prompt text required"}), 400

        # Check if already saved
        existing = (
            supabase.table("saved_prompts")
            .select("id")
            .eq("user_id", current_user.id)
            .eq("prompt_text", prompt_text)
            .execute()
        )
        if existing.data:
            return jsonify({"status": "error", "message": "Prompt already saved"}), 409

        # Check limit
        count = (
            supabase.table("saved_prompts")
            .select("id", count="exact")
            .eq("user_id", current_user.id)
            .execute()
        )
        if (count.count or 0) >= MAX_PROMPTS_PER_USER:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": f"Maximum {MAX_PROMPTS_PER_USER} prompts per user",
                    }
                ),
                400,
            )

        # Insert new prompt
        res = supabase.table("saved_prompts").insert(
            {
                "user_id": current_user.id,
                "prompt_text": prompt_text,
                "prompt_type": prompt_type or None,
            }
        ).execute()

        if res.data:
            return (
                jsonify(
                    {
                        "status": "ok",
                        "id": res.data[0]["id"],
                        "message": "Prompt saved",
                    }
                ),
                201,
            )
        return jsonify({"status": "error", "message": "Failed to save"}), 500
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@bp.route("/delete/<int:prompt_id>", methods=["DELETE"])
@login_required
def delete_prompt(prompt_id):
    """Delete a saved prompt."""
    try:
        res = (
            supabase.table("saved_prompts")
            .delete()
            .eq("id", prompt_id)
            .eq("user_id", current_user.id)
            .execute()
        )
        return jsonify({"status": "ok", "message": "Deleted"}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500
