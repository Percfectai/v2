"""Blueprint: stripe_credits"""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
import stripe
from credit_wallet import CREDIT_PACKAGES, CUSTOM_MAX_USD, CUSTOM_MIN_USD, CUSTOM_PACKAGE_KEY, SUBSCRIPTION_PLANS, TRIAL_CODE, TRIAL_PACKAGE, TRIAL_PACKAGE_KEY, custom_package, package_line_item, subscription_line_item, topup_bonus_credits
from account_settings import _ensure_stripe_customer, _load_settings_user, _safe_user_update
from promo_offers import _lookup_stripe_promo
from app_shared import supabase, reset_daily_if_needed, STRIPE_WEBHOOK_SECRET, _site_base_url
from credit_wallet import _user_credits, _grant_credits
bp = Blueprint("stripe_credits", __name__)


# Recovered from app.py @ 39f2dd9^ (deleted in 39f2dd9).
def _subscription_bonus_pct(user_id) -> int:
    """Top-up bonus if user has an active subscription (checked via Stripe customer)."""
    try:
        res = supabase.table("users").select("stripe_customer_id").eq("id", user_id).single().execute()
        # stripe_subscription_plan is optional on V2 — probe separately
        plan_key = None
        try:
            r2 = supabase.table("users").select("stripe_subscription_plan").eq("id", user_id).single().execute()
            plan_key = (r2.data or {}).get("stripe_subscription_plan")
        except Exception:
            plan_key = None
        if plan_key and plan_key in SUBSCRIPTION_PLANS:
            return int(SUBSCRIPTION_PLANS[plan_key].get("topup_bonus_pct") or 0)
    except Exception:
        pass
    return 0


def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── Stripe: Buy Credits ───────────────────────────────────
@bp.route("/pricing")
def pricing_redirect():
    """Legacy/bot URL — real packs live on buy-credits (login) or homepage #pricing."""
    return redirect(url_for("stripe_credits.buy_credits"))


def _trial_already_bought(user_id) -> bool:
    try:
        res = (
            supabase.table("processed_payments")
            .select("session_id")
            .eq("user_id", int(user_id))
            .eq("package", TRIAL_PACKAGE_KEY)
            .limit(1)
            .execute()
        )
        return bool(res.data)
    except Exception:
        return False


def _resolve_checkout_package(src, user_id):
    """Pick the pack for a checkout request: a fixed pack, the $5 trial or a custom amount.

    Returns (package_key, pkg, extra_metadata, error_message).
    """
    package_key = (src.get("package") or "").strip()
    if package_key == CUSTOM_PACKAGE_KEY:
        pkg = custom_package(src.get("amount_usd"))
        if not pkg:
            return None, None, None, (
                f"Enter a whole-dollar amount from ${CUSTOM_MIN_USD} to ${CUSTOM_MAX_USD}."
            )
        return package_key, pkg, {"custom_usd": str(pkg["price"] // 100)}, None
    if package_key == TRIAL_PACKAGE_KEY:
        code = re.sub(r"[^A-Z0-9]+", "", (src.get("trial_code") or "").upper())
        if not code or code != TRIAL_CODE:
            return None, None, None, "That trial code isn't valid."
        if _trial_already_bought(user_id):
            return None, None, None, "The $5 trial is one per account, and you've already used it."
        return package_key, TRIAL_PACKAGE, {}, None
    pkg = CREDIT_PACKAGES.get(package_key)
    if not pkg:
        return None, None, None, "Invalid package."
    return package_key, pkg, {}, None


def _pack_checkout_kwargs(package_key, pkg, extra_meta, user_data, customer_id, bonus_pct):
    """Shared Stripe Checkout settings for one-time credit packs.

    No payment_method_types: Stripe shows every method switched on in the
    Dashboard (cards, Apple Pay, Google Pay, Link, Cash App, crypto, ...).
    receipt_email makes Stripe email its standard receipt.
    """
    grant_credits = topup_bonus_credits(pkg["credits"], bonus_pct)
    meta = {
        "user_id": str(current_user.id),
        "package": package_key,
        "credits": str(grant_credits),
        "bonus_pct": str(bonus_pct),
    }
    meta.update(extra_meta or {})
    kwargs = {
        "line_items": [package_line_item(pkg)],
        "mode": "payment",
        "metadata": meta,
    }
    email = (user_data or {}).get("email")
    if email:
        kwargs["payment_intent_data"] = {"receipt_email": email}
    if customer_id:
        kwargs["customer"] = customer_id
    elif email:
        kwargs["customer_email"] = email
    return kwargs


@bp.route("/buy-credits")
def buy_credits():
    if not current_user.is_authenticated:
        return redirect(url_for("register", next="/buy-credits"))
    from credit_wallet import (
        CREDIT_PACKAGES, SUBSCRIPTION_PLANS, TRIAL_PACKAGE, TRIAL_PACKAGE_KEY,
        CUSTOM_PACKAGE_KEY, CUSTOM_MIN_USD, CUSTOM_MAX_USD,
    )
    VIDEO_CREDITS_PER_SECOND = 8
    return render_template(
        "buy_credits.html",
        packages=CREDIT_PACKAGES,
        subscriptions=SUBSCRIPTION_PLANS,
        video_rate=VIDEO_CREDITS_PER_SECOND,
        stripe_pk=os.getenv("STRIPE_PUBLISHABLE_KEY"),
        checkout_promo=session.get("stripe_promo_code"),
        trial_package=TRIAL_PACKAGE,
        trial_key=TRIAL_PACKAGE_KEY,
        trial_used=_trial_already_bought(current_user.id),
        custom_key=CUSTOM_PACKAGE_KEY,
        custom_min=CUSTOM_MIN_USD,
        custom_max=CUSTOM_MAX_USD,
    )


@bp.route("/create-checkout-session", methods=["POST"])
@login_required
def create_checkout_session():
    package_key, pkg, extra_meta, err = _resolve_checkout_package(request.form, current_user.id)
    if err:
        flash(err, "danger")
        return redirect(url_for("stripe_credits.buy_credits"))
    if not stripe.api_key:
        flash("Payments are not configured.", "danger")
        return redirect(url_for("stripe_credits.buy_credits"))

    user_data = _load_settings_user(current_user.id)
    customer_id = _ensure_stripe_customer(user_data)
    base_url = _site_base_url()
    bonus_pct = _subscription_bonus_pct(current_user.id)
    checkout_kwargs = _pack_checkout_kwargs(package_key, pkg, extra_meta, user_data, customer_id, bonus_pct)
    checkout_kwargs["success_url"] = f"{base_url}/payment-success?session_id={{CHECKOUT_SESSION_ID}}"
    checkout_kwargs["cancel_url"] = f"{base_url}/buy-credits"

    promo_id = session.pop("stripe_promo_id", None)
    if promo_id:
        checkout_kwargs["discounts"] = [{"promotion_code": promo_id}]
    elif request.form.get("promo_code"):
        stripe_id = _lookup_stripe_promo(request.form.get("promo_code"))
        if stripe_id:
            checkout_kwargs["discounts"] = [{"promotion_code": stripe_id}]

    try:
        session_stripe = stripe.checkout.Session.create(**checkout_kwargs)
    except Exception as e:
        current_app.logger.exception("create-checkout-session failed: %s", e)
        flash("Checkout couldn't start. Please try again in a minute.", "danger")
        return redirect(url_for("stripe_credits.buy_credits"))
    return redirect(session_stripe.url, code=303)


@bp.route("/create-subscription-checkout", methods=["POST"])
@login_required
def create_subscription_checkout():
    plan_key = request.form.get("plan")
    plan = SUBSCRIPTION_PLANS.get(plan_key)
    if not plan:
        flash("Invalid subscription plan.", "danger")
        return redirect(url_for("stripe_credits.buy_credits"))
    if not stripe.api_key:
        flash("Payments are not configured.", "danger")
        return redirect(url_for("stripe_credits.buy_credits"))

    user_data = _load_settings_user(current_user.id)
    customer_id = _ensure_stripe_customer(user_data)
    base_url = _site_base_url()
    meta = {
        "user_id": str(current_user.id),
        "subscription_plan": plan_key,
        "credits": str(plan["credits_per_month"]),
    }
    checkout_kwargs = {
        "line_items": [subscription_line_item(plan)],
        "mode": "subscription",
        "success_url": f"{base_url}/payment-success?session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{base_url}/buy-credits",
        "metadata": meta,
        # So renewals (invoice.payment_succeeded) can find user + plan
        "subscription_data": {"metadata": meta},
    }
    if customer_id:
        checkout_kwargs["customer"] = customer_id
    elif user_data.get("email"):
        checkout_kwargs["customer_email"] = user_data["email"]

    promo_id = session.pop("stripe_promo_id", None)
    if promo_id:
        checkout_kwargs["discounts"] = [{"promotion_code": promo_id}]
    elif request.form.get("promo_code"):
        stripe_id = _lookup_stripe_promo(request.form.get("promo_code"))
        if stripe_id:
            checkout_kwargs["discounts"] = [{"promotion_code": stripe_id}]

    try:
        session_stripe = stripe.checkout.Session.create(**checkout_kwargs)
    except Exception as e:
        current_app.logger.exception("create-subscription-checkout failed: %s", e)
        flash(f"Subscription checkout failed: {e}", "danger")
        return redirect(url_for("stripe_credits.buy_credits"))
    return redirect(session_stripe.url, code=303)


@bp.route("/create-embedded-checkout-session", methods=["POST"])
@login_required
def create_embedded_checkout_session():
    """Stripe Embedded Checkout — pay in-page without losing builder state."""
    payload = request.get_json(silent=True) or {}
    src = {**payload, **request.form.to_dict()}
    package_key, pkg, extra_meta, err = _resolve_checkout_package(src, current_user.id)
    if err:
        return jsonify({"error": err}), 400
    if not stripe.api_key:
        return jsonify({"error": "Payments are not configured."}), 503

    user_data = _load_settings_user(current_user.id)
    customer_id = _ensure_stripe_customer(user_data)
    base_url = _site_base_url()
    return_flow = src.get("return_flow") or ""
    return_path = "/studios/percfectcharacter" if return_flow == "character_pack" else "/buy-credits"
    bonus_pct = _subscription_bonus_pct(current_user.id)
    extra_meta = {**(extra_meta or {}), "return_flow": return_flow}
    checkout_kwargs = _pack_checkout_kwargs(package_key, pkg, extra_meta, user_data, customer_id, bonus_pct)
    checkout_kwargs["ui_mode"] = "embedded"
    checkout_kwargs["return_url"] = f"{base_url}{return_path}?payment=complete&session_id={{CHECKOUT_SESSION_ID}}"

    promo_id = session.get("stripe_promo_id")
    if promo_id:
        checkout_kwargs["discounts"] = [{"promotion_code": promo_id}]
    else:
        code = request.form.get("promo_code") or payload.get("promo_code")
        if code:
            stripe_id = _lookup_stripe_promo(code)
            if stripe_id:
                checkout_kwargs["discounts"] = [{"promotion_code": stripe_id}]

    try:
        session_stripe = stripe.checkout.Session.create(**checkout_kwargs)
        return jsonify({"client_secret": session_stripe.client_secret})
    except Exception as e:
        current_app.logger.exception("embedded checkout failed: %s", e)
        return jsonify({"error": "Checkout couldn't start. Please try again in a minute."}), 500


@bp.route("/api/user-credits")
@login_required
def api_user_credits():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("credits,picture_credits,video_credits").eq(
        "id", current_user.id
    ).single().execute()
    u = res.data or {}
    bal = _user_credits(u)
    return jsonify({
        "credits": bal,
        "picture_credits": bal,
        "video_credits": bal,
    })


def _grant_credits_once(payment_id, user_id, credits: int, *, package_key: str = "", meta: dict = None) -> bool:
    """Idempotent credit grant keyed on Stripe session or invoice id."""
    if not payment_id or user_id is None or credits <= 0:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False

    try:
        supabase.table("processed_payments").insert({
            "session_id": payment_id,
            "user_id": uid,
            "package": package_key or (meta or {}).get("subscription_plan") or "credits",
            "image_credits": int(credits),
            "video_credits": 0,
        }).execute()
    except Exception:
        return False

    try:
        _grant_credits(uid, int(credits))
        _safe_user_update(uid, {"has_purchased": True})
        plan = (meta or {}).get("subscription_plan")
        if plan:
            _safe_user_update(uid, {"stripe_subscription_plan": plan})
        return True
    except Exception:
        try:
            supabase.table("processed_payments").delete().eq("session_id", payment_id).execute()
        except Exception:
            pass
        raise


def _stripe_session_paid_amount_cents(session_obj) -> int:
    """Cents Stripe charged. Never trust the browser."""
    if not session_obj:
        return 0
    try:
        if isinstance(session_obj, dict):
            return int(session_obj.get("amount_total") or 0)
        return int(getattr(session_obj, "amount_total", None) or 0)
    except (TypeError, ValueError):
        return 0


def _credits_for_package(package_key: str, meta: dict = None) -> int:
    """Pack credits capped to known package + bonus (blocks metadata inflate)."""
    meta = meta or {}
    if package_key == CUSTOM_PACKAGE_KEY:
        pkg = custom_package(meta.get("custom_usd"))
    elif package_key == TRIAL_PACKAGE_KEY:
        pkg = TRIAL_PACKAGE
    else:
        pkg = CREDIT_PACKAGES.get(package_key or "")
    if not pkg:
        return 0
    expected = topup_bonus_credits(pkg["credits"], int(meta.get("bonus_pct") or 0))
    claimed = int(meta.get("credits") or 0)
    if claimed <= 0:
        return expected
    return min(claimed, expected)


def _credits_for_subscription(plan_key: str, meta: dict = None) -> int:
    plan = SUBSCRIPTION_PLANS.get(plan_key or "")
    if not plan:
        return 0
    expected = int(plan["credits_per_month"])
    claimed = int((meta or {}).get("credits") or 0)
    if claimed <= 0:
        return expected
    return min(claimed, expected)


def _grant_purchase(session_id, user_id, package_key, meta=None, *, amount_total_cents: int = None) -> bool:
    """One-time pack — refuse $0 sessions (no free credits via Stripe 100% off)."""
    if not session_id or user_id is None:
        return False
    meta = meta or {}
    if amount_total_cents is not None and int(amount_total_cents) <= 0:
        current_app.logger.warning(
            "stripe grant blocked: $0 session %s package=%s user=%s",
            session_id, package_key, user_id,
        )
        return False
    credits = _credits_for_package(package_key or "", meta)
    if credits <= 0:
        return False
    return _grant_credits_once(session_id, user_id, credits, package_key=package_key or "", meta=meta)


def _grant_subscription(payment_id, user_id, plan_key, meta=None, *, amount_total_cents: int = None) -> bool:
    """Subscription grant — refuse $0 checkouts."""
    plan = SUBSCRIPTION_PLANS.get(plan_key or "")
    if not plan:
        return False
    if amount_total_cents is not None and int(amount_total_cents) <= 0:
        current_app.logger.warning(
            "stripe sub grant blocked: $0 %s plan=%s user=%s",
            payment_id, plan_key, user_id,
        )
        return False
    credits = _credits_for_subscription(plan_key or "", meta)
    return _grant_credits_once(
        payment_id, user_id, credits,
        package_key=f"sub:{plan_key}",
        meta={"subscription_plan": plan_key, **(meta or {})},
    )


@bp.route("/payment-success")
@login_required
def payment_success():
    session_id = request.args.get("session_id")
    if not session_id:
        return redirect(url_for("account_settings.account_settings") + "#billing")

    session = stripe.checkout.Session.retrieve(session_id)
    meta = session.metadata or {}
    if str(meta.get("user_id")) != str(current_user.id):
        return redirect(url_for("account_settings.account_settings") + "#billing")

    if session.customer:
        _safe_user_update(current_user.id, {"stripe_customer_id": session.customer})

    amount_cents = _stripe_session_paid_amount_cents(session)
    granted = False
    credits_added = 0
    # Require real paid money — no no_payment_required / $0 grants
    if session.mode == "subscription" and session.payment_status == "paid":
        granted = _grant_subscription(
            session_id, current_user.id, meta.get("subscription_plan"), meta,
            amount_total_cents=amount_cents,
        )
        if granted:
            credits_added = _credits_for_subscription(meta.get("subscription_plan") or "", meta)
    elif session.payment_status == "paid":
        granted = _grant_purchase(
            session_id, current_user.id, meta.get("package"), meta,
            amount_total_cents=amount_cents,
        )
        if granted:
            credits_added = _credits_for_package(meta.get("package") or "", meta)

    if granted and credits_added:
        flash(f"Payment successful! Added {credits_added} credits to your wallet.", "success")
    elif session.payment_status == "paid" and amount_cents <= 0:
        flash("Checkout completed with $0 charged — no credits added. Contact support if this is wrong.", "warning")
    elif meta.get("package") or meta.get("subscription_plan"):
        flash("Payment received — your credits are on your account.", "info")

    return redirect(url_for("account_settings.account_settings") + "#billing")


@bp.route("/webhook", methods=["POST"])
def stripe_webhook():
    payload = request.get_data()
    sig_header = request.headers.get("Stripe-Signature", "")

    if not (STRIPE_WEBHOOK_SECRET or "").strip():
        current_app.logger.error("STRIPE_WEBHOOK_SECRET missing — refusing webhook")
        return "", 500

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.error.SignatureVerificationError):
        return "", 400

    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        meta = session.get("metadata", {}) or {}
        sid = session.get("id")
        amount_cents = _stripe_session_paid_amount_cents(session)
        if session.get("mode") == "subscription":
            if session.get("payment_status") == "paid":
                _grant_subscription(
                    sid, meta.get("user_id"), meta.get("subscription_plan"), meta,
                    amount_total_cents=amount_cents,
                )
        elif session.get("payment_status") == "paid":
            _grant_purchase(
                sid, meta.get("user_id"), meta.get("package"), meta,
                amount_total_cents=amount_cents,
            )

    elif event["type"] == "invoice.payment_succeeded":
        inv = event["data"]["object"]
        if inv.get("billing_reason") == "subscription_cycle":
            sub_id = inv.get("subscription")
            meta = inv.get("metadata", {}) or {}
            user_id = meta.get("user_id")
            plan_key = meta.get("subscription_plan")
            if sub_id:
                try:
                    sub = stripe.Subscription.retrieve(sub_id)
                    sm = sub.get("metadata") or {}
                    user_id = user_id or sm.get("user_id")
                    plan_key = plan_key or sm.get("subscription_plan")
                except Exception:
                    pass
            if not user_id and inv.get("customer"):
                try:
                    ures = supabase.table("users").select("id")\
                        .eq("stripe_customer_id", inv.get("customer")).limit(1).execute()
                    if ures.data:
                        user_id = ures.data[0]["id"]
                        plan_key = plan_key  # stripe_subscription_plan column optional on V2
                except Exception:
                    pass
            plan = SUBSCRIPTION_PLANS.get(plan_key or "")
            amount_paid = 0
            try:
                amount_paid = int(inv.get("amount_paid") or 0)
            except (TypeError, ValueError):
                amount_paid = 0
            if user_id and plan and amount_paid > 0:
                inv_meta = {"credits": str(plan["credits_per_month"]), "subscription_plan": plan_key}
                _grant_subscription(
                    inv.get("id"), user_id, plan_key, inv_meta,
                    amount_total_cents=amount_paid,
                )
            elif user_id and plan and amount_paid <= 0:
                current_app.logger.warning(
                    "stripe renewal blocked: $0 invoice %s plan=%s user=%s",
                    inv.get("id"), plan_key, user_id,
                )

    return "", 200



