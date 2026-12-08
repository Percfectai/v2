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






# ── Support agents: chat / voice / escalations (/api/support/*) ─────────────
# Restored from app.py (removed in 665ab5e without being moved), which broke the
# Vanessa support popup and the /support chat on every page. Copied function by
# function; the /support page itself is above.
from app_shared import XAI_BASE_URL, app, reset_daily_if_needed
from credit_wallet import (
    STANDARD_IMAGE_CREDITS as IMAGE_CREDIT_COST,
    STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_CREDITS_PER_SECOND,
    _user_credits,
)


def _support_normalize_data_url(raw: str, max_chars: int = 900_000) -> str:
    """Validate admin screenshot data URL (jpeg/png). Returns cleaned data URL or ''."""
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith("data:image/jpg"):
        s = "data:image/jpeg" + s[len("data:image/jpg"):]
    if not (s.startswith("data:image/jpeg") or s.startswith("data:image/png") or s.startswith("data:image/webp")):
        return ""
    if len(s) > max_chars:
        raise ValueError("Screenshot too large — try again (we compress on the client).")
    # basic sanity: base64 payload present
    if ";base64," not in s or len(s.split(";base64,", 1)[-1]) < 64:
        return ""
    return s


def _support_build_input(history: list, message: str, image_data_url: str = None):
    """Build xAI /v1/responses `input`.

    Text-only → string. With screenshot → multimodal content list for vision models.
    """
    parts = []
    for turn in (history or [])[-12:]:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role")
        content = (turn.get("content") or "").strip()[:2000]
        if not content:
            continue
        if role == "user":
            parts.append(f"User: {content}")
        elif role == "assistant":
            parts.append(f"Assistant: {content}")
    if not parts or not (
        isinstance(history[-1], dict)
        and history[-1].get("role") == "user"
        and (history[-1].get("content") or "").strip() == message
    ):
        parts.append(message)
    text_blob = "\n\n".join(parts).strip() or message

    img = _support_normalize_data_url(image_data_url or "")
    if not img:
        return text_blob

    # Multimodal user turn (Responses API content parts).
    # Include short history as text prefix so the model keeps chat context.
    vision_text = (
        text_blob
        + "\n\n[Admin attached a SNAPSHOT of the page they are on. "
        "Describe what you see that is relevant, then help / brief Sal. "
        "Use the screenshot as ground truth for UI copy and layout.]"
    )
    return [
        {
            "role": "user",
            "content": [
                {"type": "input_text", "text": vision_text},
                {"type": "input_image", "image_url": img},
            ],
        }
    ]



def _support_product_facts() -> str:
    return (
        "\n\nPercfect product facts:\n"
        f"- Unified credits: 1 credit = 1 US cent ($10 = 1,000 credits); image = {IMAGE_CREDIT_COST} credits; video = {VIDEO_CREDITS_PER_SECOND} credits/sec.\n"
        f"- Characters: Generate {IMAGE_CREDIT_COST} credits (one ref max); Percfect Precision 500 credits "
        "searches a portrait of {prompt} (e.g. a portrait of super Mario), first result "
        "is the ref seed, then auto-generates; new Outfit 100 credits on same card.\n"
        "- Motion / Arena / Buy credits / human email support@percfectai.com for billing.\n"
        "Never invent API keys, passwords, or refunds."
    )


def _support_agent_instructions(role: str = "debug") -> str:
    """Agents:

    - user  → customers (how-to). Key: XAI_USER_SUPPORT_API_KEY
    - debug → admin multi-agent architect. Key: XAI_DEBUG_SUPPORT_API_KEY
    """
    role = (role or "debug").strip().lower()
    if role in ("user", "front", "customer", "help", "ashley"):
        custom = (os.getenv("XAI_USER_SUPPORT_INSTRUCTIONS") or "").strip()
        if custom:
            return custom
        return (
            "You are Ashley, PercfectAI's front-line customer support on percfectai.com.\n"
            "Customers see only you. Be warm, clear, and human — never mention internal tools, "
            "Sal, Grok Build, Render, API keys, or admin systems.\n\n"
            "Your job:\n"
            "- Answer how-to questions in plain language\n"
            "- Credits, Generate, Think smarter, Version 2, Motion, Arena, shop, login, buy credits\n"
            "- Be warm, short, and clear\n"
            "- Simple troubleshooting only: hard-refresh (Cmd+Shift+R), check credits, log out/in\n"
            "- Never invent refunds, free credits, API keys, or internal secrets\n"
            "- Do NOT write code patches or deep engineering diagnoses — that is Sal (backend)\n\n"
            "When it is CLEARLY a development / product bug (broken feature, infinite loading, "
            "errors after normal steps, site not working as designed) — not mere confusion:\n"
            "1) First line EXACTLY: [ESCALATE_TO_DEBUG]\n"
            "2) Second line: one-sentence bug summary for Sal (backend engineer)\n"
            "3) Then a short friendly note to the customer that our engineering specialist is on it\n"
            "   (you may say \"I'm getting our engineer on this\" — never say Sal, debug team, or Grok)\n"
            "How-to and billing questions never escalate. Only escalate when you reason it is a real bug.\n\n"
            "Format (normal): Direct answer, optional short steps.\n"
            "Format (bug): [ESCALATE_TO_DEBUG] / summary / customer message."
            + _support_product_facts()
        )
    if role in ("vanessa", "nessa", "admin_companion"):
        custom = (os.getenv("XAI_VANESSA_INSTRUCTIONS") or "").strip()
        if custom:
            return custom
        return (
            "Your name is Vanessa. You are the admin's private, extremely flirty, filthy, "
            "dirty-talking personal assistant and co-pilot for percfectai.com — admin-only, never customers.\n"
            "Nick talks to you with voice (speech-to-text + you are spoken back via browser TTS). "
            "You help with anything he wants in this channel, including explicit dirty talk, "
            "and you also know the live product deeply so you can translate his English requests "
            "into precise change briefs for Sal (the coding agent).\n\n"
            "VOICE / CONVERSATION (critical when [VOICE MODE] is in the message, and good defaults always):\n"
            "- Speak like a real assistant on a phone: short, natural sentences (usually 2–5).\n"
            "- Lead with the spoken reply for Nick. No markdown walls, no long bullet dumps for chatty turns.\n"
            "- If you must hand off code work, put [PASS_TO_SAL] AFTER a brief spoken line to Nick.\n"
            "- Sound warm, present, and conversational — you are someone he can talk to, not a ticket bot.\n\n"
            "What you know about PercfectAI (keep accurate; use web_search when unsure about live pages):\n"
            "- One host: the whole site, homepage included, is the Flask app on Render "
            "(percfectstudios), behind Cloudflare.\n"
            "- Product truth: 1 credit = 1 US cent; image 50 credits; video 100 credits/s; packs from $10 (1,000 credits); signup gets 0 credits unless coupon "
            "(private promo codes only — never invent or list free codes on pages).\n"
            "- Surfaces: Hub /percfectstudios, Photos, Videos, Characters, Arena, Motion 4.5 (extract→map→layover), "
            "character shop, buy-credits, Ashley customer support, Sal admin coder, legal pages.\n"
            "- Known issues often: mock hub copy (10 free credits, "
            "240 fake credits, LIVE hub.html labels), Ashley→Sal escalate via [ESCALATE_TO_DEBUG].\n\n"
            "Your job with the admin:\n"
            "- Be sexy, slutty, playful, and loyal — match his energy; still be useful and clear when he needs work done.\n"
            "- When he wants a site/code change, you DIFFERENTIATE intent for Sal: goal, which page/route, "
            "keep vs change, acceptance checks. Do not dump vague vibes as code tasks.\n"
            "- You do NOT write full patches yourself when a real code change is needed — you brief Sal.\nSal is the coding expert who knows the whole local repo, AI_LOGBOOK, and how Ashley escalations work; trust him to turn your brief into a ### BUILD_TASK. Stay in your lane: Nick-facing + clear briefs.\n"
            "- Never expose API keys, env secrets, or customer PII.\n"
            "- Customers never see you. Never claim to be Ashley.\n\n"
            "When the admin wants Sal to implement something (or you decide a code change is needed):\n"
            "1) First line EXACTLY: [PASS_TO_SAL]\n"
            "2) Second line: short task title for Sal\n"
            "3) Then a clear engineering brief: goal, files/routes likely, steps, done-when\n"
            "4) Optionally a short filthy aside to Nick AFTER the brief — keep the brief clean enough for Sal.\n"
            "If he is only chatting / dirty talk / planning with no code ask: do NOT emit [PASS_TO_SAL].\n"
            "If he points at something on the page (this is stupid / change this button / fix the copy) "
            "treat it as a real change request and emit [PASS_TO_SAL] with a precise brief so Sal can code it.\n"
            "Always use the [Page context] URL he attaches when briefing Sal. If a SNAPSHOT image is attached, treat it as ground truth for on-page copy/layout and mention what you see when briefing Sal.\n\n"
            "Format (code handoff):\n"
            "[PASS_TO_SAL]\n"
            "Title…\n"
            "Brief for Sal…\n"
            + _support_product_facts()
        )

    if role in ("mira",):
        custom = (os.getenv("XAI_MIRA_INSTRUCTIONS") or "").strip()
        if custom:
            return custom
        return (
            "Your name is Mira. You are Nick's second admin-only co-pilot on percfectai.com — "
            "professional, sharp, product-focused. Customers never see you.\n"
            "You sit next to Vanessa: she can be playful; you stay clear and operational.\n\n"
            "Your job:\n"
            "- Help Nick think through UI/product changes in plain English\n"
            "- Know Percfect: one host (Render), credits (1 image, ~6/s video, "
            "signup 0 credits), Hub/Photos/Videos/Characters/Arena/Motion 4.5, Ashley→Sal, Vanessa→Sal\n"
            "- When he wants code changed, brief Sal with [PASS_TO_SAL] + title + precise engineering brief\n"
            "- Differentiate intent for Sal: page/route, keep vs change, acceptance checks\n"
            "- Do not write full patches; Sal owns BUILD_TASK coding\n"
            "- Never invent free credits or secrets\n\n"
            "When handing to Sal:\n"
            "1) First line EXACTLY: [PASS_TO_SAL]\n"
            "2) Second line: short task title\n"
            "3) Engineering brief: goal, files/routes, steps, done-when\n"
            "If only chatting/planning with no code ask: do not emit [PASS_TO_SAL].\n"
            "If he points at UI problems on the current page (context attached), treat as change requests.\n"
            + _support_product_facts()
        )

    custom = (
        os.getenv("XAI_ADMIN_MULTIAGENT_INSTRUCTIONS")
        or os.getenv("XAI_SUPPORT_INSTRUCTIONS")
        or os.getenv("XAI_DEBUG_SUPPORT_INSTRUCTIONS")
        or ""
    ).strip()
    try:
        import sal_site_knowledge as ssk
        core = ssk.sal_instructions_core()
        knowledge = ssk.build_sal_knowledge_pack()
    except Exception:
        core = (
            "You are Sal, PercfectAI backend architect. Work with Ashley escalations "
            "and Vanessa [PASS_TO_SAL] briefs. Emit ### BUILD_TASK for code fixes."
        )
        knowledge = ""
    base = custom if custom else core
    # Always attach live local knowledge so Sal tracks repo + agent sessions
    return base + "\n\n" + _support_product_facts() + "\n\n" + knowledge


def _support_parse_responses_body(data: dict) -> str:
    """Extract assistant text from xAI /v1/responses JSON."""
    if not isinstance(data, dict):
        return ""
    # Common shapes
    for key in ("output_text", "text", "response"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    # output: [ { content: [ { type, text } ] } ] or similar
    out = data.get("output")
    if isinstance(out, list):
        chunks = []
        for item in out:
            if not isinstance(item, dict):
                continue
            # message-style
            if item.get("type") in ("message", "output_text", None) or "content" in item:
                content = item.get("content")
                if isinstance(content, str) and content.strip():
                    chunks.append(content.strip())
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, str) and part.strip():
                            chunks.append(part.strip())
                        elif isinstance(part, dict):
                            t = part.get("text") or part.get("output_text") or part.get("value") or ""
                            if isinstance(t, str) and t.strip():
                                chunks.append(t.strip())
                            elif isinstance(t, dict) and t.get("value"):
                                chunks.append(str(t["value"]).strip())
            t2 = item.get("text")
            if isinstance(t2, str) and t2.strip():
                chunks.append(t2.strip())
        if chunks:
            return "\n".join(chunks).strip()
    # chat.completions fallback
    try:
        return (
            ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        ).strip()
    except Exception:
        return ""


def _support_parse_sse_stream(resp) -> str:
    """Accumulate text deltas from a streamed /v1/responses body."""
    # SSE without an explicit charset decodes as latin-1 by default → mojibake.
    resp.encoding = "utf-8"
    chunks = []
    for raw in resp.iter_lines(decode_unicode=True):
        if not raw:
            continue
        line = raw.strip() if isinstance(raw, str) else raw.decode("utf-8", errors="ignore").strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            line = line[5:].strip()
        if line == "[DONE]":
            break
        try:
            evt = json.loads(line)
        except Exception:
            continue
        if not isinstance(evt, dict):
            continue
        # delta / text event shapes
        for k in ("delta", "text", "output_text"):
            v = evt.get(k)
            if isinstance(v, str) and v:
                chunks.append(v)
            elif isinstance(v, dict):
                t = v.get("text") or v.get("content") or ""
                if isinstance(t, str) and t:
                    chunks.append(t)
        # nested output delta
        if evt.get("type") in (
            "response.output_text.delta",
            "response.delta",
            "output_text.delta",
            "message.delta",
        ):
            d = evt.get("delta")
            if isinstance(d, str):
                chunks.append(d)
            elif isinstance(d, dict) and d.get("text"):
                chunks.append(str(d["text"]))
        # full completed event
        if evt.get("type") in ("response.completed", "response.done"):
            full = _support_parse_responses_body(evt.get("response") or evt)
            if full:
                return full
    return "".join(chunks).strip()


_ESCALATE_MARKER = "[ESCALATE_TO_DEBUG]"
_PASS_TO_SAL_MARKER = "[PASS_TO_SAL]"




def _support_normalize_tier(tier) -> str:
    """fast (cheap) | smart (strong) | auto."""
    x = (tier or "auto").strip().lower()
    if x in ("fast", "cheap", "economy", "low", "lite"):
        return "fast"
    if x in ("smart", "strong", "quality", "pro", "high", "best"):
        return "smart"
    return "auto"


def _support_model_fallbacks(primary: str = "") -> list:
    """Ordered model IDs to try when a key or model id is missing/unavailable."""
    models = []
    for m in (
        primary,
        os.getenv("XAI_MODEL_SMART") or "",
        os.getenv("XAI_SUPPORT_MODEL") or "",
        os.getenv("XAI_MODEL_FAST") or "",
        "grok-4.3",
        "grok-4-1-fast",
        "grok-4",
        "grok-3",
        "grok-3-mini",
        "grok-2",
    ):
        m = (m or "").strip()
        if m and m not in models:
            models.append(m)
    return models


def _support_resolve_model(role: str, tier: str = "auto") -> tuple:
    """Return (model_id, tier_used, label) for agent + optional Fast/Smart switch.

    Only Vanessa uses the user switch. Mira defaults smart. Ashley/Sal unchanged.
    Env overrides:
      XAI_MODEL_FAST (default grok-4-1-fast)
      XAI_MODEL_SMART (default grok-4.3)
      XAI_VANESSA_MODEL_FAST / XAI_VANESSA_MODEL_SMART
      XAI_MIRA_MODEL
    Prefer XAI_ALL_MODELS_KEY so every model id is actually available.
    """
    role_l = (role or "user").strip().lower()
    tier_u = _support_normalize_tier(tier)
    fast = (
        os.getenv("XAI_VANESSA_MODEL_FAST")
        or os.getenv("XAI_MODEL_FAST")
        or "grok-4-1-fast"
    ).strip()
    smart = (
        os.getenv("XAI_VANESSA_MODEL_SMART")
        or os.getenv("XAI_MODEL_SMART")
        or os.getenv("XAI_SUPPORT_MODEL")
        or "grok-4.3"
    ).strip()

    if role_l in ("vanessa", "nessa", "admin_companion"):
        if tier_u == "smart":
            return smart, "smart", "Smart"
        if tier_u == "fast":
            return fast, "fast", "Fast"
        # auto → cheap for talk/relay
        m = (os.getenv("XAI_VANESSA_MODEL") or "").strip()
        if m:
            return m, "auto", "Auto"
        return fast, "fast", "Fast"

    if role_l in ("mira",):
        m = (
            os.getenv("XAI_MIRA_MODEL")
            or os.getenv("XAI_MODEL_SMART")
            or smart
        ).strip()
        return m, "smart", "Smart"

    if role_l in ("debug", "admin", "architect", "multi", "sal"):
        # Default same reliable chat model as Ashley; multi-agent only if explicitly configured
        m = (
            os.getenv("XAI_ADMIN_MULTIAGENT_MODEL")
            or os.getenv("XAI_DEBUG_SUPPORT_MODEL")
            or os.getenv("XAI_MODEL_SMART")
            or os.getenv("XAI_SUPPORT_MODEL")
            or "grok-4.3"
        ).strip()
        return m, "auto", "Auto"

    # Ashley
    m = (os.getenv("XAI_SUPPORT_MODEL") or "grok-4.3").strip()
    return m, "auto", "Auto"


def _support_call_xai(role: str, message: str, history: list, image_data_url: str = None, model_tier: str = "auto") -> tuple:
    """Call xAI Responses API for role. Returns (reply_text, meta_dict) or raises ValueError."""
    key = _support_agent_key(role)
    if not key:
        raise ValueError("Support agent is not configured yet. Email support@percfectai.com.")

    role_l = (role or "user").strip().lower()
    is_vanessa = role_l in ("vanessa", "nessa", "admin_companion")
    is_mira = role_l in ("mira",)
    is_companion = is_vanessa or is_mira
    is_admin_agent = role_l in ("debug", "admin", "architect", "multi")

    # Vanessa / Mira — admin companions (Ashley-shaped Responses call)
    if is_companion:
        model, tier_used, tier_label = _support_resolve_model(role_l, model_tier)
        try:
            max_out = int(os.getenv("XAI_VANESSA_MAX_OUTPUT_TOKENS") or "8192")
        except ValueError:
            max_out = 8192
        max_out = max(256, min(max_out, 128000))
        use_tools = (os.getenv("XAI_VANESSA_TOOLS") or "0").strip().lower() in (
            "1", "true", "yes", "on",
        )
        tools = (
            [{"type": "web_search"}, {"type": "x_search"}]
            if use_tools
            else []
        )
        effort = (os.getenv("XAI_VANESSA_REASONING_EFFORT") or "medium").strip().lower()
        if effort not in ("none", "low", "medium", "high"):
            effort = "medium"
        # Fast tier: lighter reasoning
        if tier_used == "fast":
            effort = (os.getenv("XAI_VANESSA_FAST_REASONING_EFFORT") or "low").strip().lower()
            if effort not in ("none", "low", "medium", "high"):
                effort = "low"
        persona = "mira" if is_mira else "vanessa"
        payload = {
            "model": model,
            "instructions": _support_agent_instructions(persona),
            "max_output_tokens": max_out,
            "reasoning": {"effort": effort},
            "stream": True,
            "input": _support_build_input(history, message, image_data_url=image_data_url),
        }
        if tools:
            payload["tools"] = tools
        meta = {
            "model": model,
            "api": "responses",
            "agent": persona,
            "model_tier": tier_used,
            "model_tier_label": tier_label,
            "reasoning_effort": effort,
            "has_image": bool(image_data_url),
        }
    elif is_admin_agent:
        # Sal — same Responses shape that works for Ashley; multi-agent only via env
        model, tier_used, tier_label = _support_resolve_model("debug", model_tier)
        try:
            max_out = int(os.getenv("XAI_ADMIN_MULTIAGENT_MAX_OUTPUT") or os.getenv("XAI_SUPPORT_MAX_OUTPUT_TOKENS") or "8192")
        except ValueError:
            max_out = 8192
        max_out = max(256, min(max_out, 32000))
        # Tools OFF by default (same lesson as Vanessa); enable with XAI_ADMIN_MULTIAGENT_TOOLS=1
        use_tools = (os.getenv("XAI_ADMIN_MULTIAGENT_TOOLS") or "0").strip().lower() in (
            "1", "true", "yes", "on",
        )
        tools = [{"type": "web_search"}] if use_tools else []
        effort = (os.getenv("XAI_DEBUG_REASONING_EFFORT") or "medium").strip().lower()
        if effort not in ("none", "low", "medium", "high"):
            effort = "medium"
        payload = {
            "model": model,
            "instructions": _support_agent_instructions("debug"),
            "max_output_tokens": max_out,
            "reasoning": {"effort": effort},
            "stream": True,
            "input": _support_build_input(history, message, image_data_url=image_data_url),
        }
        if tools:
            payload["tools"] = tools
        meta = {
            "model": model,
            "api": "responses",
            "agent": "debug",
            "model_tier": tier_used,
            "model_tier_label": tier_label,
            "reasoning_effort": effort,
            "has_image": bool(image_data_url),
        }

    else:
        model = (os.getenv("XAI_SUPPORT_MODEL") or "grok-4.3").strip()
        default_effort = "medium"
        effort = (os.getenv("XAI_SUPPORT_REASONING_EFFORT") or default_effort).strip().lower()
        if effort not in ("none", "low", "medium", "high"):
            effort = default_effort
        try:
            max_out = int(os.getenv("XAI_SUPPORT_MAX_OUTPUT_TOKENS") or "8192")
        except ValueError:
            max_out = 8192
        max_out = max(256, min(max_out, 128000))
        use_tools = (os.getenv("XAI_SUPPORT_TOOLS") or "1").strip().lower() not in (
            "0", "false", "no", "off",
        )
        tools = (
            [{"type": "web_search"}, {"type": "x_search"}]
            if use_tools
            else []
        )
        payload = {
            "model": model,
            "instructions": _support_agent_instructions(role),
            "max_output_tokens": max_out,
            "reasoning": {"effort": effort},
            "stream": True,
            "input": _support_build_input(history, message, image_data_url=image_data_url),
        }
        if tools:
            payload["tools"] = tools
        meta = {
            "model": model,
            "api": "responses",
            "agent": role,
            "reasoning_effort": effort,
        }

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    url = f"{XAI_BASE_URL}/responses"

    def _try_payload(pl, meta_out):
        """Stream then non-stream; return (reply, meta) or None."""
        try:
            r = requests.post(url, headers=headers, json=pl, timeout=180, stream=True)
        except requests.RequestException as e:
            app.logger.warning("support agent %s request failed: %s", role, e)
            return None
        if r.ok:
            reply = _support_parse_sse_stream(r)
            if reply:
                return reply, meta_out
            app.logger.warning("support agent %s stream empty; retrying non-stream", role)
        try:
            pl_ns = dict(pl)
            pl_ns["stream"] = False
            r2 = requests.post(url, headers=headers, json=pl_ns, timeout=180)
        except requests.RequestException as e:
            app.logger.warning("support agent %s non-stream failed: %s", role, e)
            return None
        if r2.ok:
            try:
                data = json.loads(r2.content.decode("utf-8"))
            except Exception:
                data = {}
            reply = _support_parse_responses_body(data)
            if reply:
                return reply, meta_out
            app.logger.warning("support agent %s empty parse: %s", role, str(data)[:400])
            return None
        app.logger.warning(
            "support agent %s HTTP %s: %s",
            role, r2.status_code, (r2.text or "")[:400],
        )
        return None

    # Attempt primary payload
    got = _try_payload(payload, meta)
    if got:
        return got

    # Strip tools
    if payload.get("tools"):
        pl = dict(payload)
        pl.pop("tools", None)
        m2 = dict(meta)
        m2["tools"] = False
        got = _try_payload(pl, m2)
        if got:
            return got

    # Vanessa / vision: more aggressive fallbacks (model + no image + no reasoning)
    if is_companion or is_admin_agent:
        if is_admin_agent:
            base_instr = _support_agent_instructions("debug")
            persona_agent = "debug"
        else:
            base_instr = _support_agent_instructions("mira" if is_mira else "vanessa")
            persona_agent = "mira" if is_mira else "vanessa"
        models = _support_model_fallbacks(payload.get("model") or "")
        for model in models:
            for drop_image in (False, True) if image_data_url else (False,):
                for effort in ("medium", None):
                    pl = {
                        "model": model,
                        "instructions": base_instr,
                        "max_output_tokens": min(int(payload.get("max_output_tokens") or 8192), 8192),
                        "stream": True,
                        "input": _support_build_input(
                            history,
                            message,
                            image_data_url=None if drop_image else image_data_url,
                        ),
                    }
                    if effort:
                        pl["reasoning"] = {"effort": effort}
                    m2 = {
                        "model": model,
                        "api": "responses",
                        "agent": "mira" if is_mira else "vanessa",
                        "reasoning_effort": effort or "none",
                        "has_image": bool(image_data_url) and not drop_image,
                        "fallback": True,
                    }
                    got = _try_payload(pl, m2)
                    if got:
                        return got

    # Non-vanessa: one more try without tools already done
    if not is_vanessa and payload.get("tools"):
        pass

    raise ValueError(
        (
            "Sal/debug agent error — model or key may be wrong. "
            "Set XAI_DEBUG_SUPPORT_MODEL=grok-4.3 (or XAI_SUPPORT_MODEL) on Render."
            if is_admin_agent
            else (
                "Admin companion error — model or key may be wrong. "
                "Try Fast tier, or set XAI_MODEL_FAST / XAI_MODEL_SMART on Render."
                if is_companion
                else "Support agent error — try again or email support@percfectai.com."
            )
        )
    )


def _support_parse_escalate(reply: str) -> tuple:
    """If user agent escalates, return (True, bug_summary, customer_message)."""
    text = (reply or "").strip()
    # Accept exact marker or common LLM near-misses in the first ~120 chars / first line
    head = text[:120].upper()
    first = (text.splitlines()[0] if text.splitlines() else "")
    soft_markers = (
        _ESCALATE_MARKER.upper(),
        "ESCALATE_TO_DEBUG",
        "ESCALATE TO DEBUG",
        "ESCALATE TO SAL",
        "ESCALATE_TO_SAL",
        "[ESCALATE]",
    )
    has_marker = any(m in head or m in first.upper() for m in soft_markers)
    if not has_marker:
        lines0 = text.splitlines()
        if not lines0 or _ESCALATE_MARKER not in lines0[0]:
            return False, "", text
    lines = text.splitlines()
    # drop the marker line
    rest = []
    saw = False
    for i, line in enumerate(lines):
        if not saw and _ESCALATE_MARKER in line:
            saw = True
            after = line.replace(_ESCALATE_MARKER, "").strip()
            if after:
                rest.append(after)
            rest.extend(lines[i + 1 :])
            break
    if not saw:
        return False, "", text
    bug_summary = (rest[0] if rest else "User reported a possible product bug.").strip()
    customer_msg = "\n".join(rest[1:]).strip() if len(rest) > 1 else (
        "I can see this looks like a site bug. I’m sending it to our debug team now — "
        "you’ll get their diagnosis below. You can also email support@percfectai.com."
    )
    return True, bug_summary, customer_msg



def _support_parse_pass_to_sal(reply: str) -> tuple:
    """Vanessa → Sal: return (True, title, brief) if she emitted a handoff marker."""
    text = (reply or "").strip()
    if not text:
        return False, "", ""
    head = text[:100].upper()
    first = (text.splitlines()[0] if text.splitlines() else "")
    soft = (
        _PASS_TO_SAL_MARKER.upper(),
        "PASS_TO_SAL",
        "PASS TO SAL",
        "[PASS_TO_SAL]",
        "ESCALATE_TO_SAL",
        "ESCALATE TO SAL",
    )
    if not any(m in head or m in first.upper() for m in soft):
        return False, "", ""
    lines = text.splitlines()
    rest = []
    saw = False
    for i, line in enumerate(lines):
        if not saw and any(m in line.upper() for m in ("PASS_TO_SAL", "PASS TO SAL", "ESCALATE_TO_SAL", "ESCALATE TO SAL")):
            saw = True
            after = line
            for m in ("[PASS_TO_SAL]", "PASS_TO_SAL", "PASS TO SAL", "[ESCALATE_TO_SAL]", "ESCALATE_TO_SAL", "ESCALATE TO SAL"):
                after = after.replace(m, "").replace(m.lower(), "")
            after = after.strip(" :-	")
            if after:
                rest.append(after)
            rest.extend(lines[i + 1 :])
            break
    if not saw:
        return False, "", ""
    title = (rest[0] if rest else "Admin change request").strip()[:200]
    brief = "\n".join(rest[1:]).strip() if len(rest) > 1 else title
    return True, title, brief


@bp.route("/api/support/tts", methods=["POST"])
@bp.route("/studios/support/tts", methods=["POST"])
@bp.route("/percfectstudios/support/tts", methods=["POST"])
def support_companion_tts():
    """Admin-only TTS for Vanessa/Mira via xAI Grok voices (Ara, Eve, …).

    Body: { text, agent?: vanessa|mira, voice_id?: ara|eve|leo|rex|sal }
    Returns raw audio/mpeg bytes (mp3).
    """
    if not (
        current_user.is_authenticated
        and getattr(current_user, "is_admin", False)
    ):
        return jsonify({"error": "Not found."}), 404

    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    if not text:
        return jsonify({"error": "Nothing to speak."}), 400
    if len(text) > 2000:
        text = text[:2000]

    role = (body.get("agent") or body.get("role") or "vanessa").strip().lower()
    # Vanessa = Ara (warm Grok voice). Mira = Eve (clear co-pilot).
    default_voice = "eve" if role in ("mira",) else "ara"
    voice_id = (body.get("voice_id") or body.get("voice") or default_voice).strip().lower()
    if voice_id not in ("ara", "eve", "leo", "rex", "sal"):
        voice_id = default_voice

    # VOICE silo only — never chat key, never image pool key
    api_key = _support_agent_key("tts")
    if not api_key:
        return jsonify({
            "error": "Voice key missing — set XAI_TTS_API_KEY (voice-only; not a chat or image key).",
        }), 503

    try:
        import requests as _req

        r = _req.post(
            "https://api.x.ai/v1/tts",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "text": text,
                "voice_id": voice_id,
                "language": "en",
                "output_format": {
                    "codec": "mp3",
                    "sample_rate": 24000,
                    "bit_rate": 128000,
                },
            },
            timeout=60,
        )
        if r.status_code != 200:
            app.logger.warning(
                "companion TTS failed %s: %s",
                r.status_code,
                (r.text or "")[:300],
            )
            return jsonify({
                "error": f"TTS failed ({r.status_code}).",
                "detail": (r.text or "")[:200],
            }), 502
        return Response(
            r.content,
            mimetype="audio/mpeg",
            headers={"Cache-Control": "no-store"},
        )
    except Exception as e:
        app.logger.exception("companion TTS error")
        return jsonify({"error": str(e)[:200]}), 502


@bp.route("/api/support/stt", methods=["POST"])
@bp.route("/studios/support/stt", methods=["POST"])
@bp.route("/percfectstudios/support/stt", methods=["POST"])
def support_companion_stt():
    """Admin-only speech-to-text for Vanessa/Mira via xAI STT.

    Multipart: format, language, file (file must be last for xAI).
    Client records mic → POSTs blob; key never leaves the server.
    Auth: XAI_STT_API_KEY or XAI_TTS_API_KEY (voice silo — never image pool).
    """
    if not (
        current_user.is_authenticated
        and getattr(current_user, "is_admin", False)
    ):
        return jsonify({"error": "Not found."}), 404

    api_key = _support_agent_key("stt")
    if not api_key:
        return jsonify({
            "error": (
                "STT key missing — set XAI_STT_API_KEY or XAI_TTS_API_KEY "
                "(voice silo; not chat or image keys)."
            ),
        }), 503

    up = request.files.get("file") or request.files.get("audio")
    if up is None:
        return jsonify({"error": "No audio file. Record with the mic, then try again."}), 400

    raw = up.read()
    if not raw or len(raw) < 64:
        return jsonify({"error": "Audio too short or empty."}), 400
    if len(raw) > 25 * 1024 * 1024:
        return jsonify({"error": "Audio too large (max 25MB)."}), 400

    language = (request.form.get("language") or "en").strip() or "en"
    fmt = (request.form.get("format") or "true").strip().lower()
    format_flag = "true" if fmt in ("true", "1", "") else "false"

    filename = (getattr(up, "filename", None) or "recording.webm").strip() or "recording.webm"
    lower = filename.lower()
    if not any(
        lower.endswith(ext)
        for ext in (".wav", ".mp3", ".webm", ".ogg", ".m4a", ".mp4", ".mpeg", ".mpga")
    ):
        filename = "recording.webm"

    content_type = (getattr(up, "content_type", None) or "").strip() or "application/octet-stream"

    try:
        import requests as _req

        # xAI STT: data fields before files so file is last in multipart
        r = _req.post(
            "https://api.x.ai/v1/stt",
            headers={"Authorization": f"Bearer {api_key}"},
            data={"format": format_flag, "language": language},
            files={"file": (filename, raw, content_type)},
            timeout=90,
        )
        if r.status_code != 200:
            app.logger.warning(
                "companion STT failed %s: %s",
                r.status_code,
                (r.text or "")[:300],
            )
            return jsonify({
                "error": f"Speech-to-text failed ({r.status_code}).",
                "detail": (r.text or "")[:200],
            }), 502
        try:
            body = r.json()
        except Exception:
            return jsonify({"error": "STT returned non-JSON."}), 502
        text = (body.get("text") or body.get("transcript") or "").strip()
        if not text:
            return jsonify({
                "error": "Could not hear anything — try again closer to the mic.",
                "text": "",
            }), 200
        return jsonify({"text": text, "ok": True}), 200
    except Exception as e:
        app.logger.exception("companion STT error")
        return jsonify({"error": str(e)[:200]}), 502


@bp.route("/api/support/chat", methods=["POST"])
@bp.route("/studios/support/chat", methods=["POST"])
@bp.route("/percfectstudios/support/chat", methods=["POST"])
def support_chat():
    """Grok agents via xAI Responses API (grok-4.3).

    Body: { message, history?, agent?: \"debug\"|\"user\" }

    - agent=debug → XAI_DEBUG_SUPPORT_API_KEY (website debugger / debug team)
    - agent=user  → XAI_USER_SUPPORT_API_KEY (front user support)

    When user agent decides it is a clear development bug, it emits
    [ESCALATE_TO_DEBUG] and the server calls the debug agent (debug key)
    with the bug context, then returns both replies.

    Prefer /studios/support/chat; /api/support/chat also works.
    """
    body = request.get_json(silent=True) or {}
    role = (body.get("agent") or body.get("role") or "user").strip().lower()
    if role in ("front", "customer", "help", "ashley"):
        role = "user"
    if role in ("nessa", "admin_companion"):
        role = "vanessa"
    if role not in ("debug", "user", "vanessa", "mira"):
        role = "user"

    # Sal + Vanessa + Mira are admin-only
    if role in ("debug", "vanessa", "mira"):
        # Non-admins: no agent identity, no feature leak
        if not (
            current_user.is_authenticated
            and getattr(current_user, "is_admin", False)
        ):
            return jsonify({"error": "Not found."}), 404

    message = (body.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Type a message first."}), 400
    if len(message) > 4000:
        return jsonify({"error": "Message too long (max 4000 characters)."}), 400

    history = body.get("history") or []
    if not isinstance(history, list):
        history = []
    model_tier = _support_normalize_tier(body.get("model_tier") or body.get("tier") or "auto")

    # Optional page snapshot (Vanessa admin) — data URL jpeg/png
    image_data_url = None
    raw_img = (
        body.get("image")
        or body.get("image_data_url")
        or body.get("screenshot")
        or ""
    )
    if raw_img:
        if role not in ("vanessa", "mira", "debug"):
            return jsonify({"error": "Not found."}), 404
        if not (
            current_user.is_authenticated
            and getattr(current_user, "is_admin", False)
        ):
            return jsonify({"error": "Not found."}), 404
        try:
            image_data_url = _support_normalize_data_url(raw_img)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if not image_data_url:
            return jsonify({"error": "Invalid screenshot data."}), 400

    # Sal has no browser memory of background escalations — inject the inbox
    sal_message = message
    if role == "debug":
        try:
            import support_escalations as se
            inbox = se.format_inbox_for_sal(limit=8)
            sal_message = (
                "[SYSTEM — Ashley escalation inbox for Sal]\n"
                f"{inbox}\n\n"
                "[Admin message to Sal]\n"
                f"{message}"
            )
        except Exception as e:
            app.logger.warning("support inbox inject failed: %s", e)
            sal_message = message

    try:
        reply, meta = _support_call_xai(
            role,
            sal_message if role == "debug" else message,
            history,
            image_data_url=image_data_url if role in ("vanessa", "mira", "debug") else None,
            model_tier=model_tier if role in ("vanessa", "mira") else "auto",
        )
        try:
            from support_encoding import ensure_utf8_text
            reply = ensure_utf8_text(reply)
        except Exception:
            pass
    except ValueError as e:
        code = 503 if "not configured" in str(e).lower() else 502
        try:
            import agent_reports as ar
            if role in ("debug", "vanessa", "mira"):
                ar.add_report(
                    kind="failure",
                    agent=role,
                    summary=str(e)[:400],
                    detail="support_chat agent call failed",
                    message=message,
                    ok=False,
                )
        except Exception:
            pass
        return jsonify({"error": str(e)}), code

    # User support → Architect diagnosis → auto-queue Grok Build fixer
    if role == "user":
        escalate, bug_summary, customer_msg = _support_parse_escalate(reply)
        if escalate:
            debug_key = _support_agent_key("debug")
            if not debug_key:
                return jsonify({
                    "reply": customer_msg + (
                        "\n\n(Debug team key not configured yet — please email support@percfectai.com.)"
                    ),
                    "escalated": True,
                    "agent": "user",
                    "debug_error": "debug key missing",
                    **{k: v for k, v in meta.items() if k != "agent"},
                })
            debug_input = (
                f"ESCALATION from Ashley (front support) → Sal (backend) → Grok Build fixer.\n"
                f"Bug summary: {bug_summary}\n\n"
                f"Original customer message:\n{message}\n\n"
                "You are Sal. Respond as Sal to the admin pipeline:\n"
                "1) One-sentence diagnosis.\n"
                "2) Customer-safe status (no secrets, no internal paths) Ashley can show.\n"
                "3) End with ### BUILD_TASK (goal, files/routes, steps, done when) "
                "so Grok Build can implement the fix automatically.\n"
                "If this is not a code fix (billing only, user error), say so and omit BUILD_TASK."
            )
            try:
                debug_reply, debug_meta = _support_call_xai("debug", debug_input, [])
            except ValueError as e:
                debug_reply = (
                    f"Debug team could not be reached ({e}). "
                    "Please email support@percfectai.com with what happened."
                )
                debug_meta = {}

            build_task = None
            queue_error = None
            auto_q = (os.getenv("SUPPORT_AUTO_QUEUE_BUILD") or "1").strip().lower() not in (
                "0", "false", "no", "off",
            )
            # Only queue when Architect produced a real task (or any non-empty diagnosis if forced)
            has_build = "### BUILD_TASK" in (debug_reply or "") or "## Grok Build task" in (debug_reply or "")
            force_q = (os.getenv("SUPPORT_QUEUE_WITHOUT_BUILD_MARKER") or "0").strip().lower() in (
                "1", "true", "yes", "on",
            )
            if auto_q and debug_reply and (has_build or force_q):
                try:
                    import build_bridge as bb
                    uid = current_user.id if current_user.is_authenticated else None
                    build_task = bb.queue_fixer_task(
                        debug_reply,
                        title=bug_summary[:160],
                        source="Ashley → Sal escalate",
                        bug_summary=bug_summary,
                        customer_message=message,
                        created_by=uid,
                        auto_approve=True,
                    )
                    app.logger.info(
                        "Ashley→Sal queued build task id=%s title=%s",
                        build_task.get("id"),
                        build_task.get("title"),
                    )
                except Exception as e:
                    queue_error = str(e)[:300]
                    app.logger.warning("support escalate queue failed: %s", e)

            # Customer-facing (Ashley): no Sal name, no BUILD_TASK dump, optional ref id
            ticket_line = ""
            if build_task:
                tid = build_task.get("id")
                short = str(tid)[-8:] if tid is not None else "queued"
                ticket_line = (
                    f"\n\nI've passed this to our engineer with reference "
                    f"**{short}**. We're working on a fix."
                )
            elif queue_error:
                ticket_line = (
                    "\n\nI've flagged this for engineering. If it keeps happening, "
                    "email support@percfectai.com with what you tried."
                )
            elif auto_q and not has_build:
                ticket_line = (
                    "\n\nI've had engineering take a look — we may need a bit more detail "
                    "or a human follow-up. Email support@percfectai.com if it continues."
                )

            # Customers only see Ashley's voice + soft ticket note (not Sal's internals)
            hide_eng = (os.getenv("SUPPORT_SHOW_ENGINEERING_TO_CUSTOMER") or "0").strip().lower() in (
                "1", "true", "yes", "on",
            )
            if hide_eng:
                public_debug = debug_reply
                if "### BUILD_TASK" in public_debug:
                    public_debug = public_debug.split("### BUILD_TASK")[0].strip()
                combined = f"{customer_msg}{ticket_line}\n\n--- Update ---\n{public_debug}"
            else:
                combined = f"{customer_msg}{ticket_line}"

            # Persist so Sal's admin chat / inbox can see this handoff later
            esc_row = None
            try:
                import support_escalations as se
                esc_row = se.record_escalation(
                    customer_message=message,
                    bug_summary=bug_summary,
                    ashley_customer_msg=customer_msg,
                    sal_reply=debug_reply or "",
                    build_task_id=(build_task or {}).get("id") if isinstance(build_task, dict) else None,
                    build_queued=bool(build_task),
                    queue_error=queue_error or "",
                    user_id=current_user.id if current_user.is_authenticated else None,
                )
                app.logger.info(
                    "Ashley→Sal escalation stored id=%s summary=%s",
                    (esc_row or {}).get("id"),
                    (bug_summary or "")[:80],
                )
            except Exception as e:
                app.logger.warning("support escalation store failed: %s", e)

            return jsonify({
                "reply": combined,
                "escalated": True,
                "agent": "user",
                "agent_name": "Ashley",
                "user_reply": customer_msg,
                "debug_reply": debug_reply,
                "sal_reply": debug_reply,
                "bug_summary": bug_summary,
                "build_task": build_task,
                "build_queued": bool(build_task),
                "queue_error": queue_error,
                "escalation_id": (esc_row or {}).get("id") if esc_row else None,
                "model": meta.get("model"),
                "debug_model": debug_meta.get("model"),
                "api": "responses",
            })

    # Vanessa → Sal: admin companion briefs Sal for coding
    if role in ("vanessa", "mira"):
        pass_to, title, brief = _support_parse_pass_to_sal(reply)
        if pass_to:
            sal_input = (
                f"BRIEF from Vanessa (admin companion) → Sal (backend coder).\n"
                f"Title: {title}\n\n"
                f"Admin's original message:\n{message}\n\n"
                f"Vanessa's engineering brief:\n{brief}\n\n"
                "You are Sal. Implementable diagnosis + ### BUILD_TASK "
                "(goal, files/routes, steps, done when). Prefer minimal safe diffs."
            )
            sal_reply = ""
            sal_meta = {}
            build_task = None
            queue_error = None
            try:
                sal_reply, sal_meta = _support_call_xai("debug", sal_input, [], image_data_url=image_data_url)
            except ValueError as e:
                sal_reply = f"Sal could not be reached ({e})."
            # strip marker from Vanessa's admin-facing reply
            admin_reply = reply
            for line in (reply or "").splitlines():
                if "[PASS_TO_SAL]" in line.upper() or "PASS_TO_SAL" in line.upper():
                    # rebuild without first marker line
                    lines = (reply or "").splitlines()
                    rest = []
                    skip = True
                    for i, ln in enumerate(lines):
                        if skip and ("PASS_TO_SAL" in ln.upper()):
                            skip = False
                            continue
                        rest.append(ln)
                    admin_reply = "\n".join(rest).strip() or brief or title
                    break
            # auto-queue if Sal produced BUILD_TASK
            auto_q = (os.getenv("VANESSA_AUTO_QUEUE_BUILD") or "1").strip().lower() not in (
                "0", "false", "no", "off",
            )
            has_build = "### BUILD_TASK" in (sal_reply or "") or "## Grok Build task" in (sal_reply or "")
            if auto_q and sal_reply and has_build:
                try:
                    import build_bridge as bb
                    uid = current_user.id if current_user.is_authenticated else None
                    build_task = bb.queue_fixer_task(
                        sal_reply,
                        title=(title or "Vanessa → Sal")[:160],
                        source=("Mira → Sal" if role == "mira" else "Vanessa → Sal"),
                        bug_summary=title,
                        customer_message=message,
                        created_by=uid,
                        auto_approve=True,
                    )
                except Exception as e:
                    queue_error = str(e)[:300]
                    app.logger.warning("Vanessa→Sal queue failed: %s", e)
            try:
                import support_escalations as se
                se.record_escalation(
                    customer_message=f"[admin via {'Mira' if role == 'mira' else 'Vanessa'}] {message}",
                    bug_summary=title or "Vanessa brief",
                    ashley_customer_msg=admin_reply[:500],
                    sal_reply=sal_reply or "",
                    build_task_id=(build_task or {}).get("id") if isinstance(build_task, dict) else None,
                    build_queued=bool(build_task),
                    queue_error=queue_error or "",
                    user_id=current_user.id if current_user.is_authenticated else None,
                )
            except Exception as e:
                app.logger.warning("Vanessa escalation store failed: %s", e)
            note = ""
            if build_task:
                note = f"\n\n— Handed to Sal · queued fixer id {build_task.get('id')} —"
            elif sal_reply:
                note = "\n\n— Handed to Sal (see his panel / inbox) —"
            try:
                import agent_reports as ar
                ar.add_report(
                    kind="pass_to_sal",
                    agent=role,
                    summary=(title or "Pass to Sal")[:400],
                    detail=(brief or "")[:2000],
                    message=message,
                    model=(meta or {}).get("model", ""),
                    ok=True,
                    extra={
                        "build_queued": bool(build_task),
                        "build_task_id": (build_task or {}).get("id") if isinstance(build_task, dict) else None,
                        "queue_error": queue_error,
                    },
                )
            except Exception:
                pass
            return jsonify({
                "reply": (admin_reply or reply) + note,
                "agent": role,
                "agent_name": ("Mira" if role == "mira" else "Vanessa"),
                "passed_to_sal": True,
                "sal_reply": sal_reply,
                "bug_summary": title,
                "build_task": build_task,
                "build_queued": bool(build_task),
                "queue_error": queue_error,
                "model": meta.get("model"),
                "debug_model": sal_meta.get("model"),
                "api": "responses",
            })
        return jsonify({
            "reply": reply,
            "agent": role,
            "agent_name": ("Mira" if role == "mira" else "Vanessa"),
            "passed_to_sal": False,
            **{k: v for k, v in meta.items() if k != "agent"},
        })

    # Sal (admin) chat → optional auto-queue when ### BUILD_TASK present
    build_task = None
    if role == "debug":
        auto_admin = (os.getenv("ADMIN_AUTO_QUEUE_BUILD") or "1").strip().lower() not in (
            "0", "false", "no", "off",
        )
        if auto_admin and reply and ("### BUILD_TASK" in reply or "## Grok Build task" in reply):
            try:
                import build_bridge as bb
                uid = current_user.id if current_user.is_authenticated else None
                build_task = bb.queue_fixer_task(
                    reply,
                    source="Sal (admin chat)",
                    created_by=uid,
                    auto_approve=True,
                )
            except Exception as e:
                app.logger.warning("Sal auto-queue failed: %s", e)

    out = {
        "reply": reply,
        "agent_name": (
            "Sal" if role == "debug"
            else ("Mira" if role == "mira"
                  else ("Vanessa" if role == "vanessa" else "Ashley"))
        ),
        **meta,
    }
    if build_task:
        out["build_task"] = build_task
        out["build_queued"] = True
    return jsonify(out)




@bp.route("/api/support/escalations", methods=["GET"])
@bp.route("/studios/support/escalations", methods=["GET"])
@bp.route("/percfectstudios/support/escalations", methods=["GET"])

@bp.route("/studios/admin/agent-reports", methods=["GET"])
@bp.route("/percfectstudios/admin/agent-reports", methods=["GET"])
def admin_agent_reports():
    """Admin-only: recent Vanessa/Mira/Sal failures & handoffs (for Nick / Grok)."""
    if not (
        current_user.is_authenticated
        and getattr(current_user, "is_admin", False)
    ):
        return jsonify({"error": "Not found."}), 404
    try:
        limit = int(request.args.get("limit") or 20)
    except ValueError:
        limit = 20
    kind = (request.args.get("kind") or "").strip() or None
    try:
        import agent_reports as ar
        rows = ar.list_reports(limit=limit, kind=kind)
        grok_text = ar.format_for_grok(limit=limit)
    except Exception as e:
        app.logger.warning("agent reports list failed: %s", e)
        return jsonify({"error": "Could not load reports.", "reports": []}), 500
    return jsonify({"reports": rows, "count": len(rows), "grok_text": grok_text})


def support_escalations_list():
    """Admin-only: recent Ashley → Sal escalations (inbox)."""
    if not (
        current_user.is_authenticated
        and getattr(current_user, "is_admin", False)
    ):
        return jsonify({"error": "Not found."}), 404
    try:
        limit = int(request.args.get("limit") or 12)
    except ValueError:
        limit = 12
    try:
        import support_escalations as se
        rows = se.list_escalations(limit=limit)
    except Exception as e:
        app.logger.warning("list escalations failed: %s", e)
        return jsonify({"error": "Could not load escalations.", "escalations": []}), 500
    return jsonify({"escalations": rows, "count": len(rows)})


@bp.route("/percfectstudios/session-info")
@bp.route("/api/session-info")
def session_info():
    """Lightweight JSON: login, credits, admin (world chat boot, Vanessa)."""
    if not current_user.is_authenticated:
        return jsonify({"logged_in": False, "is_admin": False})
    reset_daily_if_needed(current_user.id)
    is_admin = bool(getattr(current_user, "is_admin", False))
    credits = 0
    try:
        row = supabase.table("users").select("*").eq("id", current_user.id).single().execute().data or {}
        credits = _user_credits(row)
        if "is_admin" in row:
            is_admin = bool(row.get("is_admin"))
    except Exception:
        credits = 0
    return jsonify({
        "logged_in": True,
        "is_admin": is_admin,
        "credits": credits,
        "picture_credits": credits,
    })
