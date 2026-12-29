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


# 1. Forced update / store redirect / app sunset / licensing / geo-block / anti-tamper dialogs rendered in GLES textures
OCR_POLICY_WALL_RE = re.compile(
    r"(anewupdateisnowavailable|newupdateavailable|newversionupdate|versionupdatefound|"
    r"anewversionofthegame|anewversionofthisapp|anewversionof[a-z0-9]{1,32}isavailable|"
    r"thisversionisnolongersupported|versionoutdated|"
    r"pleaseupdatetocontinue|pleaseupdatethegame|downloadthelatestversiontoenjoy|"
    r"pleaseupdatetothelatestversi[oc]n|pleaseupdateapptolatestversion|"
    r"pleasedownloadthelatestclient|"
    r"tocontinueplayingpleaseupdate|downloadfailedbecausetheresourcescouldnotbefound|"
    r"gotothestoretostartthedownload|upgradealert|updatere[qo]uired|"
    r"needsanupdate|appneedsanupdate|gotoupdate|updatetoplay|"
    r"willbeshutdownon|hasbeenshutdown|servicewillbeshutdown|servicehasbeendiscontinued|"
    r"appisnolongeravailable|appwillbediscontinued|"
    r"checkthatgoogleplayisenabled|googleplayisnotenabled|playintegrity|"
    r"liappalert|tampering.*forsecuritypurposes|"
    r"请使用真实设备登录|請使用真實設備登錄|请使用真实设备|請使用真實設備|"
    r"检测到模拟器|檢測到模擬器|不支持模拟器|不支援模擬器|"
    r"pleaseusearealdevice|emulatordetected|virtualdevicenotsupported|cannotrunonanemulator|"
    r"confirmyouareahuman|verifyyouarehuman|pressandholdtoconfirm.*human|"
    r"areyouahuman.*notabot|humanverification|"
    r"notavailableinyourcountry|notavailableinyourregion|unavailableinyourregion|"
    r"patchn[go]tes?.*up[do]ate|up[do]atenow|ob\d{2}.*patchn[go]tes?|"
    r"版本過舊|版本过旧|需要更新|請更新到最新版本|请更新到最新版本|當前地區不支援|当前地区不支持|"
    r"新版本更新|下载并畅玩最新版本|下載並暢玩最新版本|更新至最新版本|更新到最新版本|"
    r"升级至最新版本|升級至最新版本|发现新版本.*更新|發現新版本.*更新|强制更新|強制更新|"
    r"清除play商店的缓存|清除play商店的快取|请前往.*更新|請前往.*更新|"
    r"새로운버전의앱이있습니다|업데이트후이용|업데이트가필요합니다|최신버전으로업데이트)",
    re.I,
)

# 2. Active resource downloaders / resource checkers / stuck ad-wait or slow-server loaders
OCR_LOADER_RE = re.compile(
    r"(downloadingresources|downloadingupdateresources|正在下载资源|正在下載資源|"
    r"正在下载資源|正在下載资源|正在检查资?源|正在檢查資?源|checkingresources|updatingresources|"
    r"checkingrequiredfiles|timeremainingkbs|initializingpleasewait|正在初始化(?:请稍候|請稍候)|"
    r"hangtightwhilewefinishup|thisistakingsometime.*finishup|"
    r"thisaction(?:may|can)contains?ads|thisprocessmaycontains?ads|loadingadspleasewait|"
    r"connectiontakeslongerthanusual|detectingthecurrentserver|"
    r"连接时间.{0,3}平时|連接時間.{0,3}平時|我们已经意识到这个问题.*修复|我們已經意識到這個問題.*修復|"
    r"已检测到服务器|已檢測到伺服器|正在检测.*服务器|正在檢測.*伺服器|"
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

# 2c. Explicit in-app request/connection, hardware capability, browser-missing, translation-offline, age-restriction, or GMS updating error dialogs
OCR_ERROR_WALL_RE = re.compile(
    r"(failedtoperformarequest|connectionissueonyourside|cannotopenthisfile|"
    r"browserapplicationnotfound|pleaseinstallawebbrowser|nowebbrowserfound|"
    r"noappscanperformthisaction|"
    r"无法打开此文件|無法開啟此檔案|没有应用可执行此操作|沒有應用程式可執行此操作|"
    r"找不到可打开.*应用|找不到可開啟.*應用|ファイルを開けません|이파일을열수없습니다|"
    r"failedtoobtainserverdata|pleasecheckthenetworkortryagain|"
    r"serverdataerror|servertimeout|serverbusy|serverunavailable|connectionerror.*(?:retry|tryagain|error\d{4,})|"
    r"canttranslate.*checkyourconnection|cannottranslate.*checkyourconnection|"
    r"已停用.*(?:无法显示|無法顯示)|系统无法显示您的|系統無法顯示您的|"
    r"请在设置中重新开启|請在設定中重新開啟|calendarstorageisdisabled|cannotshowyourcalendar|"
    r"unabletoinitialize(?:vulkan)?graphics|requiresfullvulkan|"
    r"opencamerafailed|failedtoopencamera|pleasegrantcamerapermission|cameranotavailable|"
    r"googleplayservicesupdating|updatinggoogleplayservices|"
    r"somethingwentwrong.*tryagain|unabletoconnect.*tryagain|"
    r"failedtoconnect.*tryagain|connectionfailed.*(?:retry|tryagain)|"
    r"networkconnectionfailure.*(?:retry|tryagain)|"
    r"networkerror.*(?:retry|tryagain)|servererror.*(?:retry|tryagain)|"
    r"nointernetconnection.*(?:retry|tryagain)|checkyourinternetconnection.*(?:retry|tryagain)|"
    r"oopsyoureoffline|pleasegoonlineandtryagain|youreoffline.*tryagain|youareoffline.*tryagain|"
    r"获取服务器数据失败|獲取服務器數據失敗|取得伺服器資料失敗|"
    r"(?:请检查网络|請檢查網絡|請檢查網路|检查网络连接|檢查網絡連接|檢查網路連線).*(?:重试|重試|稍后|稍後)|"
    r"(?:网络连接失败|網絡連接失敗|網路連線失敗|无法连接到?服务器|無法連接到?伺服器|无法连接网络|無法連接網絡|"
    r"无网络连接|無網絡連接|無網路連線|网络异常|網絡異常|服务器错误|伺服器錯誤|加载失败|載入失敗|讀取失敗).*(?:重试|重試|稍后|稍後|取消|确定|確定)|"
    r"ネットワークエラー|接続に失敗|インターネット接続を確認|네트워크오류|연결할수없습니다|"
    r"unabletoplay.*unavailableduetoagerestrictions|unavailableduetoagerestrictions)",
    re.I,
)

# 2c2. Pure full-screen legal ToS / User Agreement WebView or Cookie-Banner-only screen (caught even when raw verdict is PASS_L4_LOGIN_GATED,
# provided BOTH post & BG/FG match and NO interactive login controls appear on BG/FG)
OCR_LEGAL_OR_COOKIE_ONLY_RE = re.compile(
    r"(pleasereadthesetermsofusecarefully.*bindingcontract|"
    r"(?:section)?1introduction.*(?:youragreementtothesetermsofservice|legallybindingagreementbetween|referredtoastermsofservice)|"
    r"useragreement.*1introduction.*legallybindingagreement|"
    r"(?:第1[节節].*(?:简介|簡介)).*(?:服务条款|服務條款|使用条款|使用條款|用户协议|用戶協議)|"
    r"具有法律[约約]束.*契[约約]|"
    r"didomiprivacymanagement|(?:选择合作商|選擇合作商).*(?:所有合作商|保存)|"
    r"管理(?:我们|我們)的合作商.*合作商|googleadsmeasurement.*googleadsense|"
    r"donotshareorsellmypersonalinformation.*(?:manageourpartners|learnmore|agreeandcontinue)|"
    r"weusecookiestoofferyou.*personalizecontent.*analyzetraffic|"
    r"weusecookies.*personalizecontent.*socialmediafeatures)",
    re.I,
)
OCR_LOGIN_CONTROL_RE = re.compile(
    r"(signin|login|createaccount|continuewithgoogle|continuewithemail|continuewithphone|"
    r"continuewithfacebook|joinwithemail|enteremailaddress|authorize.*accessyouraccount)",
    re.I,
)
# Stronger login-form indicator used to ensure genuine sign-in screens (with explicit
# OAuth / email / phone / password inputs) are never mistaken for paywall overlays
OCR_STRONG_LOGIN_FORM_RE = re.compile(
    r"(continuewithgoogle|continuewithemail|continuewithphone|continuewithfacebook|continuewithapple|"
    r"enter(?:your)?email|emailaddress|phonenumber|password|createaccount|signupfree|loginwithinstagram)",
    re.I,
)

# 2d. Permission-rationale-only, OS permission dialog, and cookie-consent-only walls (for stuck INTERACTIVE paths)
OCR_PERMISSION_WALL_RE = re.compile(
    r"(needspermissionto|allow(?:calendar|camera|location|contacts|storage|microphone|notification)access|"
    r"grant(?:calendar|camera|location|contacts)permission|"
    r"permission(?:s)?(?:is|are)?required(?:inordertocontinue|tocontinue|touse)?|"
    r"wouldliketoaccessyour(?:location|camera|photos|contacts|storage|microphone|notifications?)|"
    r"enableaccess.*dismiss|"
    r"onlywhileusingtheapp.*dontallow|whileusingtheapp.*dontallow|"
    r"需要的权限.*(?:允许|允許)|需要的權限.*(?:允许|允許)|"
    r"需要(?:位置|相机|相機|存储|存儲|定位|权限|權限).*(?:继续|繼續|开启|開啟|允许|允許)|"
    r"读取媒体文件的权限|讀取媒體文件的權限|请给予.*权限|請給予.*權限|"
    r"禁止.*(?:允许|允許)|允许.*访问.*(?:照片|媒体|位置|相机|通讯录|麦克风|文件)|"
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
    r"confirmthatyouhavereadandunderstood.*termsofservice|"
    r"respectsyourprivacy.*collectrequireddiagnosticdata|"
    r"pleaseenteryourbirthmonthandyear|agreetoourtermsandconditionsandprivacypolicy)",
    re.I,
)

# 4. Persistent paywall-only screen (both post-interact and BG/FG remain on full-screen subscription paywall)
OCR_PAYWALL_ONLY_RE = re.compile(
    r"(getfullaccess.*cancelanytimeautorenewable.*subscriptionterms|"
    r"cancelanytimeautorenewable.*subscriptionterms.*billed|"
    r"startfreetrial.*subscriptionisbilledafterthetrialends|"
    r"startlikeapro.*unlockallfeatures.*(?:startfreetrial|premium.*basic|bycontinuingyouagree)|"
    r"unlockallfeatures.*startfreetrial.*bycontinuingyouagree|"
    r"yoursubscriptionautorenews.*unlesscanceled|"
    r"subscriptionsautomaticallyrenewunlessautorenewisdisabled|"
    r"subscriptionsaremanagedvia.*googleplaybilling.*renewautomatically|"
    r"chooseyourplan.*(?:enablefreetrial|freetrial).*(?:perweek|permonth|peryear)|"
    r"3dayfreetrial.*thenperweek.*autorenewable|"
    r"(?:start(?:your)?freetrial|days?freetrial).*(?:automaticallyrenew|autorenew).*cancelanytime|"
    r"(?:automaticallyrenew|autorenew).*24hours(?:inadvance)?beforethe(?:currentperiod|endof)|"
    r"subscriptionisbilledperiodically.*afterthetrialperiod|"
    r"cancel(?:duringthetrialperiod|anytime).*24hours(?:inadvance)?beforethe(?:currentperiod|endof)|"
    r"(?:unlockeverything|unlockall|unlockpro|gopremium|tryforfree|start(?:your)?freetrial|freetrial).*(?:cancelanytime.*restorepurchase|restorepurchase.*cancelanytime)|"
    r"(?:cancelanytime.*restorepurchase|restorepurchase.*cancelanytime).*(?:tryforfree|freetrial|unlockeverything|unlockall|week|month|year)|"
    r"(?:免费试用|免費試用).*(?:自动续订|自動續訂|自动续费|自動續費)|"
    r"(?:随时取消|隨時取消).*(?:自动续订|自動續訂|自动续费|自動續費)|"
    r"無料トライアル.*自動更新|무료체험.*자동갱신)",
    re.I,
)

# 4a2. Broken Play-Billing subscription paywall showing bare '/week', '/month', '/year' with no loaded price
OCR_RAW_EMPTY_PRICE_PAYWALL_RE = re.compile(
    r"(?:^|[\s|])/(?:week|month|year|wk|mo|yr)\b",
    re.I,
)

# 4b. Persistent subscription paywall even with an animated/carousel backdrop (both post and BG/FG keep auto-renewal + legal footer)
OCR_CAROUSEL_PAYWALL_RE = re.compile(
    r"(autorenewalcancelanytime.*privacypolicyandtermsandconditions|"
    r"privacypolicyandtermsandconditions.*autorenewalcancelanytime)",
    re.I,
)

# 4c. Persistent CCPA / GDPR / IAB TCF v2 / EULA / legal ToS / CJK privacy consent walls (matched on BOTH post & BG/FG)
OCR_PERSISTENT_CONSENT_RE = re.compile(
    r"(mydatapreferences.*(?:dontsellorsharemydata|allowthesaleorsharingofmydata)|"
    r"pleasereadthesetermscarefully.*legalagreementbetweenyou|"
    r"^termsofserviceprivacypolicy|^termsofservice.*pleasereadthesetermscarefully|"
    r"pleaseacceptourtermsof(?:use|service)andprivacypolicy|bypressingacceptyouconfirm|"
    r"pleasereadandaccept.*termsconditions.*(?:continuoususe|touse|tocontinue)|"
    r"confirmthatyouhavereadandunderstood.*termsofservice|"
    r"respectsyourprivacy.*collectrequireddiagnosticdata|"
    r"termsandconditions.*readandagreetothe.*(?:useragreement|privacypolicy)|"
    r"weandourpartnersneedyourconsent|storageandprocessingofdataforpersonalizedadvertising|"
    r"freewithads.*privacycenter|"
    r"processpersonalanddevicedata.*thirdpartyvendors|"
    r"storeandoraccessinformationonadevice.*personalisedadvertising|"
    r"legitimateinterest.*vendorlist|"
    r"termsofagreement.*enduserlicenseagreement|"
    r"wehaveupdatedthe.*privacypolicy.*pleaseagreetoacceptallchanges|"
    r"clickontheprivacypolicybelow.*pleaseagreetoaccept|"
    r"classactionwaiverandarbitrationclause|"
    r"termsandprivacynotice.*bytappingaccept|"
    r"legaltermsandprivacy.*(?:termsofuse|privacypolicy|cookies)|"
    r"byclickingagreeyouagreetothetermsofuse|collectionanduseofyourinformationbycookies|"
    r"(?:条款与隐私|條款與隱私|条款及细则|條款及細則).*(?:同意并继续|同意並繼續|使用条款|使用條款|隐私权政策|隱私權政策|隐私政策|隱私政策)|"
    r"本人同意(?:条款|條款).*(?:隐私政策|隱私政策)|"
    r"(?:隐私政策|隱私政策|用户协议|用戶協議|服务条款|服務條款).*(?:同意并继续|同意並繼續|阅读并同意|閱讀並同意))",
    re.I,
)

# 4c-region. Static unsubmitted region/country picker onboarding screen (only when tap2 static & identical on 05 & 06)
OCR_REGION_PICKER_GATE_RE = re.compile(
    r"(yourdeliverycountryregion.*confirm|selectyourcountryregion.*confirm)",
    re.I,
)

# Non-progress commerce/discount terms that guard against misclassifying promo badges (e.g. '-15% off') as download bars
OCR_DISCOUNT_GUARD_RE = re.compile(
    r"(-\d{1,2}%|\boff\b|discount|coupon|promo|sale|\$|hk\$|us\$|€|¥|vip)",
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
    r"signuptobecomeadasher|s[ce]reensimulatedsequenceshortened)",
    re.I,
)

# 4d2. Full-screen in-app video-ad / AdMob / AppLovin install-card overlay (matched on raw OCR text
# before stripping decimal rating dots, e.g. 'Install | 4.2★ | Google Play' or '4.2★ | Google Play | Install')
OCR_RAW_AD_INSTALL_CARD_RE = re.compile(
    r"(?:\binstall\b.{0,28}\b[1-5]\.[0-9]\s*[★*]?\s*\|?\s*google\s+play\b|"
    r"\b[1-5]\.[0-9]\s*[★*]?\s*\|?\s*google\s+play\b.{0,28}\binstall\b)",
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


def _crop_content_rgb_with_meta(
    img_path: Path, max_dim: int = 2400
) -> tuple[np.ndarray, int, int, float]:
    """Load screenshot, crop OS status/gesture bars, and return `(rgb, crop_x0, crop_y0, scale)`."""
    with Image.open(img_path) as im:
        rgb_im = im.convert("RGB")
        w, h = rgb_im.size
        crop_x0 = 0
        if w > h:
            # Full-screen landscape apps have no top status bar and only a thin bottom gesture pill
            crop_y0 = 0
            crop = (0, 0, w, int(h * 0.985))
        else:
            crop_y0 = int(h * 0.045)
            crop = (0, crop_y0, w, int(h * 0.965))
        rgb_im = rgb_im.crop(crop)
        cw, ch = rgb_im.size
        scale = min(1.0, float(max_dim) / max(cw, ch))
        if scale < 1.0:
            rgb_im = rgb_im.resize((int(cw * scale), int(ch * scale)), Image.Resampling.LANCZOS)
        return np.asarray(rgb_im), crop_x0, crop_y0, scale


def _crop_content_rgb(img_path: Path, max_dim: int = 2400) -> np.ndarray:
    """Load screenshot and crop OS status/gesture bars without clipping landscape game buttons."""
    arr, _, _, _ = _crop_content_rgb_with_meta(img_path, max_dim=max_dim)
    return arr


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


def _poly_to_full_box(
    poly: Any, crop_x0: int, crop_y0: int, scale: float
) -> tuple[int, int, int, int]:
    xs = [float(pt[0]) for pt in poly]
    ys = [float(pt[1]) for pt in poly]
    inv = 1.0 / scale if scale > 0 else 1.0
    x1 = int(round(min(xs) * inv)) + crop_x0
    y1 = int(round(min(ys) * inv)) + crop_y0
    x2 = int(round(max(xs) * inv)) + crop_x0
    y2 = int(round(max(ys) * inv)) + crop_y0
    return x1, y1, max(x1 + 1, x2), max(y1 + 1, y2)


def extract_ocr_boxes(
    img_path: Path,
    ocr_url: str = "",
    min_score: float = 0.45,
) -> tuple[list[dict[str, Any]], str]:
    """Extract OCR text boxes mapped back to full-screen device pixel coordinates.

    Each entry contains: `{"text", "score", "bbox": [x1, y1, x2, y2], "cx", "cy", "w", "h"}`.
    """
    if not img_path or not img_path.exists():
        return [], "missing_file"

    engine, kind = _get_local_ocr()
    if engine is None:
        return [], kind or "unavailable"

    try:
        arr, crop_x0, crop_y0, scale = _crop_content_rgb_with_meta(img_path)
        out: list[dict[str, Any]] = []
        if kind.startswith("rapidocr_v5"):
            res = engine(arr)
            txts = getattr(res, "txts", None) or []
            scores = getattr(res, "scores", None) or [1.0] * len(txts)
            boxes = getattr(res, "boxes", None)
            if boxes is None:
                boxes = []
            for poly, t, sc in zip(boxes, txts, scores):
                txt = str(t).strip()
                fsc = float(sc)
                if not txt or fsc < min_score:
                    continue
                x1, y1, x2, y2 = _poly_to_full_box(poly, crop_x0, crop_y0, scale)
                out.append({
                    "text": txt,
                    "score": round(fsc, 4),
                    "bbox": [x1, y1, x2, y2],
                    "cx": (x1 + x2) // 2,
                    "cy": (y1 + y2) // 2,
                    "w": x2 - x1,
                    "h": y2 - y1,
                })
            return out, kind
        res, _ = engine(arr)
        if not res:
            return [], kind
        for row in res:
            if len(row) < 3:
                continue
            txt = str(row[1]).strip()
            fsc = float(row[2])
            if not txt or fsc < min_score:
                continue
            x1, y1, x2, y2 = _poly_to_full_box(row[0], crop_x0, crop_y0, scale)
            out.append({
                "text": txt,
                "score": round(fsc, 4),
                "bbox": [x1, y1, x2, y2],
                "cx": (x1 + x2) // 2,
                "cy": (y1 + y2) // 2,
                "w": x2 - x1,
                "h": y2 - y1,
            })
        return out, kind
    except Exception:
        return [], f"{kind}_error"


def find_ocr_box(
    img_path: Path | None,
    pattern: str | re.Pattern[str],
    *,
    deny_pattern: str | re.Pattern[str] | None = None,
    min_x: int = 0,
    max_x: int = 10**9,
    min_y: int = 0,
    max_y: int = 10**9,
    prefer: str = "bottom",
    min_score: float = 0.45,
    ocr_url: str = "",
    boxes: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Locate a UI text element via OCR bounding boxes for ViewTree-blind surfaces (Flutter/GLES/Compose/OHOS).

    `prefer`: `'bottom'` (CTAs/consent), `'top'` (search/skip), `'largest'`, or `'highest_score'`.
    """
    if boxes is None:
        if img_path is None:
            return None
        boxes, _ = extract_ocr_boxes(img_path, ocr_url=ocr_url, min_score=min_score)
    if not boxes:
        return None
    pat = re.compile(pattern, re.I) if isinstance(pattern, str) else pattern
    deny = re.compile(deny_pattern, re.I) if isinstance(deny_pattern, str) else deny_pattern
    matches: list[dict[str, Any]] = []
    for b in boxes:
        txt = str(b.get("text") or "").strip()
        if not txt or float(b.get("score", 1.0)) < min_score:
            continue
        cx, cy = int(b["cx"]), int(b["cy"])
        if not (min_x <= cx <= max_x and min_y <= cy <= max_y):
            continue
        if deny and deny.search(txt):
            continue
        if pat.search(txt):
            matches.append(b)
    if not matches:
        return None
    if prefer == "top":
        matches.sort(key=lambda b: (b["cy"], -float(b.get("score", 0.0))))
    elif prefer == "largest":
        matches.sort(key=lambda b: (-(int(b.get("w", 1)) * int(b.get("h", 1))), -float(b.get("score", 0.0))))
    elif prefer == "highest_score":
        matches.sort(key=lambda b: (-float(b.get("score", 0.0)), -b["cy"]))
    else:
        # Default 'bottom': prefers primary action/consent buttons near the lower part of dialogs
        matches.sort(key=lambda b: (-b["cy"], -float(b.get("score", 0.0))))
    return matches[0]


def evaluate_ocr_verdict_gate(
    *,
    raw_verdict: str,
    ocr_post: str,
    ocr_bg_fg: str,
    inter: dict[str, Any],
    transitions: int,
    vt_count: int,
    external_handoff: bool = False,
    ocr_prev: str = "",
    shimmer_post: bool = False,
    shimmer_bg_fg: bool = False,
) -> tuple[str | None, str]:
    """Fail-closed Phase A v6 OCR verdict adjudication for automated `PASS_L4_*` candidates.

    Returns `(override_verdict, reason)` or `(None, "")` when the pass is confirmed clean.
    """
    if not str(raw_verdict).startswith("PASS_L4_"):
        return None, ""

    ns5 = normalize_nospace(ocr_post)
    ns6 = normalize_nospace(ocr_bg_fg)
    ns_all = normalize_nospace(f"{ocr_post} | {ocr_bg_fg}")

    # 1. Forced update / store download / geo / Play / anti-tamper wall rendered in GLES textures
    m_pol = OCR_POLICY_WALL_RE.search(ns_all)
    if m_pol:
        return "BLOCKED_POLICY", f"ocr policy/update wall: {m_pol.group(0)[:60]}"
    # Soft update prompt ('It's time to update / Out with the old...' or CJK '更新时间到了') only blocks when it PERSISTS onto BG/FG
    if re.search(r"(?:itstimetoupdate.*outwiththeold|更新时间到了|更新時間到了)", ns6):
        return "BLOCKED_POLICY", "ocr persistent forced-update wall: itstimetoupdate"

    # 2. Active resource downloader / resource check / ad-wait loader (normalized + raw byte-ratio)
    raw_all = f"{ocr_post or ''} | {ocr_bg_fg or ''}"
    m_raw_load = OCR_RAW_LOADER_RE.search(raw_all)
    if m_raw_load:
        return "DEGRADED", f"ocr active loader/resource download: {m_raw_load.group(0)[:60]}"
    m_load = OCR_LOADER_RE.search(ns_all)
    if m_load:
        return "DEGRADED", f"ocr active loader/resource download: {m_load.group(0)[:60]}"

    # Detect rising standalone percentage progress bar between post-interact and BG/FG frames
    # (exclude negative promo tags like '-15%' via leading boundary check)
    pct_pat = re.compile(r"(?:^|[\s|:(])(\d{1,2})(?:\.\d+)?%")
    p5 = pct_pat.findall(ocr_post or "")
    p6 = pct_pat.findall(ocr_bg_fg or "")
    if p5 and p6 and int(p6[-1]) > int(p5[-1]) and len(ns5) <= 160 and len(ns6) <= 160:
        if not OCR_DISCOUNT_GUARD_RE.search(raw_all):
            return "DEGRADED", f"ocr rising download progress: {p5[-1]}% -> {p6[-1]}%"

    # 2b. Explicit in-app request/connection failure, browser-not-found modal, or age-restriction dead-end dialog
    m_err = OCR_ERROR_WALL_RE.search(ns_all)
    if m_err:
        return "DEGRADED", f"ocr error/connection failure dialog: {m_err.group(0)[:60]}"

    # 2c. Pure legal ToS / Privacy Policy WebView or CMP/Cookie-Banner-only screen without real login controls
    # (applies to both INTERACTIVE and LOGIN_GATED when BOTH post & BG/FG remain on the legal/cookie/privacy/CMP page)
    legal_prefixes = (
        "privacypolicy", "termsofservice", "termsofuse", "useragreement",
        "隐私政策", "隱私政策", "隐私权政策", "隱私權政策", "私隱政策",
        "用户协议", "用戶協議", "服务条款", "服務條款", "使用条款", "使用條款",
        "プライバシーポリシー", "利用規約", "개인정보처리방침", "이용약관",
    )
    if (
        (
            OCR_LEGAL_OR_COOKIE_ONLY_RE.search(ns6)
            and not OCR_LOGIN_CONTROL_RE.search(ns6)
        )
        or (
            ns5.startswith(legal_prefixes)
            and ns6.startswith(legal_prefixes)
            and (not OCR_STRONG_LOGIN_FORM_RE.search(ns6) or len(ns6) >= 350)
            and (raw_verdict == "PASS_L4_LOGIN_GATED" or float((inter.get("tap2") or {}).get("rms_diff") or 0.0) < 2.5)
        )
    ):
        return "DEGRADED", "ocr persistent legal ToS / privacy-policy / cookie-banner-only page without app or login controls"

    # 2c2. Persistent/terminal full-screen subscription paywall or broken empty-price Play Billing paywall
    # (caught even when ViewTree login keywords tagged raw_verdict as PASS_L4_LOGIN_GATED, provided NO genuine login form appears)
    if (
        (
            OCR_PAYWALL_ONLY_RE.search(ns6)
            or (OCR_CAROUSEL_PAYWALL_RE.search(ns5) and OCR_CAROUSEL_PAYWALL_RE.search(ns6))
            or (
                OCR_RAW_EMPTY_PRICE_PAYWALL_RE.search(ocr_bg_fg or "")
                and re.search(r"(restorepurchase|cancelanytime|tryforfree|startfreetrial|freetrial|unlockeverything|unlockall|gopremium|subscription)", ns6)
            )
        )
        and not OCR_STRONG_LOGIN_FORM_RE.search(ns6)
    ):
        ns4 = normalize_nospace(ocr_prev)
        prev_note = f", prev_len={len(ns4)}" if ocr_prev else ""
        return (
            "DEGRADED",
            f"ocr persistent paywall-only screen without app entry (raw={raw_verdict}{prev_note})",
        )

    # Remaining heuristics apply strictly to PASS_L4_INTERACTIVE (never downgrade genuine PASS_L4_LOGIN_GATED)
    if raw_verdict != "PASS_L4_INTERACTIVE":
        return None, ""

    sc = float(inter.get("diff_scroll") or 0.0)
    t1 = float((inter.get("tap1") or {}).get("rms_diff") or 0.0)
    t2 = float((inter.get("tap2") or {}).get("rms_diff") or 0.0)
    active_steps = sum(1 for d in (sc, t1, t2) if d >= 1.5)

    # 2d. Shimmer / skeleton placeholder screen with no loaded feed content (e.g. YouTube unloaded shimmer)
    if (shimmer_post and shimmer_bg_fg) or (shimmer_bg_fg and len(ns6) <= 24):
        return "DEGRADED", f"ocr/visual skeleton shimmer placeholder without loaded content ({ns6!r})"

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

    # 4b. Persistent subscription paywall (BOTH post and BG/FG remain on subscription paywall,
    # even when tap2 itself was the splash -> paywall transition, or animated paywall carousel)
    if (
        (OCR_PAYWALL_ONLY_RE.search(ns5) and OCR_PAYWALL_ONLY_RE.search(ns6))
        or (OCR_CAROUSEL_PAYWALL_RE.search(ns5) and OCR_CAROUSEL_PAYWALL_RE.search(ns6))
    ):
        ns4 = normalize_nospace(ocr_prev)
        prev_note = f", prev_len={len(ns4)}" if ocr_prev else ""
        return (
            "DEGRADED",
            f"ocr persistent paywall-only screen without app entry (steps={active_steps}, tap2={t2}{prev_note})",
        )

    # 4c. Undismissed privacy-policy / CCPA / GDPR / TCF / EULA / legal ToS / CJK consent walls (persistent on both post & BG/FG)
    privacy_prefixes = (
        "privacypolicy", "隐私政策", "隱私政策", "隐私权政策", "隱私權政策",
        "プライバシーポリシー", "개인정보처리방침",
    )
    if (
        (t2 < 2.5 and ns5.startswith(privacy_prefixes) and ns6.startswith(privacy_prefixes))
        or (OCR_PERSISTENT_CONSENT_RE.search(ns6) and not OCR_STRONG_LOGIN_FORM_RE.search(ns6))
        or (
            t2 < 2.5
            and ns5 == ns6
            and OCR_REGION_PICKER_GATE_RE.search(ns5)
        )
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

    # 4c2. Full-screen scareware / deceptive ad / video-ad install-card takeover interstitial
    m_scare = OCR_SCAREWARE_AD_RE.search(ns_all)
    if m_scare:
        return (
            "DEGRADED",
            f"ocr full-screen ad/scareware takeover without app entry: {m_scare.group(0)[:60]}",
        )
    m_adcard = OCR_RAW_AD_INSTALL_CARD_RE.search(raw_all)
    if m_adcard:
        return (
            "DEGRADED",
            f"ocr full-screen in-app video-ad install card without app entry: {m_adcard.group(0)[:60]}",
        )

    # 4c3. Escaped to OHOS browser home page during interaction without in-app entry
    tap1_fg = str((inter.get("tap1") or {}).get("fg") or "")
    if OCR_OH_BROWSER_HOME_RE.search(ns5) and (
        OCR_AGE_TOS_GATE_RE.search(ns6)
        or OCR_OH_BROWSER_HOME_RE.search(ns6)
        or "advertisement" in ns6
        or "continuetoapp" in ns6
        or (tap1_fg == "ohos.samples.browser1" and t2 < 2.5 and vt_count == 0)
    ):
        return (
            "DEGRADED",
            f"ocr external OHOS browser escape without app entry (sc={sc}, tap1={t1}, vt={vt_count})",
        )

    # 4d. Persistent permission-rationale-only or native OS permission dialog (or permission -> cookie wall)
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

    # 5. Stuck LOADING splash, stuck NN% game loader, static single-label splash, or zero-text cycling backdrop
    if re.fullmatch(r"(?:now)?loading\d{0,3}", ns5) and re.fullmatch(r"(?:now)?loading\d{0,3}", ns6):
        return (
            "DEGRADED",
            f"ocr stuck loading splash across post-interact and BG/FG (vt={vt_count}, steps={active_steps})",
        )
    if (
        vt_count <= 2
        and len(ns6) <= 36
        and (ns6.endswith("loading") or ns5.endswith("loading"))
        and (len(ns5) <= 36)
    ):
        return (
            "DEGRADED",
            f"ocr stuck title+loading splash (vt={vt_count}, text={ns6!r})",
        )
    if (
        vt_count <= 4
        and len(p5) == 1
        and len(p6) == 1
        and 10 <= int(p5[0]) <= 99
        and 10 <= int(p6[0]) <= 99
        and len(ns5) <= 36
        and len(ns6) <= 36
        and not OCR_DISCOUNT_GUARD_RE.search(raw_all)
        and not re.search(r"\b(best|score|rank|level|lvl|hp|battery)\b", raw_all, re.I)
    ):
        return (
            "DEGRADED",
            f"ocr stuck percentage loading bar across post & BG/FG ({p5[0]}% -> {p6[0]}%, vt={vt_count})",
        )
    lines5 = [p for p in (ocr_post or "").split("|") if p.strip()]
    if (
        0 < len(ns5) <= 24
        and ns5 == ns6
        and vt_count == 0
        and len(lines5) <= 2
        and (len(ns5) <= 18 or t2 < 1.5)
    ):
        return (
            "DEGRADED",
            f"ocr static single-label splash with zero ViewTree ({ns5!r}, vt=0)",
        )
    if len(ns5) == 0 and len(ns6) == 0 and vt_count == 0:
        return (
            "DEGRADED",
            f"ocr zero-text screen with zero ViewTree across post & BG/FG (vt=0, steps={active_steps})",
        )
    if len(ns5) <= 8 and len(ns6) <= 8 and vt_count == 0 and active_steps <= 1:
        return (
            "DEGRADED",
            f"ocr zero-text cycling backdrop with no interactive controls (vt=0, steps={active_steps})",
        )

    return None, ""
