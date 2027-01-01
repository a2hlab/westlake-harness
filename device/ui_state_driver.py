#!/usr/bin/env python3
"""ui_state_driver.py -- Composable ViewTree + OCR state-driven UI driver for Westlake L4.

Replaces fragile per-app ad-hoc coordinate/regex onboarding blocks with a deterministic,
unit-tested state classifier and bounded loop-detecting state machine that drives a live
Android app past common first-run/runtime overlays into `LIVE_APP_CONTENT`:

  States classified (priority order):
    1. AD_INTERSTITIAL      -- Full-screen AdMob / Unity / AppLovin / interstitial ads
    2. PAYWALL_CLOSE        -- Subscription upsells ("Start like a Pro", "Free trial", etc.)
    3. PERMISSION_DIALOG    -- Runtime/in-app permission & notification prompts
    4. CLOUD_SAVE_PICKER    -- Two-step cloud/device save conflict pickers & overwrite confirms
    5. LANGUAGE_PICKER      -- First-run "Choose language" selector screens
    6. CONSENT_MODAL        -- Privacy / ToS / Cookie / "Yes, I Accept" / onboarding welcome slides
    7. SEARCH_EMPTY_STATE   -- "No locations set" / "Add a place" / location search onboarding
    8. LOGIN_WALL           -- Sign-in / account creation walls (dismisses ONLY optional skips;
                               stops cleanly as mandatory external gate if no skip control exists)
    9. LIVE_APP_CONTENT     -- App's real interactive UI (calculator, compass, forecast, puzzle, etc.)

Safety guarantees:
  - NEVER clicks through CAPTCHAs / anti-bot / human-verification challenges.
  - NEVER bypasses mandatory login walls (stops with `external_gate=True`).
  - Repeated-action & screen-fingerprint loop detection aborts cleanly instead of blindly
    tapping in circles, surfacing `ui_script_blocked=True` (which NEVER counts as a PASS).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


STATE_AD_INTERSTITIAL = "AD_INTERSTITIAL"
STATE_PAYWALL_CLOSE = "PAYWALL_CLOSE"
STATE_PERMISSION_DIALOG = "PERMISSION_DIALOG"
STATE_CLOUD_SAVE_PICKER = "CLOUD_SAVE_PICKER"
STATE_LANGUAGE_PICKER = "LANGUAGE_PICKER"
STATE_CONSENT_MODAL = "CONSENT_MODAL"
STATE_SEARCH_EMPTY_STATE = "SEARCH_EMPTY_STATE"
STATE_LOGIN_WALL = "LOGIN_WALL"
STATE_LIVE_APP_CONTENT = "LIVE_APP_CONTENT"

BLOCKING_OVERLAY_STATES: frozenset[str] = frozenset({
    STATE_AD_INTERSTITIAL,
    STATE_PAYWALL_CLOSE,
    STATE_PERMISSION_DIALOG,
    STATE_CLOUD_SAVE_PICKER,
    STATE_LANGUAGE_PICKER,
    STATE_CONSENT_MODAL,
    STATE_SEARCH_EMPTY_STATE,
})


@dataclass(frozen=True)
class UiStateObservation:
    state: str
    confidence: float
    matched_signals: tuple[str, ...]
    fingerprint: str
    raw_text_sample: str = ""


@dataclass(frozen=True)
class UiAction:
    kind: str  # "tap" | "system_back" | "scroll_up" | "input_text" | "wait" | "none"
    x: int = 0
    y: int = 0
    label: str = ""
    text: str = ""
    reason: str = ""

    @property
    def signature(self) -> str:
        if self.kind == "tap":
            # Bucket tap coordinates to a 24px grid so minor OCR jitter still trips loop detection
            return f"tap:{self.x // 24}:{self.y // 24}:{self.label}"
        if self.kind == "input_text":
            return f"input_text:{self.text}:{self.x // 24}:{self.y // 24}"
        return f"{self.kind}:{self.label}"


@dataclass
class DriverOutcome:
    reached_live: bool
    final_state: str
    stopped_reason: str
    actions_taken: list[str] = field(default_factory=list)
    states_seen: list[str] = field(default_factory=list)
    ui_script_blocked: bool = False
    external_gate: bool = False
    last_observation: UiStateObservation | None = None
    last_views: list[dict[str, Any]] = field(default_factory=list)
    last_ocr_text: str = ""


# --- State classification patterns (pure, deterministic) ---

_CAPTCHA_RE = re.compile(
    r"(verify you are human|confirm you are a human|i am not a robot|recaptcha|hcaptcha|captcha|press and hold to confirm)",
    re.I,
)

_AD_INTERSTITIAL_RE = re.compile(
    r"(skip ad|close ad|reward granted|reward in \d|ad\s*[·•|]\s*\d|\bsponsored\b|google play.*install|"
    r"install\s+free|download now.*ad|don'?t worry.*ad|this action may contain ads|showing ad|"
    r"\bvisit site\b|learn more now|\bshop now\b)",
    re.I,
)
_AD_VT_ID_RE = re.compile(r"(ad_view|interstitial|admob|applovin|unity_ads|ad_close|ia_tv_close)", re.I)

_PAYWALL_RE = re.compile(
    r"(start like a pro|unlock all features|start (your )?free trial|7-?day free trial|"
    r"go premium|upgrade to pro|remove ads.*subscribe|subscribe for|open limited version|"
    r"continue with limited|try pro free|premium access|unlimited access.*week|unlimited access.*month)",
    re.I,
)

_CLOUD_SAVE_RE = re.compile(
    r"(pick up where you left off|current device save|use this save|cloud save|"
    r"are you sure you want to keep the save|overwrite.*save|choose a save)",
    re.I,
)

_LANGUAGE_PICKER_RE = re.compile(
    r"(choose language|select language|select your language|choose your language|"
    r"default english|app language|选择语言|選擇語言)",
    re.I,
)

_PERMISSION_RE = re.compile(
    r"(only while using the app|while using the app|don'?t allow|"
    r"allow .* to access|permission(?:s)? required|grant .* permission|"
    r"receive timely weather|turn on notifications|allow notifications|keep notifications off|"
    r"location permission|enable location|allow location)",
    re.I,
)

_SEARCH_EMPTY_RE = re.compile(
    r"(you have no locations set|add places you care about|add a place|"
    r"search for location|search location|search address,?\s*city|enter a location|"
    r"find a location|add your first city|select a city)",
    re.I,
)

_CONSENT_RE = re.compile(
    r"(yes,?\s*i\s*accept|agree and continue|accept all|we value your privacy|"
    r"terms of service.*privacy policy|privacy policy.*terms|by tapping .*agree|"
    r"we use cookies|cookie preferences|manage.*partners|"
    r"welcome to the weather|personalize your places|set and save the app|"
    r"tell us where you are|content tailored to|step 1 of|step 2 of|i understand.*privacy|"
    r"\bwelcome\b.*(?:\bskip\b|get started|swipe left|explore all the features)|"
    r"(?:final\s+)?changelogs?\b.*\bok\b|what'?s new\b.*\bok\b|"
    r"(?:new\s+)?update available\b.*\b(?:later|not now|dismiss|cancel)\b)",
    re.I | re.S,
)

_LOGIN_WALL_RE = re.compile(
    r"(continue with google|sign in with google|sign in to continue|log in to continue|"
    r"create an account|create free account|enter your email|enter phone number|"
    r"sign in or create|already have an account.*sign in)",
    re.I | re.S,
)


def _node_text(node: dict[str, Any]) -> str:
    parts = [
        str(node.get("text") or "").strip(),
        str(node.get("desc") or "").strip(),
        str(node.get("content_desc") or "").strip(),
    ]
    return " ".join(p for p in parts if p)


def _node_center(node: dict[str, Any]) -> tuple[int, int]:
    return int(node.get("x", 0)) + int(node.get("w", 0)) // 2, int(node.get("y", 0)) + int(node.get("h", 0)) // 2


def _compact_fingerprint(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", (text or "").lower()).strip()
    tokens = cleaned.split()[:24]
    return " ".join(tokens)[:180]


def _extract_combined_text(vt_nodes: list[dict[str, Any]], ocr_text: str) -> tuple[str, str, list[str]]:
    vt_parts: list[str] = []
    vt_ids: list[str] = []
    for n in vt_nodes or []:
        t = _node_text(n)
        if t:
            vt_parts.append(t)
        rid = str(n.get("id") or "").strip()
        if rid:
            vt_ids.append(rid)
    vt_blob = " ".join(vt_parts[:40])
    combined = f"{vt_blob} {ocr_text or ''}".strip()
    return combined, vt_blob, vt_ids


def classify_ui_state(
    vt_nodes: list[dict[str, Any]] | None,
    ocr_text: str = "",
    screen_w: int = 1080,
    screen_h: int = 2340,
    *,
    live_domain_hints: tuple[str, ...] = (),
) -> UiStateObservation:
    """Classify the current Android screen from ViewTree nodes + OCR text (pure & deterministic)."""
    _ = (screen_w, screen_h)
    nodes = vt_nodes or []
    combined, _vt_blob, vt_ids = _extract_combined_text(nodes, ocr_text)
    low = combined.lower()
    fp = _compact_fingerprint(combined)
    sample = combined[:2000]

    # Never attempt to auto-click CAPTCHAs / anti-bot gates
    if _CAPTCHA_RE.search(combined):
        return UiStateObservation(
            state=STATE_LOGIN_WALL,
            confidence=0.98,
            matched_signals=("captcha_or_antibot_gate",),
            fingerprint=fp,
            raw_text_sample=sample,
        )

    # 1. Full-screen ad interstitials
    ad_id_hits = [rid for rid in vt_ids if _AD_VT_ID_RE.search(rid)]
    ad_txt_m = _AD_INTERSTITIAL_RE.search(combined)
    if ad_txt_m or (ad_id_hits and ("install" in low or "close" in low or "skip" in low or len(nodes) <= 12)):
        sigs = []
        if ad_txt_m:
            sigs.append(f"ocr_ad:{ad_txt_m.group(0)[:32]}")
        if ad_id_hits:
            sigs.append(f"vt_ad_id:{ad_id_hits[0][:32]}")
        return UiStateObservation(STATE_AD_INTERSTITIAL, 0.92, tuple(sigs), fp, sample)

    # 2. Paywall / subscription upsell modal
    pw_m = _PAYWALL_RE.search(combined)
    if pw_m:
        return UiStateObservation(STATE_PAYWALL_CLOSE, 0.94, (f"paywall:{pw_m.group(0)[:36]}",), fp, sample)

    # 3. Cloud-save conflict picker / overwrite confirmation (e.g. Wordscapes / Unity games)
    cs_m = _CLOUD_SAVE_RE.search(combined)
    if cs_m:
        return UiStateObservation(STATE_CLOUD_SAVE_PICKER, 0.95, (f"cloud_save:{cs_m.group(0)[:36]}",), fp, sample)

    # 4. First-run language picker (e.g. Digital Compass "Choose language")
    lang_m = _LANGUAGE_PICKER_RE.search(combined)
    if lang_m:
        return UiStateObservation(STATE_LANGUAGE_PICKER, 0.93, (f"language:{lang_m.group(0)[:32]}",), fp, sample)

    # 5. Search / location empty-state onboarding (e.g. Weather Channel "You have no locations set")
    search_m = _SEARCH_EMPTY_RE.search(combined)
    if search_m:
        return UiStateObservation(STATE_SEARCH_EMPTY_STATE, 0.91, (f"search_empty:{search_m.group(0)[:36]}",), fp, sample)

    # 6. Runtime / in-app permission or notification prompt
    perm_m = _PERMISSION_RE.search(combined)
    if perm_m:
        return UiStateObservation(STATE_PERMISSION_DIALOG, 0.90, (f"permission:{perm_m.group(0)[:36]}",), fp, sample)

    # 7. Consent / ToS / Cookie / Onboarding slide modal
    cons_m = _CONSENT_RE.search(combined)
    if cons_m:
        return UiStateObservation(STATE_CONSENT_MODAL, 0.89, (f"consent:{cons_m.group(0)[:36]}",), fp, sample)

    # 8. Login / account creation wall (only if live domain signals aren't already dominant)
    login_m = _LOGIN_WALL_RE.search(combined)
    if login_m:
        domain_hits = [h for h in live_domain_hints if h.lower() in low]
        if len(domain_hits) < 2:
            return UiStateObservation(STATE_LOGIN_WALL, 0.88, (f"login:{login_m.group(0)[:36]}",), fp, sample)

    # 9. Otherwise treat as live app content
    live_sigs = tuple(f"domain:{h}" for h in live_domain_hints if h.lower() in low)[:4]
    return UiStateObservation(
        state=STATE_LIVE_APP_CONTENT,
        confidence=0.90 if live_sigs else 0.70,
        matched_signals=live_sigs or ("no_blocking_overlay",),
        fingerprint=fp,
        raw_text_sample=sample,
    )


def _find_vt_match(
    vt_nodes: list[dict[str, Any]],
    screen_w: int,
    screen_h: int,
    *,
    text_rx: str | None = None,
    id_rx: str | None = None,
    min_y: int = 40,
    max_y: int | None = None,
    prefer: str = "first",
) -> tuple[int, int, str] | None:
    max_y_eff = max_y if max_y is not None else (screen_h - 30)
    t_pat = re.compile(text_rx, re.I) if text_rx else None
    i_pat = re.compile(id_rx, re.I) if id_rx else None
    matches: list[tuple[int, int, str]] = []
    for n in vt_nodes or []:
        cx, cy = _node_center(n)
        if not (8 <= cx <= screen_w - 8 and min_y <= cy <= max_y_eff):
            continue
        txt = _node_text(n)
        rid = str(n.get("id") or "")
        if t_pat and not t_pat.search(txt):
            continue
        if i_pat and not i_pat.search(rid):
            continue
        label = txt or rid.split("/")[-1] or "node"
        matches.append((cx, cy, f"vt:{label[:28]}"))
    if not matches:
        return None
    if prefer == "bottom":
        return max(matches, key=lambda m: m[1])
    if prefer == "top":
        return min(matches, key=lambda m: m[1])
    if prefer == "top_right":
        return max(matches, key=lambda m: m[0] - m[1])
    return matches[0]


def _find_ocr_match(
    ocr_boxes: list[dict[str, Any]] | None,
    screen_w: int,
    screen_h: int,
    text_rx: str,
    *,
    min_y: int = 40,
    max_y: int | None = None,
    prefer: str = "bottom",
) -> tuple[int, int, str] | None:
    max_y_eff = max_y if max_y is not None else (screen_h - 30)
    pat = re.compile(text_rx, re.I)
    matches: list[tuple[int, int, str]] = []
    for b in ocr_boxes or []:
        txt = str(b.get("text") or "").strip()
        if not txt or not pat.search(txt):
            continue
        cx = int(b.get("cx", 0))
        cy = int(b.get("cy", 0))
        if not (10 <= cx <= screen_w - 10 and min_y <= cy <= max_y_eff):
            continue
        matches.append((cx, cy, f"ocr:{txt[:28]}"))
    if not matches:
        return None
    if prefer == "bottom":
        return max(matches, key=lambda m: m[1])
    if prefer == "top":
        return min(matches, key=lambda m: m[1])
    if prefer == "top_right":
        return max(matches, key=lambda m: m[0] - m[1])
    return matches[0]


def _find_control(
    vt_nodes: list[dict[str, Any]],
    ocr_boxes: list[dict[str, Any]] | None,
    screen_w: int,
    screen_h: int,
    text_rx: str,
    *,
    id_rx: str | None = None,
    min_y: int = 40,
    max_y: int | None = None,
    prefer: str = "bottom",
) -> tuple[int, int, str] | None:
    hit = _find_vt_match(
        vt_nodes, screen_w, screen_h, text_rx=text_rx, min_y=min_y, max_y=max_y, prefer=prefer
    )
    if hit:
        return hit
    if id_rx:
        hit = _find_vt_match(
            vt_nodes, screen_w, screen_h, id_rx=id_rx, min_y=min_y, max_y=max_y, prefer=prefer
        )
        if hit:
            return hit
    return _find_ocr_match(
        ocr_boxes, screen_w, screen_h, text_rx, min_y=min_y, max_y=max_y, prefer=prefer
    )


def choose_dismiss_action(
    obs: UiStateObservation,
    vt_nodes: list[dict[str, Any]] | None,
    ocr_boxes: list[dict[str, Any]] | None,
    screen_w: int = 1080,
    screen_h: int = 2340,
    *,
    preferred_query: str = "hong kong",
    step_index: int = 0,
) -> UiAction:
    """Choose the best deterministic next action for a classified UI state (pure & unit-testable)."""
    nodes = vt_nodes or []
    boxes = ocr_boxes or []
    low = (obs.raw_text_sample or "").lower()

    if obs.state == STATE_LIVE_APP_CONTENT:
        return UiAction("none", reason="already_live")

    # Never touch CAPTCHAs / anti-bot gates
    if "captcha_or_antibot_gate" in obs.matched_signals:
        return UiAction("none", reason="captcha_or_antibot_gate")

    if obs.state == STATE_PAYWALL_CLOSE:
        # 1. Explicit close/dismiss button in ViewTree or OCR
        hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^(close button|close|dismiss|no thanks|not now|maybe later|skip|open limited version|continue with limited|[x×✕])$",
            id_rx=r"(close|dismiss|skip|cancel|iv_close|btn_close)",
            min_y=20,
            prefer="top",
        )
        if hit:
            return UiAction("tap", hit[0], hit[1], hit[2], reason="paywall_close_control")
        # 2. Well-known top-left X coordinate fallback (e.g. ZipoApps "START LIKE A PRO")
        fx, fy = (0.075, 0.038) if step_index % 2 == 0 else (0.073, 0.078)
        return UiAction("tap", int(screen_w * fx), int(screen_h * fy), "fallback:paywall_top_left_x", reason="paywall_corner_x")

    if obs.state == STATE_AD_INTERSTITIAL:
        hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^(skip ad|skip|close ad|close|no thanks|dismiss|[x×✕])$",
            id_rx=r"(ad_close|close_btn|ia_tv_close|close|skip)",
            min_y=20,
            max_y=int(screen_h * 0.25),
            prefer="top_right",
        )
        if hit:
            return UiAction("tap", hit[0], hit[1], hit[2], reason="ad_close_control")
        if step_index % 2 == 1:
            return UiAction("tap", int(screen_w * 0.937), int(screen_h * 0.032), "fallback:ad_top_right_x", reason="ad_corner_x")
        return UiAction("system_back", label="key:back_ad", reason="ad_system_back")

    if obs.state == STATE_LANGUAGE_PICKER:
        hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^(done|apply|confirm|next|continue|ok|save|✓|✔)$",
            id_rx=r"(done|confirm|check|apply|next|iv_done|btn_done|tick)",
            min_y=30,
            prefer="top_right",
        )
        if hit:
            return UiAction("tap", hit[0], hit[1], hit[2], reason="language_confirm")
        # Top-right action bar checkmark fallback (common in Material language pickers)
        return UiAction("tap", int(screen_w * 0.89), int(screen_h * 0.08), "fallback:lang_top_right_check", reason="language_corner_check")

    if obs.state == STATE_CLOUD_SAVE_PICKER:
        # Step 2: confirmation dialog ("ARE YOU SURE YOU WANT TO KEEP ... [CANCEL] [OVERWRITE]")
        if "overwrite" in low or "are you sure you want to keep" in low:
            hit = _find_control(
                nodes, boxes, screen_w, screen_h,
                text_rx=r"^(overwrite|confirm|yes)$",
                min_y=int(screen_h * 0.45),
                prefer="bottom",
            )
            if hit:
                return UiAction("tap", hit[0], hit[1], hit[2], reason="cloud_save_overwrite")
            return UiAction("tap", int(screen_w * 0.68), int(screen_h * 0.635), "fallback:overwrite", reason="cloud_save_overwrite_fallback")
        # Step 1a: select "Current Device Save" card if not yet tapping "Use this save"
        if step_index == 0 and ("current device save" in low or "pick up where you left off" in low):
            card = _find_control(
                nodes, boxes, screen_w, screen_h,
                text_rx=r"current device save",
                min_y=int(screen_h * 0.30),
                prefer="top",
            )
            if card:
                return UiAction("tap", card[0], card[1], card[2], reason="cloud_save_select_device")
            return UiAction("tap", int(screen_w * 0.29), int(screen_h * 0.55), "fallback:current_device_save", reason="cloud_save_select_device")
        # Step 1b: tap "Use this save"
        use_hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^use this save$",
            min_y=int(screen_h * 0.55),
            prefer="bottom",
        )
        if use_hit:
            return UiAction("tap", use_hit[0], use_hit[1], use_hit[2], reason="cloud_save_confirm")
        return UiAction("tap", int(screen_w * 0.50), int(screen_h * 0.775), "fallback:use_this_save", reason="cloud_save_confirm_fallback")

    if obs.state == STATE_PERMISSION_DIALOG:
        hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^(while using the app|only while using the app|allow|keep notifications off|not right now|skip for now|skip|not now|maybe later|ok|got it|dismiss|close|continue)$",
            id_rx=r"(permission_allow|allow_foreground|allow_button|btn_allow|skip|not_now)",
            min_y=int(screen_h * 0.25),
            prefer="bottom",
        )
        if hit:
            return UiAction("tap", hit[0], hit[1], hit[2], reason="permission_dialog_control")
        return UiAction("none", reason="permission_dialog_no_control")

    if obs.state == STATE_CONSENT_MODAL:
        # Handle scrollable multi-step privacy/welcome slides where CTA is below the fold
        if ("content tailored to" in low or "set and save the app" in low) and "not right now" not in low:
            return UiAction("scroll_up", label="scroll:consent_slide", reason="reveal_consent_cta")
        hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^(yes,?\s*i\s*accept|agree and continue|accept all|accept|i agree|agree|i understand|understand|skip for now|not right now|keep notifications off|continue|skip|not now|no thanks|maybe later|later|ok|got it|done|dismiss|close|confirm)$",
            id_rx=r"(accept|agree|consent|continue|skip|dismiss|close|btn_ok|next)",
            min_y=int(screen_h * 0.20),
            prefer="bottom",
        )
        if hit:
            return UiAction("tap", hit[0], hit[1], hit[2], reason="consent_modal_control")
        return UiAction("none", reason="consent_modal_no_control")

    if obs.state == STATE_SEARCH_EMPTY_STATE:
        # If query results are already visible, pick the matching city row first
        if preferred_query:
            res_hit = _find_control(
                nodes, boxes, screen_w, screen_h,
                text_rx=re.escape(preferred_query),
                min_y=int(screen_h * 0.16),
                prefer="top",
            )
            if res_hit:
                return UiAction("tap", res_hit[0], res_hit[1], f"pick:{res_hit[2]}", reason="search_pick_result")
        # Otherwise tap search box / "Search for location" CTA and enter preferred_query
        search_hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^(search for location|search address,?\s*city.*|add a place|search location|enter a location)$",
            id_rx=r"(search|location_input|edit_query|et_search)",
            min_y=int(screen_h * 0.05),
            prefer="top",
        )
        if search_hit:
            return UiAction("input_text", search_hit[0], search_hit[1], search_hit[2], text=preferred_query, reason="search_enter_query")
        return UiAction("input_text", int(screen_w * 0.45), int(screen_h * 0.095), "fallback:search_bar", text=preferred_query, reason="search_enter_query_fallback")

    if obs.state == STATE_LOGIN_WALL:
        # ONLY dismiss if an explicit optional skip/guest button is shown — NEVER try to bypass mandatory sign-in!
        skip_hit = _find_control(
            nodes, boxes, screen_w, screen_h,
            text_rx=r"^(skip|skip for now|not now|not right now|maybe later|continue as guest|browse as guest|no thanks|later)$",
            id_rx=r"(skip|guest|not_now|later)",
            min_y=40,
            prefer="bottom",
        )
        if skip_hit:
            return UiAction("tap", skip_hit[0], skip_hit[1], skip_hit[2], reason="optional_login_skip")
        return UiAction("none", reason="mandatory_login_wall")

    return UiAction("none", reason="unhandled_state")


class UiStateDriver:
    """Bounded state-driven overlay dismisser with repeated-action & stuck-screen loop detection."""

    def __init__(
        self,
        *,
        screen_w: int = 1080,
        screen_h: int = 2340,
        max_steps: int = 10,
        max_repeats: int = 2,
        live_domain_hints: tuple[str, ...] = (),
        preferred_query: str = "hong kong",
    ) -> None:
        self.screen_w = screen_w
        self.screen_h = screen_h
        self.max_steps = max_steps
        self.max_repeats = max(1, max_repeats)
        self.live_domain_hints = live_domain_hints
        self.preferred_query = preferred_query

    def drive_to_live_content(
        self,
        *,
        observe_fn: Callable[[int], tuple[bool, list[dict[str, Any]], str, list[dict[str, Any]]]],
        execute_fn: Callable[[UiAction], None],
        target_ready_fn: Callable[[list[dict[str, Any]], str], bool] | None = None,
        post_action_sleep_s: float = 0.0,
    ) -> DriverOutcome:
        """Drive the app from cold-start overlays to LIVE_APP_CONTENT (or abort safely on loop/gate).

        `observe_fn(step_idx)` returns `(in_foreground, vt_nodes, ocr_text, ocr_boxes)`.
        `execute_fn(action)` executes the chosen `UiAction` on the device/stub.
        """
        actions_taken: list[str] = []
        states_seen: list[str] = []
        action_fp_counts: dict[tuple[str, str, str], int] = {}
        same_fp_streak = 0
        prev_fp = ""
        last_obs: UiStateObservation | None = None
        last_views: list[dict[str, Any]] = []
        last_ocr = ""
        state_step_counts: dict[str, int] = {}

        for step_idx in range(self.max_steps):
            in_fg, views, ocr_text, ocr_boxes = observe_fn(step_idx)
            last_views = views
            last_ocr = ocr_text
            if not in_fg:
                return DriverOutcome(
                    reached_live=False,
                    final_state=last_obs.state if last_obs else "FOREGROUND_LOST",
                    stopped_reason="foreground_lost",
                    actions_taken=actions_taken,
                    states_seen=states_seen,
                    ui_script_blocked=False,
                    external_gate=False,
                    last_observation=last_obs,
                    last_views=last_views,
                    last_ocr_text=last_ocr,
                )

            obs = classify_ui_state(
                views,
                ocr_text,
                self.screen_w,
                self.screen_h,
                live_domain_hints=self.live_domain_hints,
            )
            last_obs = obs
            states_seen.append(obs.state)

            if target_ready_fn is not None:
                if target_ready_fn(views, ocr_text):
                    return DriverOutcome(
                        reached_live=True,
                        final_state=STATE_LIVE_APP_CONTENT,
                        stopped_reason="target_ready",
                        actions_taken=actions_taken,
                        states_seen=states_seen,
                        last_observation=obs,
                        last_views=views,
                        last_ocr_text=ocr_text,
                    )
                if obs.state == STATE_LIVE_APP_CONTENT:
                    # Still on cold-start splash / loading screen waiting for target UI or overlay
                    actions_taken.append("WAIT->target_not_ready")
                    if post_action_sleep_s > 0:
                        time.sleep(post_action_sleep_s)
                    continue
            elif obs.state == STATE_LIVE_APP_CONTENT:
                return DriverOutcome(
                    reached_live=True,
                    final_state=STATE_LIVE_APP_CONTENT,
                    stopped_reason="live_content_reached",
                    actions_taken=actions_taken,
                    states_seen=states_seen,
                    last_observation=obs,
                    last_views=views,
                    last_ocr_text=ocr_text,
                )

            if obs.fingerprint and obs.fingerprint == prev_fp:
                same_fp_streak += 1
            else:
                same_fp_streak = 0
                prev_fp = obs.fingerprint

            per_state_idx = state_step_counts.get(obs.state, 0)
            state_step_counts[obs.state] = per_state_idx + 1

            action = choose_dismiss_action(
                obs,
                views,
                ocr_boxes,
                self.screen_w,
                self.screen_h,
                preferred_query=self.preferred_query,
                step_index=per_state_idx,
            )

            if action.kind == "none":
                is_gate = obs.state == STATE_LOGIN_WALL
                return DriverOutcome(
                    reached_live=False,
                    final_state=obs.state,
                    stopped_reason=action.reason or "no_action_available",
                    actions_taken=actions_taken,
                    states_seen=states_seen,
                    ui_script_blocked=not is_gate,
                    external_gate=is_gate,
                    last_observation=obs,
                    last_views=views,
                    last_ocr_text=ocr_text,
                )

            # Repeated-action loop detection: abort before blindly tapping in circles
            key = (obs.state, action.signature, obs.fingerprint)
            seen_n = action_fp_counts.get(key, 0) + 1
            action_fp_counts[key] = seen_n
            if seen_n > self.max_repeats or same_fp_streak >= self.max_repeats + 1:
                return DriverOutcome(
                    reached_live=False,
                    final_state=obs.state,
                    stopped_reason=f"loop_detected:{obs.state}:{action.signature}",
                    actions_taken=actions_taken,
                    states_seen=states_seen,
                    ui_script_blocked=obs.state in BLOCKING_OVERLAY_STATES,
                    external_gate=obs.state == STATE_LOGIN_WALL,
                    last_observation=obs,
                    last_views=views,
                    last_ocr_text=ocr_text,
                )

            execute_fn(action)
            actions_taken.append(f"{obs.state}->{action.label or action.kind}")
            if post_action_sleep_s > 0:
                time.sleep(post_action_sleep_s)

        # Final observation after last action
        in_fg, views, ocr_text, _ = observe_fn(self.max_steps)
        last_views = views
        last_ocr = ocr_text
        if in_fg:
            obs = classify_ui_state(
                views, ocr_text, self.screen_w, self.screen_h, live_domain_hints=self.live_domain_hints
            )
            last_obs = obs
            states_seen.append(obs.state)
            if obs.state == STATE_LIVE_APP_CONTENT or (target_ready_fn and target_ready_fn(views, ocr_text)):
                return DriverOutcome(
                    reached_live=True,
                    final_state=STATE_LIVE_APP_CONTENT,
                    stopped_reason="live_content_reached_final",
                    actions_taken=actions_taken,
                    states_seen=states_seen,
                    last_observation=obs,
                    last_views=views,
                    last_ocr_text=ocr_text,
                )

        final_st = last_obs.state if last_obs else "UNKNOWN"
        return DriverOutcome(
            reached_live=False,
            final_state=final_st,
            stopped_reason="max_steps_exhausted",
            actions_taken=actions_taken,
            states_seen=states_seen,
            ui_script_blocked=(in_fg and final_st in BLOCKING_OVERLAY_STATES),
            external_gate=(in_fg and final_st == STATE_LOGIN_WALL),
            last_observation=last_obs,
            last_views=last_views,
            last_ocr_text=last_ocr,
        )


def run_device_ui_driver(
    dev: Any,
    pkg: str,
    aid: int | None,
    jdir: Path,
    *,
    ocr_module: Any,
    max_steps: int = 8,
    max_repeats: int = 2,
    live_domain_hints: tuple[str, ...] = (),
    preferred_query: str = "hong kong",
    target_ready_fn: Callable[[list[dict[str, Any]], str], bool] | None = None,
    post_action_sleep_s: float = 2.4,
    shot_prefix: str = "00_drv",
) -> DriverOutcome:
    """Convenience wrapper binding `UiStateDriver` to a live `FunctionalDevice`."""

    def _observe(step_i: int) -> tuple[bool, list[dict[str, Any]], str, list[dict[str, Any]]]:
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        fg_pkg, fg_id = dev.foreground_info()
        if fg_pkg != pkg:
            return False, [], "", []
        views = dev.dump_view_tree(fg_id or aid)
        shot = jdir / f"{shot_prefix}_{step_i:02d}.jpeg"
        dev.screenshot(shot)
        ocr_text = ""
        ocr_boxes: list[dict[str, Any]] = []
        if shot.exists():
            ocr_text, _ = ocr_module.extract_ocr_text(shot)
            if hasattr(ocr_module, "extract_ocr_boxes"):
                try:
                    ocr_boxes, _ = ocr_module.extract_ocr_boxes(shot)
                except Exception:
                    ocr_boxes = []
        return True, views, ocr_text, ocr_boxes

    def _execute(action: UiAction) -> None:
        if action.kind == "tap":
            dev.tap(action.x, action.y)
        elif action.kind == "system_back":
            dev.shell("uinput -K -d 2 -u 2", timeout=10)
        elif action.kind == "scroll_up":
            dev.scroll_up()
        elif action.kind == "input_text":
            dev.tap(action.x, action.y)
            time.sleep(1.5)
            # If tapping a CTA like "Search for location" opened a new screen, focus top search box
            if "search for location" in action.label.lower() or "add a place" in action.label.lower():
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.095))
                time.sleep(1.2)
            dev.input_hw_keys(action.text, press_enter=True)
            time.sleep(1.2)

    driver = UiStateDriver(
        screen_w=dev.width,
        screen_h=dev.height,
        max_steps=max_steps,
        max_repeats=max_repeats,
        live_domain_hints=live_domain_hints,
        preferred_query=preferred_query,
    )
    return driver.drive_to_live_content(
        observe_fn=_observe,
        execute_fn=_execute,
        target_ready_fn=target_ready_fn,
        post_action_sleep_s=post_action_sleep_s,
    )
