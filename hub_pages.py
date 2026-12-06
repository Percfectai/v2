"""Main navigation hubs — each page is a separate blueprint route.

Called from app.py via init_app. Owns:
  /            home (diner hub)
  /create      Pictures · Productions · Videos
  /build       Cards · Comics · Character
  /play        Arena · 3-D
  /cards       Card Studio · Battle Cards · Card Shop
  /re-up       credits, library, profile, billing, API keys
  /credits     redirects to the real Stripe buy-credits page
"""
from __future__ import annotations

from flask import Blueprint, Response, redirect, render_template, url_for
from flask_login import current_user

hub_pages_bp = Blueprint("hub_pages", __name__)


def init_app(app):
    """Register the hub pages blueprint once."""
    if hub_pages_bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(hub_pages_bp)


def _layout(folder: str) -> Response:
    """Load a site-layout HTML page (home, create, build, play, cards)."""
    from app import _layout_page_html
    return Response(_layout_page_html(folder), mimetype="text/html")


@hub_pages_bp.route("/")
def index():
    """Homepage = Percfect World diner hub."""
    return _layout("home")


@hub_pages_bp.route("/create")
@hub_pages_bp.route("/studios/create")
def create_hub_page():
    """Create hub: Pictures · Productions · Videos."""
    return _layout("create")


@hub_pages_bp.route("/build")
@hub_pages_bp.route("/studios/build")
def build_hub_page():
    """Build hub: Cards, Comics, Character."""
    return _layout("build-hub")


@hub_pages_bp.route("/play")
@hub_pages_bp.route("/studios/play")
def play_hub_page():
    """Play hub: Arena (live) · 3-D (under construction)."""
    return _layout("play")


@hub_pages_bp.route("/cards")
@hub_pages_bp.route("/studios/cards")
def cards_hub_page():
    """Cards hub: Card Studio · Battle Cards · Card Shop."""
    return _layout("cards")


@hub_pages_bp.route("/re-up")
@hub_pages_bp.route("/reup")
@hub_pages_bp.route("/studios/re-up")
def reup_hub_page():
    """Re-Up hub: credits, library, profile, password, billing, API keys, support."""
    return render_template("reup.html")


@hub_pages_bp.route("/support")
@hub_pages_bp.route("/studios/support")
def support_page():
    """Support page: contact email and a short FAQ (Re-Up's Support button)."""
    return render_template("support_page.html")


@hub_pages_bp.route("/credits")
def credits_page():
    """Credits purchase UI — send logged-out visitors to create an account first."""
    if not current_user.is_authenticated:
        return redirect(url_for("register", next="/credits"))
    return redirect(url_for("stripe_credits.buy_credits"))
