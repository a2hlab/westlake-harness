#!/usr/bin/env python3
"""l4_ocr.py -- Pluggable GPU/remote PaddleOCR (PP-OCRv5) oracle for Westlake L4 verdicts.

Closes the ~24% false-positive gap observed across HK Top 401-600 where GLES/Unity
apps render forced-update dialogs, resource downloaders, stuck ad loaders, or
splash-to-paywall/consent transitions directly into GPU textures invisible to
Android ViewTree dumps.

Backends (in priority order):
  1. Optional remote PaddleOCR HTTP endpoint (`--ocr-url` / `WESTLAKE_OCR_URL`)
     for dedicated OCR servers (e.g. GPU microservice), falling back cleanly on error.
  2. Local `rapidocr` running PaddleOCR PP-OCRv5 via ONNXRuntime
     (`CUDAExecutionProvider` on local NVIDIA GPU when available, automatic CPU fallback).
  3. Legacy `rapidocr_onnxruntime` (PP-OCRv3) fallback if `rapidocr` is absent.
  4. Graceful no-op (`""`) when no OCR backend is installed (keeps unit/CI hosts working).
"""
from __future__ import annotations

import base64
import json
import os
import re
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

_LOCAL_OCR_ENGINE: Any = None
_LOCAL_OCR_KIND: str = ""
_LOCAL_OCR_INIT_TRIED: bool = False


def normalize_nospace(text: str) -> str:
    """Lowercase, fold Latin diacritics, and strip whitespace/punctuation for OCR matching."""
    raw = (text or "").lower()
    folded = "".join(
        "".join(c for c in unicodedata.normalize("NFD", ch) if unicodedata.category(c) != "Mn")
        if "\u00c0" <= ch <= "\u024f"
        else ch
        for ch in raw
    )
    return re.sub(r"[^a-z0-9\u4e00-\u9fff\uac00-\ud7a3\u3040-\u30ff]+", "", folded)


# 1. Forced update / store redirect / app sunset / licensing / geo-block dialogs rendered in GLES textures
OCR_POLICY_WALL_RE = re.compile(
    r"(anewupdateisnowavailable|newupdateavailable|newversionupdate|versionupdatefound|"
    r"anewversionofthegame|anewversionofthisapp|anewversionof[a-z0-9]{1,32}isavailable|"
    r"thisversionisnolongersupported|"
    r"pleaseupdatetocontinue|pleaseupdatethegame|downloadthelatestversiontoenjoy|"
    r"pleaseupdatetothelatestversi[oc]n|tocontinueplayingpleaseupdate|"
    r"gotothestoretostartthedownload|upgradealert|updatere[qo]uired|"
    r"needsanupdate|appneedsanupdate|gotoupdate|updatetoplay|"
    r"willbeshutdownon|hasbeenshutdown|servicewillbeshutdown|servicehasbeendiscontinued|"
    r"appisnolongeravailable|appwillbediscontinued|"
    r"checkthatgoogleplayisenabled|googleplayisnotenabled|playintegrity|"
    r"confirmyouareahuman|verifyyouarehuman|pressandholdtoconfirm.*human|"
    r"areyouahuman.*notabot|humanverification|"
    r"notavailableinyourcountry|notavailableinyourregion|unavailableinyourregion|"
    r"patchn[go]tes?.*up[do]ate|up[do]atenow|ob\d{2}.*patchn[go]tes?|"
    r"版本過舊|版本过旧|需要更新|請更新到最新版本|请更新到最新版本|當前地區不支援|当前地区不支持|"
    r"새로운버전의앱이있습니다|업데이트후이용|업데이트가필요합니다|최신버전으로업데이트)",
    re.I,
)

# 2. Active resource downloaders / resource checkers / stuck ad-wait or slow-server loaders
OCR_LOADER_RE = re.compile(
    r"(downloadingresources|downloadingupdateresources|正在下载资源|正在下載資源|"
    r"正在下载資源|正在下載资源|正在检查资?源|正在檢查資?源|checkingresources|updatingresources|"
    r"thisactionmaycontains?adspleasewait|thisprocessmaycontains?ads|loadingadspleasewait|"
    r"connectiontakeslongerthanusual|detectingthecurrentserver|"
    r"(?:下载|下載)[\u4e00-\u9fffa-z0-9]{0,6}\d{1,2}(?:\.\d+)?%)",
    re.I,
)

# 2b. Raw-text byte-ratio, CJK fraction asset downloader, & ad-wait loader pattern matched BEFORE stripping punctuation/spaces
# (e.g. '2.8/32.8MB', '101.34M/1.02G', '下載中1/36', 'Showing ad...')
OCR_RAW_LOADER_RE = re.compile(
    r"(?:(?:\b|\()\d+(?:\.\d+)?\s*[kmgt]?i?b?\s*/\s*\d+(?:\.\d+)?\s*[kmgt]i?b\b|"
    r"(?:下载中|下載中)\s*\d+\s*/\s*\d+|"
    r"\bshowing\s+ads?\b)",
    re.I,
)

# 2c. Explicit in-app request/connection, hardware capability, age-restriction dead-end, or GMS updating error dialogs
OCR_ERROR_WALL_RE = re.compile(
    r"(failedtoperformarequest|connectionissueonyourside|cannotopenthisfile|"
    r"unabletoinitialize(?:vulkan)?graphics|requiresfullvulkan|"
    r"opencamerafailed|failedtoopencamera|pleasegrantcamerapermission|cameranotavailable|"
    r"googleplayservicesupdating|updatinggoogleplayservices|"
    r"somethingwentwrong.*tryagain|unabletoconnect.*tryagain|"
    r"failedtoconnect.*tryagain|connectionfailed.*(?:retry|tryagain)|"
    r"networkconnectionfailure.*(?:retry|tryagain)|"
    r"networkerror.*(?:retry|tryagain)|servererror.*(?:retry|tryagain)|"
    r"nointernetconnection.*(?:retry|tryagain)|checkyourinternetconnection.*(?:retry|tryagain)|"
    r"oopsyoureoffline|pleasegoonlineandtryagain|youreoffline.*tryagain|youareoffline.*tryagain|"
    r"unabletoplay.*unavailableduetoagerestrictions|unavailableduetoagerestrictions)",
    re.I,
)

# 2c2. Pure full-screen legal ToS WebView or Cookie-Banner-only screen (caught even when raw verdict is PASS_L4_LOGIN_GATED,
# provided BOTH post & BG/FG match and NO interactive login controls appear on BG/FG)
OCR_LEGAL_OR_COOKIE_ONLY_RE = re.compile(
    r"(pleasereadthesetermsofusecarefully.*bindingcontract|"
    r"section1introduction.*youragreementtothesetermsofservice|"
    r"weusecookiestoofferyou.*personalizecontent.*analyzetraffic|"
    r"weusecookies.*personalizecontent.*socialmediafeatures)",
    re.I,
)
OCR_LOGIN_CONTROL_RE = re.compile(
    r"(signin|login|createaccount|continuewithgoogle|continuewithemail|continuewithphone|"
    r"continuewithfacebook|joinwithemail|enteremailaddress|authorize.*accessyouraccount)",
    re.I,
)

# 2d. Permission-rationale-only and cookie-consent-only walls (for stuck INTERACTIVE paths)
OCR_PERMISSION_WALL_RE = re.compile(
    r"(needspermissionto|allow(?:calendar|camera|location|contacts|storage|microphone|notification)access|"
    r"grant(?:calendar|camera|location|contacts)permission|"
    r"ativesualocaliza|precisaremosdepermiss)",
    re.I,
)

OCR_COOKIE_CONSENT_RE = re.compile(
    r"(nosusamoscookies|weusecookiesand(?:other)?similartechnologies|"
    r"politicadeprivacidade.*prosseguir|acceptcookies.*privacypolicy)",
    re.I,
)

OCR_FEEDBACK_DEADEND_RE = re.compile(
    r"(thankyouforhelpingusimproveourproducts)",
    re.I,
)

# 3. Single-step splash -> paywall / consent / age-gate walls (only when no post-wall interaction occurred)
OCR_SINGLE_STEP_GATE_RE = re.compile(
    r"(startlikeapro.*unlockallfeatures|unlockallfeatures.*startfreetrial|"
    r"gopremium.*unlockallfeatures|unlockallfeaturesandremoveads.*openlimitedversion|"
    r"onlyafteragreeingto.*termsofservice|"
    r"acceptandagreetothetermsofserviceandprivacypolicy.*acceptandcontinue|"
    r"pleasereadandacceptourterms|bychoosingacceptyouconfirm|"
    r"pleaseenteryourbirthmonthandyear|agreetoourtermsandconditionsandprivacypolicy)",
    re.I,
)

# 4. Persistent paywall-only screen (both post-interact and BG/FG remain on subscription terms without follow-up tap2)
OCR_PAYWALL_ONLY_RE = re.compile(
    r"(getfullaccess.*cancelanytimeautorenewable.*subscriptionterms|"
    r"cancelanytimeautorenewable.*subscriptionterms.*billed|"
    r"startfreetrial.*subscriptionisbilledafterthetrialends)",
    re.I,
)

# 4b. Persistent subscription paywall even with an animated/carousel backdrop (both post and BG/FG keep auto-renewal + legal footer)
OCR_CAROUSEL_PAYWALL_RE = re.compile(
    r"(autorenewalcancelanytime.*privacypolicyandtermsandconditions|"
    r"privacypolicyandtermsandconditions.*autorenewalcancelanytime)",
    re.I,
)

# 4c. Persistent CCPA / GDPR / IAB TCF v2 / EULA / legal ToS consent walls (matched on BOTH post & BG/FG)
OCR_PERSISTENT_CONSENT_RE = re.compile(
    r"(mydatapreferences.*(?:dontsellorsharemydata|allowthesaleorsharingofmydata)|"
    r"pleasereadthesetermscarefully.*legalagreementbetweenyou|"
    r"^termsofserviceprivacypolicy|^termsofservice.*pleasereadthesetermscarefully|"
    r"pleaseacceptourtermsofuseandprivacypolicy|bypressingacceptyouconfirm|"
    r"weandourpartnersneedyourconsent|storageandprocessingofdataforpersonalizedadvertising|"
    r"freewithads.*privacycenter|"
    r"processpersonalanddevicedata.*thirdpartyvendors|"
    r"storeandoraccessinformationonadevice.*personalisedadvertising|"
    r"legitimateinterest.*vendorlist|"
    r"termsofagreement.*enduserlicenseagreement|"
    r"wehaveupdatedthe.*privacypolicy.*pleaseagreetoacceptallchanges|"
    r"clickontheprivacypolicybelow.*pleaseagreetoaccept|"
    r"classactionwaiverandarbitrationclause|"
    r"termsandprivacynotice.*bytappingaccept)",
    re.I,
)

# 4c2. Terms-and-conditions onboarding gate that transitions only to a Privacy Policy legal page
OCR_TOS_GATE_ENTRY_RE = re.compile(
    r"(termsandconditions.*readandagreetothe|readandagreetothe.*useragreement.*privacypolicy)",
    re.I,
)
OCR_PRIVACY_POLICY_PAGE_RE = re.compile(
    r"(私隱政策|隐私政策|privacypolicy)",
    re.I,
)

# 4d. Full-screen scareware / deceptive ad / external ad takeover interstitials
OCR_SCAREWARE_AD_RE = re.compile(
    r"(severelycompromisedby\d*viruses|secondstocleanup|"
    r"redirectedtothegoogleplay.*installtheapp|deviceisinfected.*viruses|"
    r"signuptobecomeadasher)",
    re.I,
)

# 4e. OHOS default browser home screen (external browser escape from an ad or gate link)
OCR_OH_BROWSER_HOME_RE = re.compile(
    r"(输入网址.*(?:百度|必应|大众点评|拼多多)|oh移植.*百度|浏览器.*输入网址)",
    re.I,
)
OCR_AGE_TOS_GATE_RE = re.compile(
    r"(whenwereyouborn.*termsofservice|enteryourage.*privacypolicy|"
    r"byplayingourgameyouconfirmyouaccept.*privacypolicy|"
    r"利用規約.*プライバシーポリシー.*同意)",
    re.I,
)


def _crop_content_rgb(img_path: Path, max_dim: int = 2400) -> np.ndarray:
    """Load screenshot and crop OS status/gesture bars without clipping landscape game buttons."""
    with Image.open(img_path) as im:
        rgb_im = im.convert("RGB")
        w, h = rgb_im.size
        if w > h:
            # Full-screen landscape apps have no top status bar and only a thin bottom gesture pill
            crop = (0, 0, w, int(h * 0.985))
        else:
            crop = (0, int(h * 0.045), w, int(h * 0.965))
        rgb_im = rgb_im.crop(crop)
        cw, ch = rgb_im.size
        scale = min(1.0, float(max_dim) / max(cw, ch))
        if scale < 1.0:
            rgb_im = rgb_im.resize((int(cw * scale), int(ch * scale)), Image.Resampling.LANCZOS)
        return np.asarray(rgb_im)


def _query_remote_ocr(img_path: Path, ocr_url: str, timeout: float = 10.0) -> str | None:
    """Call an optional remote PaddleOCR HTTP JSON endpoint (`{"image_base64": ...}`)."""
    try:
        raw_b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        payload = json.dumps({"image_base64": raw_b64}).encode("utf-8")
        req = urllib.request.Request(
            ocr_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            if isinstance(data.get("text"), str):
                return data["text"]
            for key in ("texts", "lines", "results"):
                val = data.get(key)
                if isinstance(val, list):
                    parts = []
                    for item in val:
                        if isinstance(item, str):
                            parts.append(item.strip())
                        elif isinstance(item, dict) and item.get("text"):
                            parts.append(str(item["text"]).strip())
                        elif isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[1], str):
                            parts.append(item[1].strip())
                    return " | ".join(p for p in parts if p)
        return None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def _get_local_ocr() -> tuple[Any, str]:
    """Lazily initialize local PaddleOCR PP-OCRv5 via RapidOCR (GPU CUDA when available)."""
    global _LOCAL_OCR_ENGINE, _LOCAL_OCR_KIND, _LOCAL_OCR_INIT_TRIED
    if _LOCAL_OCR_INIT_TRIED:
        return _LOCAL_OCR_ENGINE, _LOCAL_OCR_KIND
    _LOCAL_OCR_INIT_TRIED = True

    use_cuda = False
    try:
        import onnxruntime as ort

        if hasattr(ort, "preload_dlls"):
            try:
                ort.preload_dlls()
            except Exception:
                pass
        use_cuda = "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:
        use_cuda = False

    try:
        from rapidocr import ModelType, OCRVersion, RapidOCR

        params: dict[str, Any] = {
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.MOBILE,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.MOBILE,
        }
        if use_cuda:
            params["EngineConfig.onnxruntime.use_cuda"] = True
            params["EngineConfig.onnxruntime.cuda_ep_cfg.device_id"] = 0
        _LOCAL_OCR_ENGINE = RapidOCR(params=params)
        _LOCAL_OCR_KIND = "rapidocr_v5_cuda" if use_cuda else "rapidocr_v5_cpu"
        return _LOCAL_OCR_ENGINE, _LOCAL_OCR_KIND
    except Exception:
        pass

    try:
        from rapidocr_onnxruntime import RapidOCR as LegacyRapidOCR

        _LOCAL_OCR_ENGINE = LegacyRapidOCR()
        _LOCAL_OCR_KIND = "rapidocr_v3_legacy"
        return _LOCAL_OCR_ENGINE, _LOCAL_OCR_KIND
    except Exception:
        _LOCAL_OCR_ENGINE = None
        _LOCAL_OCR_KIND = "unavailable"
        return None, _LOCAL_OCR_KIND


def extract_ocr_text(
    img_path: Path,
    ocr_url: str = "",
    min_score: float = 0.45,
) -> tuple[str, str]:
    """Extract readable UI text from a screenshot content area.

    Returns `(joined_text, backend_name)`.
    """
    if not img_path or not img_path.exists():
        return "", "missing_file"

    url = (ocr_url or os.environ.get("WESTLAKE_OCR_URL", "")).strip()
    if url:
        remote_txt = _query_remote_ocr(img_path, url)
        if remote_txt is not None:
            return remote_txt, "remote_http"

    engine, kind = _get_local_ocr()
    if engine is None:
        return "", kind or "unavailable"

    try:
        arr = _crop_content_rgb(img_path)
        if kind.startswith("rapidocr_v5"):
            res = engine(arr)
            txts = getattr(res, "txts", None) or []
            scores = getattr(res, "scores", None) or [1.0] * len(txts)
            kept = [str(t).strip() for t, sc in zip(txts, scores) if str(t).strip() and float(sc) >= min_score]
            return " | ".join(kept), kind
        res, _ = engine(arr)
        if not res:
            return "", kind
        kept = [str(row[1]).strip() for row in res if len(row) >= 3 and float(row[2]) >= min_score]
        return " | ".join(k for k in kept if k), kind
    except Exception:
        return "", f"{kind}_error"


def evaluate_ocr_verdict_gate(
    *,
    raw_verdict: str,
    ocr_post: str,
    ocr_bg_fg: str,
    inter: dict[str, Any],
    transitions: int,
    vt_count: int,
    external_handoff: bool = False,
) -> tuple[str | None, str]:
    """Fail-closed OCR verdict adjudication for automated `PASS_L4_*` candidates.

    Returns `(override_verdict, reason)` or `(None, "")` when the pass is confirmed clean.
    """
    if not str(raw_verdict).startswith("PASS_L4_"):
        return None, ""

    ns5 = normalize_nospace(ocr_post)
    ns6 = normalize_nospace(ocr_bg_fg)
    ns_all = normalize_nospace(f"{ocr_post} | {ocr_bg_fg}")

    # 1. Forced update / store download / geo / Play wall rendered in GLES textures
    m_pol = OCR_POLICY_WALL_RE.search(ns_all)
    if m_pol:
        return "BLOCKED_POLICY", f"ocr policy/update wall: {m_pol.group(0)[:60]}"

    # 2. Active resource downloader / resource check / ad-wait loader (normalized + raw byte-ratio)
    raw_all = f"{ocr_post or ''} | {ocr_bg_fg or ''}"
    m_raw_load = OCR_RAW_LOADER_RE.search(raw_all)
    if m_raw_load:
        return "DEGRADED", f"ocr active loader/resource download: {m_raw_load.group(0)[:60]}"
    m_load = OCR_LOADER_RE.search(ns_all)
    if m_load:
        return "DEGRADED", f"ocr active loader/resource download: {m_load.group(0)[:60]}"

    # Detect rising standalone percentage progress bar between post-interact and BG/FG frames
    p5 = re.findall(r"\b(\d{1,2})(?:\.\d+)?%", ocr_post or "")
    p6 = re.findall(r"\b(\d{1,2})(?:\.\d+)?%", ocr_bg_fg or "")
    if p5 and p6 and int(p6[0]) > int(p5[0]) and len(ns5) <= 60 and len(ns6) <= 60:
        return "DEGRADED", f"ocr rising download progress: {p5[0]}% -> {p6[0]}%"

    # 2b. Explicit in-app request/connection failure or age-restriction dead-end dialog
    m_err = OCR_ERROR_WALL_RE.search(ns_all)
    if m_err:
        return "DEGRADED", f"ocr error/connection failure dialog: {m_err.group(0)[:60]}"

    # 2c. Pure legal ToS WebView or Cookie-Banner-only screen without any login controls
    # (applies to both INTERACTIVE and LOGIN_GATED when BOTH post & BG/FG remain on the legal/cookie page)
    if (
        OCR_LEGAL_OR_COOKIE_ONLY_RE.search(ns5)
        and OCR_LEGAL_OR_COOKIE_ONLY_RE.search(ns6)
        and not OCR_LOGIN_CONTROL_RE.search(ns6)
    ):
        return "DEGRADED", "ocr persistent legal ToS / cookie-banner-only page without app or login controls"

    # Remaining heuristics apply strictly to PASS_L4_INTERACTIVE (never downgrade genuine PASS_L4_LOGIN_GATED)
    if raw_verdict != "PASS_L4_INTERACTIVE":
        return None, ""

    sc = float(inter.get("diff_scroll") or 0.0)
    t1 = float((inter.get("tap1") or {}).get("rms_diff") or 0.0)
    t2 = float((inter.get("tap2") or {}).get("rms_diff") or 0.0)
    active_steps = sum(1 for d in (sc, t1, t2) if d >= 1.5)

    # 3. Ad-only interstitial + external browser handoff (never reached app's own UI)
    if (transitions == 0 or external_handoff) and (
        "advertisement" in ns6 or "continuetoapp" in ns6
    ):
        return "DEGRADED", "ocr app-open advertisement interstitial without app UI interaction"

    # 4. Splash -> paywall / consent / age-gate with no post-gate UI interaction
    if (
        (OCR_SINGLE_STEP_GATE_RE.search(ns_all) and (t2 < 2.5 or active_steps <= 1))
        or (OCR_SINGLE_STEP_GATE_RE.search(ns6) and not OCR_SINGLE_STEP_GATE_RE.search(ns5) and t1 < 2.0)
    ):
        return (
            "DEGRADED",
            f"ocr splash-to-paywall/consent gate without follow-up interaction (steps={active_steps}, tap2={t2})",
        )

    # 4b. Persistent subscription paywall (post and BG/FG remain on Subscription Terms with tap2 static, or animated paywall carousel)
    if (
        (t2 < 2.5 and OCR_PAYWALL_ONLY_RE.search(ns5) and OCR_PAYWALL_ONLY_RE.search(ns6))
        or (OCR_CAROUSEL_PAYWALL_RE.search(ns5) and OCR_CAROUSEL_PAYWALL_RE.search(ns6))
    ):
        return (
            "DEGRADED",
            f"ocr persistent paywall-only screen without app entry (steps={active_steps}, tap2={t2})",
        )

    # 4c. Undismissed privacy-policy / CCPA / GDPR / TCF / EULA / legal ToS consent wall (persistent on both post & BG/FG)
    if (
        (t2 < 2.5 and ns5.startswith("privacypolicy") and ns6.startswith("privacypolicy"))
        or (OCR_PERSISTENT_CONSENT_RE.search(ns5) and OCR_PERSISTENT_CONSENT_RE.search(ns6))
        or (
            (t1 < 2.5 or active_steps <= 1)
            and OCR_TOS_GATE_ENTRY_RE.search(ns5)
            and OCR_PRIVACY_POLICY_PAGE_RE.search(ns6)
        )
    ):
        return (
            "DEGRADED",
            f"ocr persistent privacy/consent gate without dismissal (steps={active_steps}, tap2={t2})",
        )

    # 4c2. Full-screen scareware / deceptive ad / external ad takeover interstitial
    m_scare = OCR_SCAREWARE_AD_RE.search(ns_all)
    if m_scare:
        return (
            "DEGRADED",
            f"ocr full-screen ad/scareware takeover without app entry: {m_scare.group(0)[:60]}",
        )

    # 4c3. Escaped to OHOS browser home page during interaction without in-app entry
    tap1_fg = str((inter.get("tap1") or {}).get("fg") or "")
    if OCR_OH_BROWSER_HOME_RE.search(ns5) and (
        OCR_AGE_TOS_GATE_RE.search(ns6)
        or (tap1_fg == "ohos.samples.browser1" and t2 < 2.5 and vt_count == 0)
    ):
        return (
            "DEGRADED",
            f"ocr external OHOS browser escape without app entry (sc={sc}, tap1={t1}, vt={vt_count})",
        )

    # 4d. Persistent permission-rationale-only screen (or permission rationale -> cookie consent wall)
    if OCR_PERMISSION_WALL_RE.search(ns5) and (
        OCR_PERMISSION_WALL_RE.search(ns6) or OCR_COOKIE_CONSENT_RE.search(ns6)
    ):
        return (
            "DEGRADED",
            f"ocr permission/cookie gate without app content entry (steps={active_steps}, tap2={t2})",
        )

    # 4e. Feedback-only dead-end toast after hardware/compatibility error dialog (#736 NBA 2K Mobile)
    if t2 < 2.5 and len(ns5) <= 64 and len(ns6) <= 64 and OCR_FEEDBACK_DEADEND_RE.search(ns6):
        return (
            "DEGRADED",
            f"ocr feedback-only dead-end dialog without app entry (steps={active_steps}, tap2={t2})",
        )

    # 5. Stuck LOADING splash, static single-label zero-ViewTree splash, or zero-text cycling backdrop
    if re.fullmatch(r"(?:now)?loading\d{0,3}", ns5) and re.fullmatch(r"(?:now)?loading\d{0,3}", ns6):
        return (
            "DEGRADED",
            f"ocr stuck loading splash across post-interact and BG/FG (vt={vt_count}, steps={active_steps})",
        )
    if (
        0 < len(ns5) <= 18
        and ns5 == ns6
        and vt_count == 0
        and len([p for p in (ocr_post or "").split("|") if p.strip()]) <= 2
    ):
        return (
            "DEGRADED",
            f"ocr static single-label splash with zero ViewTree ({ns5!r}, vt=0)",
        )
    if len(ns5) <= 8 and len(ns6) <= 8 and vt_count == 0 and active_steps <= 1:
        return (
            "DEGRADED",
            f"ocr zero-text cycling backdrop with no interactive controls (vt=0, steps={active_steps})",
        )

    return None, ""
