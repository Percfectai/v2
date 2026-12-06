"""Account settings — profile, password, social links, preferences."""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
from credit_wallet import CREDIT_PACKAGES, SUBSCRIPTION_PLANS
from werkzeug.security import check_password_hash
from werkzeug.security import generate_password_hash
import stripe
from promo_offers import _redeem_promo
from support_keys import _support_agent_key
from app_shared import _site_base_url, _twitter_handle, supabase
import auth_routes as _auth_routes  # module ref: avoids circular from-import
bp = Blueprint("account_settings", __name__)

def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── Account Settings ─────────────────────────────────────
SETTINGS_USER_FIELDS = (
    "username,email,display_name,birthday,credits,picture_credits,video_credits,"
    "images_today,videos_today,created_at,stripe_customer_id,"
    "social_twitter,social_instagram,social_tiktok,social_youtube,social_website,"
    "email_verified,marketing_opt_in,stripe_subscription_plan"
)


def _safe_user_update(user_id, updates: dict):
    payload = dict(updates)
    while payload:
        try:
            supabase.table("users").update(payload).eq("id", user_id).execute()
            return True, payload
        except Exception:
            optional = (
                "display_name", "stripe_customer_id", "stripe_subscription_plan",
                "has_purchased",
                "social_twitter", "social_instagram", "social_tiktok",
                "social_youtube", "social_website",
            )
            removed = False
            for key in optional:
                if key in payload:
                    payload.pop(key)
                    removed = True
                    break
            if not removed:
                raise
    return False, {}


def _normalize_social(field: str, value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if field == "social_website" and not value.startswith(("http://", "https://")):
        value = f"https://{value}"
    if field.startswith("social_") and field != "social_website":
        handle = value.lstrip("@").split("/")[-1].split("?")[0]
        prefixes = {
            "social_twitter": "https://x.com/",
            "social_instagram": "https://instagram.com/",
            "social_tiktok": "https://tiktok.com/@",
            "social_youtube": "https://youtube.com/@",
        }
        if value.startswith("http"):
            return value
        return prefixes.get(field, "") + handle
    return value


def _load_settings_user(user_id):
    try:
        res = supabase.table("users").select(SETTINGS_USER_FIELDS).eq("id", user_id).single().execute()
        return res.data or {}
    except Exception:
        res = supabase.table("users").select(
            "username,email,birthday,credits,picture_credits,video_credits,images_today,videos_today,created_at"
        ).eq("id", user_id).single().execute()
        return res.data or {}


@bp.context_processor
def inject_share_context():
    handle = ""
    wallet = 0
    if current_user.is_authenticated:
        try:
            handle = _twitter_handle(_load_settings_user(current_user.id))
        except Exception:
            pass
        try:
            wallet = int(getattr(current_user, "credits", 0) or 0)
        except Exception:
            wallet = int(getattr(current_user, "picture_credits", 0) or 0) + int(
                getattr(current_user, "video_credits", 0) or 0
            )
    is_admin = bool(
        current_user.is_authenticated and getattr(current_user, "is_admin", False)
    )
    return {
        "twitter_handle": handle,
        "unified_credits": wallet,
        "is_admin": is_admin,
        "show_vanessa": is_admin,
        "vanessa_agent_ready": bool(is_admin and _support_agent_key("vanessa")),
        "mira_agent_ready": bool(is_admin and _support_agent_key("mira")),
    }


def _ensure_stripe_customer(user_data: dict):
    if not stripe.api_key:
        return None
    existing = user_data.get("stripe_customer_id")
    if existing:
        return existing
    try:
        customer = stripe.Customer.create(
            email=user_data.get("email") or None,
            name=user_data.get("display_name") or user_data.get("username"),
            metadata={"user_id": str(current_user.id)},
        )
        _safe_user_update(current_user.id, {"stripe_customer_id": customer.id})
        return customer.id
    except Exception:
        return None


def _get_billing_info(stripe_customer_id):
    info = {"cards": [], "payments": [], "portal_available": bool(stripe.api_key)}
    if not stripe_customer_id or not stripe.api_key:
        return info
    try:
        methods = stripe.PaymentMethod.list(customer=stripe_customer_id, type="card", limit=5)
        for pm in methods.data:
            card = pm.card
            info["cards"].append({
                "brand": (card.brand or "card").title(),
                "last4": card.last4,
                "exp": f"{card.exp_month:02d}/{str(card.exp_year)[-2:]}",
            })
    except Exception:
        pass
    try:
        sessions = stripe.checkout.Session.list(customer=stripe_customer_id, limit=8)
        for s in sessions.data:
            if s.payment_status not in ("paid", "no_payment_required"):
                continue
            meta = s.metadata or {}
            pkg = CREDIT_PACKAGES.get(meta.get("package") or "", {})
            plan = SUBSCRIPTION_PLANS.get(meta.get("subscription_plan") or "", {})
            label = pkg.get("name") or (f"{plan['name']} sub" if plan else None) or "Credit purchase"
            total = s.amount_total
            if total is None:
                total = 0
            info["payments"].append({
                "date": datetime.datetime.fromtimestamp(s.created, datetime.timezone.utc).strftime("%b %d, %Y"),
                "amount": f"${(total or 0) / 100:.2f}",
                "package": label,
            })
    except Exception:
        pass
    return info


@bp.route("/settings/billing-portal")
@login_required
def settings_billing_portal():
    user_data = _load_settings_user(current_user.id)
    customer_id = _ensure_stripe_customer(user_data)
    if not customer_id:
        flash("Billing is not available right now. Please try again later.", "danger")
        return redirect(url_for("account_settings.account_settings") + "#billing")

    base_url = _site_base_url()
    try:
        portal = stripe.billing_portal.Session.create(
            customer=customer_id,
            return_url=f"{base_url}/settings#billing",
        )
        return redirect(portal.url, code=303)
    except Exception:
        flash("Could not open billing portal. Enable Stripe Customer Portal in your Stripe dashboard.", "danger")
        return redirect(url_for("account_settings.account_settings") + "#billing")


@bp.route("/support")
@bp.route("/studios/support")
def support_page():
    """Support page: contact email and a short FAQ (Re-Up's Support button)."""
    return render_template("support_page.html")


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def account_settings():
    user_data = _load_settings_user(current_user.id)
    success = None
    error = None
    active_tab = request.args.get("tab", "personal")

    if request.method == "POST":
        action = request.form.get("action")
        active_tab = request.form.get("tab", active_tab)

        if action == "personal":
            display_name = request.form.get("display_name", "").strip()
            birthday = request.form.get("birthday", "").strip()
            updates = {}
            if display_name:
                updates["display_name"] = display_name[:80]
            if birthday:
                updates["birthday"] = birthday
            if updates:
                _safe_user_update(current_user.id, updates)
                user_data.update(updates)
                success = "Personal info saved."
            else:
                error = "Nothing to update."

        elif action == "account":
            import re
            email = request.form.get("email", "").strip().lower()
            username = request.form.get("username", "").strip()
            updates = {}
            if email:
                if not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', email):
                    error = "Enter a valid email address."
                else:
                    dup = supabase.table("users").select("id").eq("email", email).neq("id", current_user.id).execute()
                    if dup.data:
                        error = "That email is already in use."
                    else:
                        updates["email"] = email
            if not error and username and username != user_data.get("username"):
                if not re.match(r'^[a-zA-Z0-9_]{3,24}$', username):
                    error = "Username must be 3–24 characters (letters, numbers, underscore)."
                else:
                    dup = supabase.table("users").select("id").eq("username", username).execute()
                    if dup.data:
                        error = "That username is already taken."
                    else:
                        updates["username"] = username
            email_changed = bool(updates.get("email")) and updates["email"] != (user_data.get("email") or "")
            if email_changed:
                updates["email_verified"] = False
            if not error and updates:
                _safe_user_update(current_user.id, updates)
                user_data.update(updates)
                success = "Account details saved."
                if email_changed:
                    _auth_routes._send_verification_email(current_user.id, updates["email"], user_data.get("username") or "")
                    success += " We sent a verification link to your new email."

        elif action == "social":
            updates = {}
            for field in ("social_twitter", "social_instagram", "social_tiktok", "social_youtube", "social_website"):
                updates[field] = _normalize_social(field, request.form.get(field, ""))
            _safe_user_update(current_user.id, updates)
            user_data.update(updates)
            success = "Social profiles saved."

        elif action == "promo":
            active_tab = "offers"
            result, err = _redeem_promo(current_user.id, request.form.get("code", ""))
            if err:
                error = err
            else:
                success = result["message"]
                user_data = _load_settings_user(current_user.id)

        elif action == "password":
            pw_res = supabase.table("users").select("password").eq("id", current_user.id).single().execute()
            stored_hash = (pw_res.data or {}).get("password", "")
            current_pw = request.form.get("current_password", "")
            new_pw = request.form.get("new_password", "")
            confirm_pw = request.form.get("confirm_password", "")
            from password_reset import _password_errors
            pw_errors = _password_errors(new_pw)
            if not check_password_hash(stored_hash, current_pw):
                error = "Current password is incorrect."
            elif pw_errors:
                error = "New password needs " + ", ".join(pw_errors) + "."
            elif new_pw != confirm_pw:
                error = "Passwords don't match."
            else:
                supabase.table("users").update({"password": generate_password_hash(new_pw)}).eq("id", current_user.id).execute()
                success = "Password updated."

    billing = _get_billing_info(user_data.get("stripe_customer_id"))
    checkout_promo = session.get("stripe_promo_code")
    return render_template(
        "settings.html",
        user=user_data,
        billing=billing,
        packages=CREDIT_PACKAGES,
        checkout_promo=checkout_promo,
        success=success,
        error=error,
        active_tab=active_tab,
    )



