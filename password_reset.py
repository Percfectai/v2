"""Forgot-password and reset flow for percfectai.com.

Routes:
  GET/POST /forgot-password  — request a reset link
  GET/POST /reset-password/<token> — set a new password

Password rules (same as signup):
  - At least 8 characters
  - At least one uppercase letter
  - At least one lowercase letter
  - At least one number
  - At least one symbol

Uses the shared users table. Email is sent via Resend if RESEND_API_KEY is set.
Tokens expire after 1 hour and are single-use.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

log = logging.getLogger("password_reset")

pr = Blueprint("password_reset", __name__)

TOKEN_HOURS = 1


def init_app(flask_app) -> None:
    if pr.name not in getattr(flask_app, "blueprints", {}):
        flask_app.register_blueprint(pr)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _password_errors(password: str) -> list[str]:
    """Return a list of rule failures. Empty list means the password is valid."""
    errors = []
    if len(password) < 8:
        errors.append("at least 8 characters")
    if not re.search(r"[A-Z]", password):
        errors.append("one uppercase letter")
    if not re.search(r"[a-z]", password):
        errors.append("one lowercase letter")
    if not re.search(r"[0-9]", password):
        errors.append("one number")
    if not re.search(r"[^A-Za-z0-9]", password):
        errors.append("one symbol")
    return errors


def _send_reset_email(to_email: str, reset_url: str) -> bool:
    api_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not api_key:
        log.warning("RESEND_API_KEY not set — reset link: %s", reset_url)
        return False
    try:
        import requests
        r = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "from": os.environ.get("EMAIL_FROM") or "PercfectAI <noreply@percfectai.com>",
                **({"reply_to": os.environ["EMAIL_REPLY_TO"].strip()}
                   if (os.environ.get("EMAIL_REPLY_TO") or "").strip() else {}),
                "to": [to_email],
                "subject": "Reset your PercfectAI password",
                "html": (
                    "<p>You requested a password reset for your PercfectAI account.</p>"
                    f'<p><a href="{reset_url}">Reset your password</a></p>'
                    "<p>This link expires in 1 hour and can only be used once.</p>"
                    "<p>If you did not request this, you can ignore this email.</p>"
                ),
            },
            timeout=15,
        )
        return r.ok
    except Exception as e:
        log.exception("reset email failed: %s", e)
        return False


@pr.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET":
        return render_template("forgot_password.html")

    email = (request.form.get("email") or "").strip().lower()
    if not email:
        flash("Enter the email on your account.", "error")
        return render_template("forgot_password.html")

    sb = getattr(current_app, "supabase", None)
    if sb is None:
        flash("Service unavailable. Try again later.", "error")
        return render_template("forgot_password.html")

    user = sb.table("users").select("id,email").eq("email", email).maybe_single().execute().data
    flash("If that email is on an account, a reset link is on its way.", "info")

    if user and user.get("email"):
        raw = secrets.token_urlsafe(32)
        token_hash = _hash_token(raw)
        expires = (datetime.now(timezone.utc) + timedelta(hours=TOKEN_HOURS)).isoformat()
        sb.table("password_reset_tokens").insert({
            "user_id": user["id"],
            "token_hash": token_hash,
            "expires_at": expires,
        }).execute()
        base = (os.environ.get("PUBLIC_BASE_URL") or "https://percfectai.com").rstrip("/")
        reset_url = f"{base}/reset-password/{raw}"
        _send_reset_email(user["email"], reset_url)

    return redirect(url_for("password_reset.forgot_password"))


@pr.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    sb = getattr(current_app, "supabase", None)
    if sb is None:
        flash("Service unavailable.", "error")
        return redirect(url_for("password_reset.forgot_password"))

    token_hash = _hash_token(token)
    row = sb.table("password_reset_tokens").select("*").eq("token_hash", token_hash).maybe_single().execute().data

    if not row or row.get("used_at"):
        flash("This reset link is invalid or already used.", "error")
        return redirect(url_for("password_reset.forgot_password"))

    expires = row.get("expires_at")
    if expires:
        try:
            exp = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            if exp < datetime.now(timezone.utc):
                flash("This reset link has expired. Request a new one.", "error")
                return redirect(url_for("password_reset.forgot_password"))
        except Exception:
            pass

    if request.method == "GET":
        return render_template("reset_password.html", token=token)

    password = request.form.get("password") or ""
    confirm = request.form.get("confirm") or ""

    errors = _password_errors(password)
    if errors:
        flash("Password must include: " + ", ".join(errors) + ".", "error")
        return render_template("reset_password.html", token=token)
    if password != confirm:
        flash("Passwords do not match.", "error")
        return render_template("reset_password.html", token=token)

    try:
        from werkzeug.security import generate_password_hash
        hashed = generate_password_hash(password)
    except Exception:
        hashed = password

    sb.table("users").update({"password": hashed}).eq("id", row["user_id"]).execute()
    sb.table("password_reset_tokens").update({"used_at": datetime.now(timezone.utc).isoformat()}).eq("id", row["id"]).execute()

    flash("Password updated. You can log in now.", "success")
    return redirect("/login")
