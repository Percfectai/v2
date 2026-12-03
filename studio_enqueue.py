"""Enqueue studio generation tasks — one entry point for all routes."""

from __future__ import annotations

from typing import Any, Dict


def enqueue(runner, user_id: int, kind: str, payload: Dict[str, Any]) -> str:
    from studio_task_handlers import dispatch

    job_id = runner.create(user_id, kind, payload)
    runner.start(job_id, lambda: dispatch(kind, user_id, payload))
    return job_id


def async_payload(job_id: str) -> Dict[str, Any]:
    return {"job_id": job_id, "status": "pending", "async": True}


# Ensure blueprints are registered without editing app.py.
# Runs at import (app already exists when studio_enqueue is loaded).
def _wire_world_chat_api() -> None:
    try:
        import app as app_mod
        import world_chat_api

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            world_chat_api.init_app(flask_app)
    except Exception:
        pass


def _wire_discord_bridge() -> None:
    try:
        import app as app_mod
        import discord_bridge

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            discord_bridge.init_app(flask_app)
    except Exception:
        pass


def _wire_card_studio() -> None:
    try:
        import app as app_mod
        import card_studio

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            card_studio.init_app(flask_app)
    except Exception:
        pass


def _wire_comics() -> None:
    try:
        import app as app_mod
        import percfect_comics

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            percfect_comics.init_app(flask_app)
    except Exception:
        pass


def _wire_password_reset() -> None:
    try:
        import app as app_mod
        import password_reset

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            password_reset.init_app(flask_app)
    except Exception:
        pass


def _wire_keep_alive() -> None:
    try:
        import app as app_mod
        import keep_alive

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            keep_alive.init_app(flask_app)
    except Exception:
        pass


def _wire_spicy_callback() -> None:
    try:
        import app as app_mod
        import spicy_callback

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            spicy_callback.init_app(flask_app)
    except Exception:
        pass


def _wire_spicy_generate() -> None:
    try:
        import app as app_mod
        import spicy_generate_route

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            spicy_generate_route.init_app(flask_app)
    except Exception:
        pass


_wire_world_chat_api()
_wire_discord_bridge()
_wire_card_studio()
_wire_comics()
_wire_password_reset()
_wire_keep_alive()
_wire_spicy_callback()
_wire_spicy_generate()


def _wire_price() -> None:
    try:
        import app as app_mod
        import price_route

        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            price_route.init_app(flask_app)
    except Exception:
        pass


_wire_price()


def _wire_supabase() -> None:
    try:
        import app as app_mod
        import supabase_init
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            supabase_init.init_app(flask_app)
    except Exception:
        pass


_wire_supabase()


def _wire_rivals() -> None:
    try:
        import app as app_mod
        import rivals_blueprint
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            rivals_blueprint.init_app(flask_app)
    except Exception:
        pass


_wire_rivals()


def _wire_auth_routes() -> None:
    try:
        import app as app_mod
        import auth_routes
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            auth_routes.init_app(flask_app)
    except Exception:
        pass


def _wire_card_shop() -> None:
    try:
        import app as app_mod
        import card_shop
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            card_shop.init_app(flask_app)
    except Exception:
        pass


def _wire_account_settings() -> None:
    try:
        import app as app_mod
        import account_settings
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            account_settings.init_app(flask_app)
    except Exception:
        pass


def _wire_studios_hub() -> None:
    try:
        import app as app_mod
        import studios_hub
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            studios_hub.init_app(flask_app)
    except Exception:
        pass


def _wire_promo_offers() -> None:
    try:
        import app as app_mod
        import promo_offers
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            promo_offers.init_app(flask_app)
    except Exception:
        pass


def _wire_stripe_credits() -> None:
    try:
        import app as app_mod
        import stripe_credits
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            stripe_credits.init_app(flask_app)
    except Exception:
        pass


_wire_auth_routes()
_wire_card_shop()
_wire_account_settings()
_wire_studios_hub()
_wire_promo_offers()
_wire_stripe_credits()


def _wire_percfect_characters() -> None:
    try:
        import app as app_mod
        import percfect_characters
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            percfect_characters.init_app(flask_app)
    except Exception:
        pass


def _wire_character_shop() -> None:
    try:
        import app as app_mod
        import character_shop
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            character_shop.init_app(flask_app)
    except Exception:
        pass


_wire_percfect_characters()
_wire_character_shop()


def _wire_arena() -> None:
    try:
        import app as app_mod
        import arena
        flask_app = getattr(app_mod, "app", None)
        if flask_app is not None:
            arena.init_app(flask_app)
    except Exception:
        pass


_wire_arena()
