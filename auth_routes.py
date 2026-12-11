"""Auth routes — login, register, password reset, email verification."""
from flask import render_template_string, Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user, login_user, logout_user
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer
import os
import re
import uuid
import datetime
import secrets
import json
import base64
import requests
import hmac
import hashlib
from app_shared import User, _user_tickets, reset_daily_if_needed, supabase


class _RouteRecorder:
    """Collects @route(...) decorations so init_app can register them directly on
    the Flask app with BARE endpoint names (login, register, logout, …). The whole
    site refers to these as url_for("login") / url_for("register") and
    login_manager.login_view = "login"; a real Blueprint would namespace them to
    "auth_routes.login" and break every one of those references."""

    def __init__(self):
        self._rules = []

    def route(self, rule, **options):
        def deco(f):
            self._rules.append((rule, f, options))
            return f
        return deco


bp = _RouteRecorder()


def init_app(app):
    if getattr(app, "_auth_routes_wired", False):
        return
    for rule, view, options in bp._rules:
        options = dict(options)
        endpoint = options.pop("endpoint", view.__name__)
        app.add_url_rule(rule, endpoint, view, **options)
    app._auth_routes_wired = True

# ── Auth Routes ───────────────────────────────────────────
# Site minimum is 16 (owner's call, stricter than xAI's 13). DOB collected at sign-up only.
MIN_ACCOUNT_AGE_YEARS = 18  # adult content on the site; sign-up says 18+


def _user_age_years(birthday: str) -> int | None:
    if not birthday:
        return None
    try:
        born = datetime.date.fromisoformat(str(birthday)[:10])
        today = datetime.date.today()
        return today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    except Exception:
        return None


# Age is checked once, at sign-up. No other route re-checks it.
def _user_meets_min_age(birthday: str) -> bool:
    age = _user_age_years(birthday)
    return age is not None and age >= MIN_ACCOUNT_AGE_YEARS


# ── Email: verification + opt-in news list ───────────────
# Columns: migrations/20261003_email_list.sql. Sending needs RESEND_API_KEY on Render;
# without it nothing is sent and sign-up still works.
_email_tokens_obj = None


def _email_tokens():
    """Lazy token serializer, built on first use from the live app's secret key.
    Must not run at import time: there is no module-level `app` here."""
    global _email_tokens_obj
    if _email_tokens_obj is None:
        _email_tokens_obj = URLSafeTimedSerializer(current_app.secret_key, salt="percfect-email")
    return _email_tokens_obj


def _send_email(to: str, subject: str, html: str) -> bool:
    """Send via Resend. Logs the real reason on failure.

    From address: EMAIL_FROM if set, else hello@percfectai.com.
    If that domain is not verified in Resend, retries once with
    onboarding@resend.dev (works without a verified domain).
    """
    key = (os.getenv("RESEND_API_KEY") or "").strip()
    if not to:
        current_app.logger.error("email send skipped: no recipient")
        return False
    if not key:
        current_app.logger.error("email send skipped: RESEND_API_KEY is empty")
        return False

    primary = (os.getenv("EMAIL_FROM") or "PercfectAI <hello@percfectai.com>").strip()
    fallback = "PercfectAI <onboarding@resend.dev>"
    reply_to = (os.getenv("EMAIL_REPLY_TO") or "").strip()

    def _post(from_addr: str):
        payload = {"from": from_addr, "to": [to], "subject": subject, "html": html}
        if reply_to:
            payload["reply_to"] = reply_to
        return requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            timeout=15,
        )

    try:
        r = _post(primary)
        if r.ok:
            return True
        body = (r.text or "")[:400]
        current_app.logger.error("Resend send failed %s from=%s: %s", r.status_code, primary, body)
        # Domain / from-address not verified — retry with Resend onboarding sender.
        if r.status_code in (403, 422) and fallback != primary:
            r2 = _post(fallback)
            if r2.ok:
                current_app.logger.warning("Resend sent via fallback %s (primary domain not verified)", fallback)
                return True
            current_app.logger.error("Resend fallback failed %s: %s", r2.status_code, (r2.text or "")[:400])
        return False
    except Exception:
        current_app.logger.exception("Resend send failed")
        return False


def _site_base_url() -> str:
    return (os.getenv("SITE_URL") or request.host_url).rstrip("/")


def _send_verification_email(user_id, email: str, username: str) -> bool:
    token = _email_tokens().dumps({"uid": str(user_id), "email": email, "do": "verify"})
    link = f"{_site_base_url()}/verify-email/{token}"
    html = (
        f"<p>Hi {username},</p>"
        f"<p>Tap the button to confirm this is your email for PercfectAI.</p>"
        f'<p><a href="{link}" style="display:inline-block;padding:12px 22px;border-radius:10px;'
        f'background:#2b7fd4;color:#fff;text-decoration:none;font-weight:700">Verify my email</a></p>'
        f"<p style=\"color:#888;font-size:12px\">If you didn't sign up, ignore this email.</p>"
    )
    return _send_email(email, "Verify your PercfectAI email", html)


def unsubscribe_link(user_id, email: str) -> str:
    """Put this in every news email (required by law)."""
    token = _email_tokens().dumps({"uid": str(user_id), "email": email, "do": "unsub"})
    return f"{_site_base_url()}/unsubscribe/{token}"


def _set_marketing_opt_in(user_id, on: bool) -> None:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    try:
        supabase.table("users").update({
            "marketing_opt_in": bool(on),
            "marketing_opt_in_at": now if on else None,
        }).eq("id", user_id).execute()
    except Exception:
        current_app.logger.exception("marketing_opt_in update failed (migration run?)")


def _track_email(email, username=None, opt_in=False, verified=False, user_id=None):
    """Mailing list: remember every email address typed into sign-up. Never blocks sign-up.
    marketing_opt_in is only ever turned ON here (the checkbox), never back off."""
    try:
        row = {"email": email, "username": username}
        if opt_in:
            row["marketing_opt_in"] = True
        if verified:
            row["verified"] = True
            row["user_id"] = user_id
            row["verified_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        current_app.supabase.table("email_leads").upsert(row, on_conflict="email").execute()
    except Exception:
        current_app.logger.exception("email_leads upsert failed")


_CODE_FAILS: dict = {}
_CODE_MAX_FAILS = 5
_CODE_TTL = 3600


def _code_digest(code: str, nonce: str) -> str:
    """Keyed hash of the 5-digit code. Only this goes in the token, never the code."""
    key = str(current_app.secret_key or "").encode()
    return hmac.new(key, f"{nonce}:{code}".encode(), hashlib.sha256).hexdigest()


def _issue_signup_token(pending: dict, resends: int = 0):
    """Stateless sign-up: a fresh random 5-digit code whose keyed hash, expiry and
    resend count ride inside the signed token, so ANY gunicorn worker can check it
    (codes used to live in per-process memory and failed on the other worker)."""
    import secrets, time
    code = str(10000 + secrets.randbelow(90000))
    nonce = secrets.token_urlsafe(9)
    now = int(time.time())
    data = {k: v for k, v in pending.items() if k not in ("ch", "nonce", "exp", "n", "t")}
    data.update({"ch": _code_digest(code, nonce), "nonce": nonce,
                 "exp": now + _CODE_TTL, "n": int(resends), "t": now})
    return _email_tokens().dumps(data), code


def _code_matches(pending: dict, code: str) -> bool:
    import time
    ch, nonce = pending.get("ch"), pending.get("nonce")
    if not ch or not nonce or int(pending.get("exp") or 0) < time.time():
        return False
    return hmac.compare_digest(_code_digest(code, nonce), str(ch))


def _send_signup_email(token: str, pending: dict, code: str) -> bool:
    link = f"{_site_base_url()}/verify-signup/{token}"
    html = (
        f"<p>Hi {pending['username']},</p>"
        f"<p>Your verification code is:</p>"
        f'<p style="font-size:32px;letter-spacing:8px;font-weight:800">{code}</p>'
        f"<p>Enter it on the sign-up page, or just tap the button:</p>"
        f'<p><a href="{link}" style="display:inline-block;padding:12px 22px;border-radius:10px;'
        f'background:#2b7fd4;color:#fff;text-decoration:none;font-weight:700">Verify and create my account</a></p>'
        f"<p style=\"color:#888;font-size:12px\">The code works for 1 hour, the link for 24 hours. If you didn't sign up, ignore this email.</p>"
    )
    return _send_email(pending["email"], "Verify your PercfectAI email", html)


_RESEND_MAX = 5
_RESEND_GAP = 30


def _do_register(username, password, birthday="", ip=None, email=None, marketing_opt_in=False):
    """Step 1 of sign-up. Checks everything and emails a link. NO account row is
    created here; it is created when the link is clicked (_finish_signup)."""
    import re
    if not username or not password or not email:
        return None, "All fields are required."
    if not birthday:
        return None, "Date of birth is required."
    if not _user_meets_min_age(birthday):
        return None, f"You must be at least {MIN_ACCOUNT_AGE_YEARS} to register."
    if not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', email):
        return None, "Enter a valid email address."
    _track_email(email, username, opt_in=marketing_opt_in)
    if not re.match(r'^[a-zA-Z0-9_]{3,24}$', username):
        return None, "Username must be 3–24 characters: letters, numbers or underscore."
    from password_reset import _password_errors
    pw_errors = _password_errors(password)
    if pw_errors:
        return None, "Password needs " + ", ".join(pw_errors) + "."
    if supabase.table("users").select("id").eq("username", username).execute().data:
        return None, "Username already taken."
    if supabase.table("users").select("id").eq("email", email).execute().data:
        return None, "An account with that email already exists."
    if ip:
        ip_exists = supabase.table("users").select("id").eq("signup_ip", ip).execute()
        if len(ip_exists.data or []) >= 3:
            return None, "Too many accounts from this network. Please log in to an existing account."
    pending = {
        "do": "signup", "username": username, "email": email,
        "pw": generate_password_hash(password), "birthday": birthday or None,
        "ip": ip, "mkt": bool(marketing_opt_in),
    }
    token, code = _issue_signup_token(pending)
    if not _send_signup_email(token, pending, code):
        return None, "We couldn't send the verification email. Please try again in a few minutes."
    return token, None


def _finish_signup(data):
    """Step 2: the emailed link was clicked. Create the row (email already proven)."""
    username, email = data["username"], data["email"]
    if supabase.table("users").select("id").eq("username", username).execute().data:
        return None, "That username was taken while you were verifying. Please sign up again."
    if supabase.table("users").select("id").eq("email", email).execute().data:
        return None, "An account with that email already exists. Please log in."
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    try:
        signup_bonus = max(0, int(os.environ.get("SIGNUP_BONUS_CREDITS", "100")))
    except (TypeError, ValueError):
        signup_bonus = 100
    row = {
        "username": username, "email": email, "password": data["pw"],
        "birthday": data.get("birthday"),
        "picture_credits": signup_bonus, "video_credits": 0,
        "credits": signup_bonus,
        "signup_ip": data.get("ip"),
        "images_today": 0, "videos_today": 0, "last_reset": now,
        "api_key1": str(uuid.uuid4()), "api_key2": str(uuid.uuid4()),
        "is_adult": True, "email_verified": True, "email_verified_at": now,
    }
    try:
        result = supabase.table("users").insert(row).execute()
    except Exception as e:
        return None, f"Registration error: {str(e)}"
    if not result.data:
        return None, "Registration failed. Please try again."
    new_user = User(result.data[0])
    if data.get("mkt"):
        _set_marketing_opt_in(new_user.id, True)
    _track_email(email, username, opt_in=bool(data.get("mkt")), verified=True, user_id=new_user.id)
    return new_user, None


_LOGIN_FAILS: dict = {}
_LOGIN_MAX_FAILS = 8
_LOGIN_LOCK_SECONDS = 600


def _login_locked(key: str) -> bool:
    import time
    fails, first = _LOGIN_FAILS.get(key, (0, 0.0))
    if fails >= _LOGIN_MAX_FAILS and time.time() - first < _LOGIN_LOCK_SECONDS:
        return True
    if time.time() - first >= _LOGIN_LOCK_SECONDS:
        _LOGIN_FAILS.pop(key, None)
    return False


def _login_failed(key: str) -> None:
    import time
    fails, first = _LOGIN_FAILS.get(key, (0, time.time()))
    _LOGIN_FAILS[key] = (fails + 1, first)


def _find_login_row(ident: str) -> dict:
    """Look up a user by email (if it has @) or username. Exact match first, then a
    case-insensitive match so older accounts saved as "Nick" / "Founder@Site.com"
    still log in when typed in a different case."""
    col = "email" if "@" in ident else "username"
    val = ident.lower() if col == "email" else ident
    try:
        rows = supabase.table("users").select("*").eq(col, val).limit(2).execute().data or []
        if len(rows) == 1:
            return rows[0]
        if not rows:
            pat = ident.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = supabase.table("users").select("*").ilike(col, pat).limit(2).execute().data or []
            if len(rows) == 1:
                return rows[0]
    except Exception:
        current_app.logger.exception("login lookup failed (%s)", col)
    return {}


def _password_ok(stored, password: str) -> bool:
    if not stored:
        return False
    try:
        return check_password_hash(stored, password)
    except Exception:
        # Unknown hash format (e.g. bcrypt from the old site) — log the scheme only.
        current_app.logger.error("login: unsupported password hash scheme %r", str(stored).split("$")[0][:20])
        try:
            import bcrypt  # optional
            return bcrypt.checkpw(password.encode(), str(stored).encode())
        except Exception:
            return False


def _do_login(username, password):
    ident = (username or "").strip()
    key = ident.lower()
    if not ident or not password:
        return None, "Enter your username or email and password."
    if _login_locked(key):
        return None, "Too many wrong passwords. Wait 10 minutes or reset your password."
    data = _find_login_row(ident)
    if data and _password_ok(data.get("password"), password):
        _LOGIN_FAILS.pop(key, None)
        return User(data), None
    if not data:
        current_app.logger.info("login: no user row for %s", "email" if "@" in ident else "username")
    _login_failed(key)
    return None, "Wrong username or password."


def _get_client_ip():
    ip = request.headers.get("X-Forwarded-For", request.remote_addr)
    return ip.split(",")[0].strip() if ip else None


@bp.route("/about")
@bp.route("/terms")
@bp.route("/privacy")
@bp.route("/disclaimer")
def legal_pages():
    """Public legal / about pages (footer links)."""
    page = (request.path or "/about").strip("/").split("/")[0] or "about"
    if page not in ("about", "terms", "privacy", "disclaimer"):
        page = "about"
    titles = {
        "about": "About",
        "terms": "Terms of Use",
        "privacy": "Privacy Policy",
        "disclaimer": "Disclaimer",
    }
    return render_template("legal.html", page=page, page_title=titles[page], user=None)


_CODE_PAGE = """<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>
<body style='font-family:sans-serif;background:#0b1220;color:#eee;display:grid;place-items:center;min-height:100vh;margin:0'>
<form id=f style='text-align:center;padding:24px;max-width:340px'>
<h2>Check your email</h2><p>We sent a 5-digit code and a link. Enter the code or tap the link.</p>
<input id=c inputmode=numeric maxlength=5 autocomplete=one-time-code placeholder='00000' style='font-size:28px;letter-spacing:10px;text-align:center;width:200px;padding:10px;border-radius:10px;border:1px solid #345;background:#111b2e;color:#fff'>
<p id=e style='color:#ff7a7a;min-height:1.2em'></p>
<button style='padding:12px 22px;border:0;border-radius:10px;background:#2b7fd4;color:#fff;font-weight:700'>Verify</button>
<p style='margin-top:18px'><a href=# id=rs style='color:#7cb8ff'>Resend email</a> &middot; <a href='/register' style='color:#7cb8ff'>Change email</a></p></form>
<script>var pid={{ pid|tojson }};
document.getElementById('f').onsubmit=async function(ev){ev.preventDefault();
var r=await fetch('/auth/verify-code',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pid:pid,code:document.getElementById('c').value})});
var d=await r.json();if(r.ok){location.href='/studios'}else{document.getElementById('e').textContent=d.error||'Wrong code.'}};
document.getElementById('rs').onclick=async function(ev){ev.preventDefault();
var r=await fetch('/auth/resend-code',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pid:pid})});
var d=await r.json();if(r.ok&&d.pid){pid=d.pid}document.getElementById('e').style.color=r.ok?'#4cd08a':'#ff7a7a';
document.getElementById('e').textContent=r.ok?('Sent again. '+d.left+' resend'+(d.left==1?'':'s')+' left.'):(d.error||'Could not resend.')};</script>"""


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        if request.form.get("password", "") != request.form.get("confirm_password", request.form.get("password", "")):
            flash("Passwords don't match.", "danger")
            return redirect(url_for("register"))
        if not request.form.get("confirm_18"):
            flash("You must be 18 or older and accept the Terms to create an account.", "danger")
            return redirect(url_for("register"))
        user, err = _do_register(
            request.form.get("username", "").strip(),
            request.form.get("password", ""),
            request.form.get("birthday", ""),
            ip=_get_client_ip(),
            email=request.form.get("email", "").strip().lower(),
            marketing_opt_in=bool(request.form.get("marketing_opt_in")),
        )
        if err:
            flash(err, "danger")
            return redirect(url_for("register"))
        return render_template_string(_CODE_PAGE, pid=user)
    return render_template("register.html")


def _safe_next(url: str) -> str:
    """Only same-site paths ("/studios/battle-cards"), never another host."""
    url = (url or "").strip()
    return url if url.startswith("/") and not url.startswith("//") and "\\" not in url else ""


@bp.route("/login", methods=["GET", "POST"])
def login():
    next_url = _safe_next(request.values.get("next", ""))
    if request.method == "POST":
        user, err = _do_login(
            request.form.get("username", "").strip(),
            request.form.get("password", ""),
        )
        if err:
            flash(err, "danger")
        else:
            login_user(user, remember=True)
            return redirect(next_url or "/")
    return render_template("login.html", next_url=next_url)


@bp.route("/auth/resend-code", methods=["POST"])
def auth_resend_code():
    import time
    pid = str((request.get_json(silent=True) or {}).get("pid") or "")
    try:
        pending = _email_tokens().loads(pid, max_age=24 * 3600)
        assert pending.get("do") == "signup"
    except Exception:
        return jsonify({"error": "That sign-up expired. Please start again."}), 400
    n = int(pending.get("n") or 0)
    if n >= _RESEND_MAX:
        return jsonify({"error": "No more resends. Change your email or start again.", "left": 0}), 429
    wait = int(_RESEND_GAP - (time.time() - float(pending.get("t") or 0)))
    if wait > 0:
        return jsonify({"error": f"Please wait {wait}s before resending.", "left": _RESEND_MAX - n}), 429
    new_pid, code = _issue_signup_token(pending, n + 1)
    if not _send_signup_email(new_pid, pending, code):
        return jsonify({"error": "We couldn't send the email. Try again shortly.", "left": _RESEND_MAX - n}), 502
    return jsonify({"ok": True, "left": _RESEND_MAX - n - 1, "email": pending["email"], "pid": new_pid})


@bp.route("/auth/verify-code", methods=["POST"])
def auth_verify_code():
    import time
    data = request.get_json(silent=True) or {}
    pid = str(data.get("pid") or "")
    code = str(data.get("code") or "").strip()
    try:
        pending = _email_tokens().loads(pid, max_age=24 * 3600)
        assert pending.get("do") == "signup"
    except Exception:
        return jsonify({"error": "That code has expired. Please sign up again."}), 400
    # Best-effort per-worker brute-force guard (keyed by this code's nonce). A valid
    # code is checked against the token itself, so it never depends on which worker.
    fkey = str(pending.get("nonce") or hashlib.sha256(pid.encode()).hexdigest())
    if _CODE_FAILS.get(fkey, 0) >= _CODE_MAX_FAILS:
        return jsonify({"error": "Too many wrong codes. Tap Resend email for a new one."}), 429
    if not pending.get("ch") or int(pending.get("exp") or 0) < time.time():
        return jsonify({"error": "That code expired. Tap Resend email for a new one."}), 400
    if not _code_matches(pending, code):
        _CODE_FAILS[fkey] = _CODE_FAILS.get(fkey, 0) + 1
        if len(_CODE_FAILS) > 5000:
            _CODE_FAILS.clear()
        return jsonify({"error": "That code isn't right."}), 400
    _CODE_FAILS.pop(fkey, None)
    user, err = _finish_signup(pending)
    if err:
        return jsonify({"error": err}), 400
    login_user(user, remember=True)
    total = int(user.credits or 0)
    return jsonify({"ok": True, "username": user.username, "credits": total,
                    "picture_credits": total, "video_credits": 0, "tickets": 0})


@bp.route("/verify-signup/<token>")
def verify_signup(token):
    try:
        data = _email_tokens().loads(token, max_age=24 * 3600)
        assert data.get("do") == "signup"
    except Exception:
        flash("That sign-up link is old or broken. Please sign up again.", "danger")
        return redirect(url_for("register"))
    user, err = _finish_signup(data)
    if err:
        flash(err, "danger")
        return redirect(url_for("login"))
    login_user(user, remember=True)
    flash("Email verified. Grab some credits to start creating.", "success")
    return redirect("/buy-credits")


@bp.route("/verify-email/<token>")
def verify_email(token):
    try:
        data = _email_tokens().loads(token, max_age=7 * 24 * 3600)
        assert data.get("do") == "verify"
    except Exception:
        flash("That verification link is old or broken. Log in and send a new one from Settings.", "danger")
        return redirect(url_for("login"))
    try:
        supabase.table("users").update({
            "email_verified": True,
            "email_verified_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }).eq("id", data["uid"]).eq("email", data["email"]).execute()
    except Exception:
        current_app.logger.exception("email verify update failed")
    flash("Email verified. Thanks!", "success")
    return redirect(url_for("account_settings.account_settings") if current_user.is_authenticated else url_for("login"))


@bp.route("/settings/resend-verification", methods=["POST"])
@login_required
def settings_resend_verification():
    from account_settings import _load_settings_user
    u = _load_settings_user(current_user.id)
    if u.get("email_verified"):
        flash("Your email is already verified.", "success")
    elif not u.get("email"):
        flash("Add an email address first.", "danger")
    elif _send_verification_email(current_user.id, u["email"], u.get("username") or ""):
        flash("Verification email sent to " + u["email"] + ". Check your inbox and spam folder.", "success")
    else:
        flash("We couldn't send the email right now. Try again in a few minutes.", "danger")
    return redirect(url_for("account_settings.account_settings", tab="account"))


@bp.route("/unsubscribe/<token>")
def unsubscribe(token):
    try:
        data = _email_tokens().loads(token)
        assert data.get("do") == "unsub"
    except Exception:
        return "That unsubscribe link is broken. Email support@percfectai.com and we'll remove you.", 400
    _set_marketing_opt_in(data["uid"], False)
    return ("<!doctype html><meta name=viewport content='width=device-width'>"
            "<body style='font-family:sans-serif;background:#0b1220;color:#eee;display:grid;place-items:center;min-height:100vh;margin:0'>"
            "<div style='text-align:center;padding:24px'><h2>You're unsubscribed</h2>"
            "<p>You won't get news emails from PercfectAI anymore.</p><p><a style='color:#7cb8ff' href='/'>Back to the site</a></p></div>")


@bp.route("/auth/resend-verification", methods=["POST"])
@login_required
def resend_verification():
    try:
        row = supabase.table("users").select("email").eq("id", current_user.id).single().execute().data or {}
    except Exception:
        row = {}
    sent = _send_verification_email(current_user.id, row.get("email") or "", current_user.username)
    if not sent:
        return jsonify({"error": "Email isn't set up yet. Try again later."}), 503
    return jsonify({"ok": True})


@bp.route("/auth/register", methods=["POST"])
def auth_register_ajax():
    data = request.get_json() or {}
    if "confirm_password" in data and data.get("confirm_password") != data.get("password", ""):
        return jsonify({"error": "Passwords don't match."}), 400
    user, err = _do_register(
        data.get("username", "").strip(),
        data.get("password", ""),
        data.get("birthday", ""),
        ip=_get_client_ip(),
        email=data.get("email", "").strip().lower(),
        marketing_opt_in=bool(data.get("marketing_opt_in")),
    )
    if err:
        return jsonify({"error": err}), 400
    return jsonify({"ok": True, "pending": True, "pid": user,
                    "message": "Check your email and click the link to finish creating your account."})


@bp.route("/auth/login", methods=["POST"])
def auth_login_ajax():
    data = request.get_json() or {}
    user, err = _do_login(
        data.get("username", "").strip(),
        data.get("password", ""),
    )
    if err:
        return jsonify({"error": err}), 401
    login_user(user, remember=True)
    try:
        reset_daily_if_needed(user.id)
    except Exception:
        pass
    tix = 0
    try:
        tr = supabase.table("users").select("tickets").eq("id", user.id).single().execute()
        tix = _user_tickets(tr.data)
    except Exception:
        pass
    return jsonify({"ok": True, "username": user.username,
                    "credits": int(user.credits or 0),
                    "picture_credits": int(user.credits or 0),
                    "video_credits": 0,
                    "tickets": tix})


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("index"))





# ---- Stay logged in between percfectai.com and pornvault.si ----
# One-time passes in the shared Supabase table sso_passes (same users table on both
# sites). A pass works once, for one account, for 2 minutes.
_PV_SITE = "https://pornvault.si"


def _safe_next(nxt: str, default: str = "/") -> str:
    nxt = (nxt or "").strip()
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else default


def _take_pass(pass_id: str, target: str):
    if not pass_id or len(pass_id) > 100:
        return None
    try:
        row = (supabase.table("sso_passes").select("user_id, created_at")
               .eq("pass", pass_id).eq("target", target).limit(1).execute().data or [None])[0]
        supabase.table("sso_passes").delete().eq("pass", pass_id).execute()
    except Exception:
        return None
    if not row:
        return None
    made = datetime.datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
    if (datetime.datetime.now(datetime.timezone.utc) - made).total_seconds() > 120:
        return None
    return row["user_id"]


@bp.route("/sso/pv")
def sso_from_pornvault():
    """Arriving from pornvault.si already logged in there."""
    nxt = _safe_next(request.args.get("next", ""))
    uid = _take_pass(request.args.get("pass", ""), "percfectai")
    if uid and not (current_user.is_authenticated and str(current_user.id) == str(uid)):
        res = supabase.table("users").select("*").eq("id", uid).limit(1).execute()
        if res.data:
            login_user(User(res.data[0]), remember=True)
    return redirect(nxt)


@bp.route("/go/pornvault")
def go_pornvault():
    """Going to pornvault.si: carry the login across."""
    from urllib.parse import quote
    nxt = _safe_next(request.args.get("next", ""), "/photos/")
    if not current_user.is_authenticated:
        return redirect(_PV_SITE + nxt)
    pass_id = secrets.token_urlsafe(32)
    try:
        supabase.table("sso_passes").insert(
            {"pass": pass_id, "user_id": current_user.id, "target": "pornvault"}).execute()
    except Exception:
        return redirect(_PV_SITE + nxt)
    return redirect(f"{_PV_SITE}/?sso={pass_id}&next={quote(nxt)}")
