"""
studio_jobs_spicy.py — Spicy generate, extend and their prices.

Routing (picked automatically from how many reference images the user loaded):
  Image  · no reference   → alibaba/z-image-spicy/text-to-image
  Image  · 1–14 refs      → bytedance/seedream-4.5/edit              (image-to-image, policy "unrestricted")
  Video  · 1 reference    → H3 Spicy (≤15s) · LTX 2.3 Spicy (≤20s) · Seedance 2.5 Spicy (≤30s)
  Video  · 2+ references  → H3 Lite reference (≤15s) · H3 reference (≤30s)   (policy "unrestricted")
  Extend                  → H3 Spicy (≤15s) · LTX 2.3 Spicy (≤20s) · Seedance 2.5 Spicy (≤30s)
  Site resolutions 480p/720p/1080p map onto each model's own tiers (VIDEO_MODELS["res"]).
The multi-reference routes use the closest "unrestricted" models.

Price: SPICY_MARKUP x the provider's USD price, converted at credit_wallet.CREDIT_USD
(1 credit = 1 cent) and rounded up. Provider prices are copied from the live
catalog on 2026-12-02; update RATES if the provider changes them.

Credits are taken when the task is created (hold). spicy_callback refunds the
hold if the task fails and does not charge again on success.
"""
from __future__ import annotations

import logging
import math

from flask import current_app
import spicy_keys
import spicy_media
from credit_wallet import CREDIT_USD, credit_balance, deduct_update, add_credits_update

log = logging.getLogger("studio_jobs_spicy")

SPICY_MARKUP = 10

IMAGE_TEXT_MODEL = "alibaba/z-image-spicy/text-to-image"
IMAGE_ONE_REF_MODEL = "alibaba/qwen-image-spicy-edit/edit"
IMAGE_MULTI_REF_MODEL = "bytedance/seedream-4.5/edit"
IMAGE_MULTI_REF_MAX = 14
VIDEO_MULTI_REF_MAX = 9

IMAGE_RATES = {
    IMAGE_TEXT_MODEL: 0.01235,
    IMAGE_ONE_REF_MODEL: 0.038,
    IMAGE_MULTI_REF_MODEL: 0.04,
}

# PLACEHOLDER_CONTINUE - file too large for single message; use git restore
