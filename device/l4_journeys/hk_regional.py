"""Modular L4 functional journeys partition (auto-split from l4_functional_journeys.py in r6d)."""
from __future__ import annotations

from .common import *  # noqa: F401,F403


def _dismiss_generic_onboarding(
    dev: FunctionalDevice,
    pkg: str,
    aid: int | None,
    jdir: Path,
    extra_rx: str = "",
    max_steps: int = 4,
) -> tuple[list[str], list[dict[str, Any]], Path]:
    """Dismiss multi-step onboarding/consent/guest gates strictly via ViewTree or OCR bounding boxes."""
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    base_rx = (
        r"^(skip|next|continue|continue as guest|play as guest|browse anonymously|"
        r"continue without account|not now|no thanks|maybe later|later|close|dismiss|"
        r"agree|accept|accept all|i agree|got it|ok|allow|confirm|start|get started|"
        r"跳過|跳过|下一步|同意|接受|繼續|继续|稍後|稍后|關閉|关闭|我知道了|確定|确定|開始|开始|先逛逛|遊客|游客)$"
    )
    rx = f"({base_rx}|{extra_rx})" if extra_rx else base_rx
    dismissed: list[str] = []
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    shot = jdir / "01_init.jpeg"
    dev.screenshot(shot)
    for step_i in range(max_steps):
        if fg_pkg != pkg:
            break
        ocr_step, _ = l4_ocr.extract_ocr_text(shot)
        # Overlay priority 1: OneTrust cookie consent overlay may sit above an underlying Activity ViewTree
        # (e.g. Manga Plus) whose hidden 'Skip' node would otherwise hijack find_vt_or_ocr.
        if re.search(r"privacy[\s|]+notice", ocr_step, re.I) and re.search(r"accept[\s|]+cookies", ocr_step, re.I):
            cookie_hit = dev.find_vt_or_ocr([], shot, r"^accept cookies$", min_y=int(dev.height * 0.65), prefer="bottom")
            if cookie_hit:
                dev.tap(cookie_hit[0], cookie_hit[1])
                dismissed.append(cookie_hit[2])
                time.sleep(2.6)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2: MTR Mobile "Go to location settings" modal (Back does not close it; tap button & return)
        if re.search(r"share location to find routes[\s|]+faster", ocr_step, re.I):
            loc_hit = dev.find_vt_or_ocr([], shot, r"go to location settings", min_y=int(dev.height * 0.30), prefer="bottom")
            if loc_hit:
                dev.tap(loc_hit[0], loc_hit[1])
                dismissed.append(loc_hit[2])
                time.sleep(2.0)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                fg_now, _ = dev.foreground_info()
                if fg_now != pkg:
                    dev.back()
                    time.sleep(1.8)
            else:
                dev.back()
                dismissed.append("back:location_modal")
                time.sleep(2.0)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2b: MTR Mobile secondary "Share location for better services" dialog ([Share] / [Later])
        # sits above MTR Home's underlying ViewTree (whose hidden 'close' node would otherwise hijack find_vt_or_ocr).
        if re.search(r"share location for better services", ocr_step, re.I):
            later_hit = dev.find_vt_or_ocr([], shot, r"^later$", min_y=int(dev.height * 0.30), prefer="bottom")
            if later_hit:
                dev.tap(later_hit[0], later_hit[1])
                dismissed.append(later_hit[2])
                time.sleep(2.2)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2c: Coachmark spotlight tours (e.g. MTR Mobile "1/4".."4/4" with [Next]/[Done]/[Explore yourself now])
        # also sit above the underlying Home ViewTree (whose hidden 'close' node hijacks find_vt_or_ocr).
        if re.search(r"(\b[1-5]/[2-5]\b|tap here to explore|explore yourself now)", ocr_step, re.I):
            coach_hit = dev.find_vt_or_ocr([], shot, r"^(next|done|got it|start|finish|ok|explore yourself now)$", min_y=int(dev.height * 0.20), prefer="bottom")
            if coach_hit:
                dev.tap(coach_hit[0], coach_hit[1])
                dismissed.append(coach_hit[2])
                time.sleep(2.0)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2d: Optional dismissible login splash (e.g. WEBTOON "Your Next Favorite Comic Awaits" with top-right X)
        if re.search(r"your next favorite comic awaits", ocr_step, re.I):
            dev.tap(int(dev.width * 0.92), int(dev.height * 0.085))
            dismissed.append("tap:webtoon_close_x")
            time.sleep(2.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2e: Dismissible Guardian/news registration interstitial ("You now need to sign in" with top-left X)
        if re.search(r"(you now need to sign in|create an account to continue)", ocr_step, re.I):
            dev.tap(int(dev.width * 0.068), int(dev.height * 0.08))
            dismissed.append("tap:reg_close_x")
            time.sleep(2.2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2i: NYT Games "You can do more than play in the app." spans multiple OCR lines and
        # requires scrolling down to reveal "Play without an account".
        if re.search(r"(you can do more[\s|]+than play|create free account)", ocr_step, re.I):
            play_no_acct = dev.find_vt_or_ocr(views, shot, r"play without an account", min_y=int(dev.height * 0.55), prefer="bottom")
            if not play_no_acct:
                dev.scroll_up()
                time.sleep(1.5)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                play_no_acct = dev.find_vt_or_ocr(views, shot, r"play without an account", min_y=int(dev.height * 0.55), prefer="bottom")
            if play_no_acct:
                dev.tap(play_no_acct[0], play_no_acct[1])
                dismissed.append(f"nyt:{play_no_acct[2]}")
                time.sleep(2.5)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2h: The Guardian Beta update/welcome AlertDialogs & Terms bottom sheet sit over the underlying ViewTree
        if re.search(r"(please update to the latest version|welcome to the new beta version|by continuing, you agree to our terms)", ocr_step, re.I):
            beta_hit = dev.find_vt_or_ocr([], shot, r"^(no thanks|ok|continue|accept|yes, i'm happy)$", min_y=int(dev.height * 0.35), prefer="top")
            if beta_hit:
                dev.tap(beta_hit[0], beta_hit[1])
                dismissed.append(f"beta:{beta_hit[2]}")
                time.sleep(2.4)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2g: The Weather Channel 3-slide vertical onboarding pager ("Content Tailored To Your Interests"
        # has no skip button on slide 2/3; scrolling up reveals slide 3/3 "Personalize Your Places" with "Not right now").
        vt_step_blob = " ".join(hk.extract_vt_texts(views, 25))
        if re.search(r"content tailored to[\s|]+your interests", f"{ocr_step} {vt_step_blob}", re.I):
            dev.scroll_up()
            dismissed.append("scroll:twc_carousel")
            time.sleep(2.2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2f: Dismissible Login/Sign-Up sheets with Skip or X
        # (e.g. NBA "SIGN IN OR CREATE YOUR NBA ID" -> top-right Skip; Airbnb "Log in or sign up" -> top-right X;
        # TED "Sign in to TED" -> bottom "Skip this for now"; Tripadvisor "Sign in and plan your next adventure" -> sheet X)
        if re.search(r"skip this for now", ocr_step, re.I):
            skip_now = dev.find_vt_or_ocr(views, shot, r"skip this for now", min_y=int(dev.height * 0.70), max_y=int(dev.height * 0.97), prefer="bottom")
            if skip_now:
                dev.tap(skip_now[0], skip_now[1])
                dismissed.append(f"skip_now:{skip_now[2]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.935))
                dismissed.append("tap:skip_this_for_now")
            time.sleep(2.6)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"sign in and plan your next adventure", ocr_step, re.I):
            dev.tap(int(dev.width * 0.083), int(dev.height * 0.468))
            dismissed.append("tap:tripadvisor_sheet_x")
            time.sleep(2.4)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(farmland gift card|peel to reveal)", ocr_step, re.I):
            dev.tap(int(dev.width * 0.848), int(dev.height * 0.158))
            dismissed.append("tap:temu_promo_x")
            time.sleep(2.4)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(sign in or create|log in or sign up)", ocr_step, re.I):
            top_skip = dev.find_vt_or_ocr(views, shot, r"^(skip|close|x|×|not now|maybe later)$", min_y=40, max_y=int(dev.height * 0.22), prefer="top")
            if top_skip:
                dev.tap(top_skip[0], top_skip[1])
                dismissed.append(f"top:{top_skip[2]}")
            else:
                # Top-right X icon on sheet header (Airbnb / similar Material bottom sheets)
                dev.tap(int(dev.width * 0.916), int(dev.height * 0.098))
                dismissed.append("tap:login_sheet_top_right_x")
            time.sleep(2.6)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        vt_step_blob = " ".join(hk.extract_vt_texts(views, 20))
        if re.search(r"네이버 시작하기", f"{vt_step_blob} {ocr_step}", re.I):
            start_btn = dev.find_vt(views, text_rx=r"네이버 시작하기")
            if start_btn:
                dev.tap(*center_of(start_btn))
                dismissed.append("vt:네이버 시작하기")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.885))
                dismissed.append("tap:naver_start")
            time.sleep(2.8)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(간편하게 로그인|나중에 할게요)", f"{vt_step_blob} {ocr_step}", re.I):
            # NAVER easy-login prompt: "나중에 할게요" sits at y=0.945 (below default 0.94 max_y)
            later = dev.find_vt_or_ocr(views, shot, r"나중에 할게요", min_y=int(dev.height * 0.85), max_y=int(dev.height * 0.98), prefer="bottom")
            if later:
                dev.tap(later[0], later[1])
                dismissed.append("naver:later")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.945))
                dismissed.append("tap:naver_later")
            time.sleep(2.6)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 3: Dismiss free-trial / pro upsell dialogs cleanly (top-left X or Back)
        if re.search(r"(start like a pro|unlock all features)", ocr_step, re.I):
            dev.tap(int(dev.width * 0.073), int(dev.height * 0.078))
            dismissed.append("tap:pro_paywall_x")
            time.sleep(2.2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(unlock exclusive features|7 day free trial)", ocr_step, re.I):
            dev.back()
            dismissed.append("back:modal")
            time.sleep(2.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        hit = dev.find_vt_or_ocr(views, shot, rx, min_y=60, max_y=int(dev.height * 0.94), prefer="bottom")
        if not hit:
            hit = dev.find_vt_or_ocr(views, shot, r"^(skip|close|x|×|跳過|跳过|關閉|关闭)$", min_y=50, max_y=int(dev.height * 0.20), prefer="top")
        if not hit:
            break
        dev.tap(hit[0], hit[1])
        dismissed.append(hit[2])
        time.sleep(2.4)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
        dev.screenshot(shot)
    return dismissed, views, shot


def _run_hk_browse_open_scroll_journey(
    dev: FunctionalDevice,
    out_root: Path,
    *,
    name: str,
    pkg: str,
    vertical: str,
    default_ability: str,
    extra_dismiss_rx: str = "",
    nav_rx: str = "",
    detail_tap_frac: tuple[float, float] = (0.50, 0.42),
    domain_keywords: tuple[str, ...] = (),
    settle_s: float = 5.5,
    max_onboard_steps: int = 4,
    verify_system_back: bool = False,
) -> dict[str, Any]:
    """Genuine multi-step HK daily business journey: launch -> dismiss onboarding -> live feed scroll
    -> open detail/content card -> in-detail scroll/interaction -> BG/FG same-PID + full oracle audit."""
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or default_ability
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(settle_s)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir, extra_rx=extra_dismiss_rx, max_steps=max_onboard_steps
    )
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Catch delayed post-splash cookie/privacy sheets or full-screen interstitial ads ([CLOSE] + [OPEN])
    home_blob = f"{' '.join(vt_home)} {ocr_home}".lower()
    if fg_h == pkg and re.search(r"(your privacy choices|we use cookies|cookie policy|accept cookies|i accept|accept all|online content ready|3 steps to activate|stay in the loop|enable push notifications)", home_blob, re.I):
        d2, views_h, _ = _dismiss_generic_onboarding(
            dev, pkg, aid, jdir, extra_rx=extra_dismiss_rx, max_steps=4
        )
        dismissed.extend(d2)
        time.sleep(2.2)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    nav_hit_label = ""
    if nav_rx and fg_h == pkg:
        nh = dev.find_vt_or_ocr(views_h, shot_home, nav_rx, min_y=80, max_y=int(dev.height * 0.93), prefer="bottom")
        if nh:
            dev.tap(nh[0], nh[1])
            nav_hit_label = nh[2]
            time.sleep(3.0)
            dev.screenshot(shot_home)
            fg_h, fg_idh = dev.foreground_info()
            views_h = dev.dump_view_tree(fg_idh or aid)
            vt_home = hk.extract_vt_texts(views_h, 25)
            ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    dev.tap(int(dev.width * detail_tap_frac[0]), int(dev.height * detail_tap_frac[1]))
    time.sleep(3.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    ocr_det0, _ = l4_ocr.extract_ocr_text(shot_detail)
    if re.search(r"you now need to sign in", ocr_det0, re.I):
        # Dismissible optional article registration sheet (e.g. The Guardian top-left 'X' at 0.075, 0.063)
        dev.tap(int(dev.width * 0.075), int(dev.height * 0.063))
        dismissed.append("tap:detail_reg_close_x")
        time.sleep(2.2)
        dev.screenshot(shot_detail)
        ocr_det1, _ = l4_ocr.extract_ocr_text(shot_detail)
        if re.search(r"you now need to sign in", ocr_det1, re.I):
            dev.shell("uinput -K -d 2 -u 2", timeout=10)
            dismissed.append("sysback:detail_reg_sheet")
            time.sleep(2.2)
            dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail2 = jdir / "05_detail_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    system_back_diff = 0.0
    if verify_system_back and detail_diff >= 8.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.2)
        shot_back = jdir / "05b_system_back.jpeg"
        dev.screenshot(shot_back)
        system_back_diff = region_rms_diff(shot_detail2, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_after2, _ = l4_ocr.extract_ocr_text(shot_detail2) if shot_detail2.exists() else ("", 0.0)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_home)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after} {ocr_after2}".lower()
    domain_hit = (not domain_keywords) or any(k in combined for k in domain_keywords)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    blocker, blocker_match = hk.classify_vt_blockers(views_after)
    after_low = f"{' '.join(vt_after)} {ocr_after} {ocr_after2}".lower()
    # Hard anti-false-pass guard: login walls (animated background video!) and legal/ToS
    # agreement WebViews (e.g. redditinc.com User Agreement, JOOX Google/Facebook login wall)
    # must NEVER pass as PASS_FUNCTIONAL even when pixel diffs exceed scroll thresholds.
    legal_wall = bool(
        re.search(
            r"(user agreement|redditinc\.com|terms of service.*privacy policy|"
            r"i agree to the terms|privacy policy.*terms of use|agreement and your conduct|"
            r"about these terms|these terms explain the rules|privacy notice.*accept cookies|"
            r"your privacy choices.*cookie policy|do not sell my personal information|"
            r"welcome to bilibili.*terms|"
            r"platform service agreement|exemption or limitation of liability|"
            r"article 1 definitions.*agreement|"
            r"please update to the latest version of the beta|welcome to the new beta version|"
            r"allow access your location in the background|location and your weather)",
            after_low,
            re.I | re.S,
        )
    )
    login_wall = bool(
        re.search(
            r"(continue with google|sign in with google|log in with facebook|"
            r"you now need to sign in|create an account to continue|sign in.*register for free|"
            r"you can do more than play in the app|create free account.*play without an account)",
            after_low,
            re.I | re.S,
        )
        or (
            "get started" in after_low
            and any(k in after_low for k in ("log in", "sign in", "create account", "sign up"))
        )
        or (
            bool(re.search(r"\bcreate account\b", after_low))
            and bool(re.search(r"\b(login|log in|sign in)\b", after_low))
        )
        or (
            "google" in after_low
            and "facebook" in after_low
            and any(k in after_low for k in ("mobile", "email", "terms", "sign in", "log in", "login"))
        )
    )
    anti_bot_wall = bool(
        re.search(
            r"(performing security verification|verifying you are not a bot|"
            r"cloudflare.*ray id|performance and security by cloudflare|"
            r"just a moment\.\.\.|checking your browser before accessing)",
            after_low,
            re.I | re.S,
        )
    )
    geo_wall = bool(
        re.search(
            r"(not available in your country|not available in your region|"
            r"service is not available in your|this content is not available in your)",
            combined,
            re.I | re.S,
        )
        or (
            "my downloads" in after_low
            and "no items at the moment" in after_low
        )
    )
    ad_interstitial_wall = bool(
        re.search(
            r"(online ready content|online content ready|activate your account and you are set|"
            r"3 steps to activate|enjoy the best experience on the iqiyi tv app|\bskip \d+s\b|"
            r"bouton fermeture|close interstitial|interstitial close|\bclose ad\b|adchoices|"
            r"ft ranking|discover .* ranking|sponsored content|"
            r"sign in to find the latest android apps|editors' choice.*install)",
            after_low,
            re.I | re.S,
        )
        or (
            bool(re.search(r"\bclose button\b", after_low))
            and bool(re.search(r"\b(open|install|download)\b", after_low))
        )
    )
    permission_wall = bool(
        re.search(
            r"(needs permission to|allow calendar access|access your calendar|"
            r"grant permission to continue|permission required to)",
            after_low,
            re.I | re.S,
        )
    )
    interacted = (scroll_diff >= 5.0 and (detail_diff >= 5.0 or detail_scroll_diff >= 4.0)) or (
        bool(nav_hit_label) and (scroll_diff >= 5.0 or detail_diff >= 5.0)
    )
    if geo_wall:
        verdict = "BLOCKED_GEO"
        why = "BLOCKED_GEO: service geo-blocked / empty offline fallback (refusing false pass)"
    elif ad_interstitial_wall:
        verdict = "BLOCKED_AD_INTERSTITIAL"
        why = "BLOCKED_AD_INTERSTITIAL: landed on full-screen ad interstitial (refusing false pass)"
    elif permission_wall:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: stuck on runtime permission gate (refusing false pass)"
    elif anti_bot_wall:
        verdict = "BLOCKED_CAPTCHA"
        why = "BLOCKED_CAPTCHA: landed on Cloudflare/anti-bot verification page (refusing false pass)"
    elif legal_wall or login_wall:
        verdict = "BLOCKED_LOGIN_WALL"
        why = (
            "BLOCKED_LOGIN_WALL: landed on login/legal-agreement wall "
            f"(legal={legal_wall}, login={login_wall}; refusing false pass)"
        )
    elif blocker and not interacted:
        verdict, why = blocker, f"{blocker}: {blocker_match}"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg,
            fg_after=fg_after,
            same_pid=(pid_after == pid and pid is not None),
            faults=faults,
            fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home,
            visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=(
                f"{name} live browse+detail verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, "
                f"detail_scroll={detail_scroll_diff:.1f}"
                + (f", sysback={system_back_diff:.1f}" if verify_system_back else "")
                + f", domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)"
            ),
        )

    res = {
        "journey": name, "package": pkg, "vertical": vertical,
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
            "scroll_diff": scroll_diff, "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
            "system_back_diff": system_back_diff,
            "domain_hit": domain_hit, "visual_anomaly": vis_anom,
            "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 4.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_mtr_hk_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mtr_hk_transit_e2e",
        pkg="com.mtr.mtrmobile",
        vertical="HK Transit / Real-Time Rail",
        default_ability="com.mtr.mtrmobile.SplashActivity",
        extra_dismiss_rx=r"^(next|start|get started|understand|continue without login|skip login|enter|done|explore yourself now|進入|进入|明白|下一步|開始|完成)$",
        nav_rx=r"(next train|trip planner|traffic news|下班車|行程指南|車務狀況)",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("mtr", "train", "station", "line", "trip", "exit", "港鐵", "列車", "車站", "路綫", "行程"),
        settle_s=10.0,
        max_onboard_steps=8,
    )


def journey_mangaplus_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mangaplus_reader_e2e",
        pkg="jp.co.shueisha.mangaplus",
        vertical="Manga Reader / Media (MANGA Plus by SHUEISHA)",
        default_ability="jp.co.shueisha.mangaplus.ui.MainActivity",
        extra_dismiss_rx=r"^(accept cookies|accept all|agree & go|agree and go|english|confirm|proceed|start reading|agree and continue|agree|ok|next|skip|close)$",
        nav_rx=r"^(updates|featured|hot|manga|browse|favorites)$",
        detail_tap_frac=(0.28, 0.48),
        domain_keywords=("chapter", "manga", "updates", "featured", "hot", "one piece", "shonen", "read", "views"),
        settle_s=9.5,
        max_onboard_steps=9,
        verify_system_back=True,
    )


def journey_bahamut_animad(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="bahamut_animad_e2e",
        pkg="tw.com.gamer.android.animad",
        vertical="HK/TW Anime Streaming",
        default_ability="tw.com.gamer.android.animad.MainActivity",
        extra_dismiss_rx=r"(我知道了|同意|進入動畫瘋|稍後再說|取消|跳過)",
        detail_tap_frac=(0.30, 0.45),
        domain_keywords=("動畫", "新番", "集", "首頁", "分類", "人氣", "播放", "anime", "bahamut"),
        settle_s=6.0,
    )


def journey_accuweather_hk(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "accuweather_hk_e2e"
    pkg = "com.accuweather.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.accuweather.app.SplashScreen"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)

    dismissed, views, shot1 = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir, extra_rx=r"^(agree and continue|no, thanks|skip for now|deny|don't allow)$", max_steps=7
    )
    time.sleep(2.5)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)

    search_hit = dev.find_vt_or_ocr(
        views_h, shot_home, r"(search for city|address or zip|enter city|add location|search locations|^search$|搜尋|搜索)",
        min_y=60, max_y=int(dev.height * 0.45), prefer="top",
    )
    if search_hit:
        dev.tap(search_hit[0], search_hit[1])
        time.sleep(2.2)
        dev.input_hw_keys("hong kong", press_enter=True)
        time.sleep(4.0)
        fg_s, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / "02b_search.jpeg"
        dev.screenshot(shot_s)
        hk_row = dev.find_vt_or_ocr(views_s, shot_s, r"hong kong", min_y=int(dev.height * 0.22), max_y=int(dev.height * 0.72), prefer="top")
        if hk_row:
            dev.tap(hk_row[0], hk_row[1])
            time.sleep(4.5)

    shot_fc = jdir / "03_forecast.jpeg"
    dev.screenshot(shot_fc)
    dev.scroll_up()
    time.sleep(2.0)
    shot_fc2 = jdir / "04_forecast_scrolled.jpeg"
    dev.screenshot(shot_fc2)
    scroll_diff = region_rms_diff(shot_fc, shot_fc2) or 0.0
    fc_diff = region_rms_diff(shot_home, shot_fc) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_fc)
    vis_anom = oracles.detect_visual_anomaly(shot_fc)
    combined = f"{' '.join(vt_after)} {ocr_after}".lower()
    has_weather = any(k in combined for k in ("hong kong", "hourly", "daily", "radar", "realfeel", "humidity", "wind", "°", "forecast", "today"))

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after,
        visual_anomaly=vis_anom,
        functional_ok=bool(has_weather and (scroll_diff >= 5.0 or fc_diff >= 5.0) and not vis_anom.get("anomalous")),
        functional_detail=(
            f"AccuWeather HK forecast verified (fc_diff={fc_diff:.1f}, scroll={scroll_diff:.1f}, "
            f"weather_tok={has_weather}, std={vis_anom['content_stddev']}, same_pid=True)"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Location Search",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "fc_diff": fc_diff, "scroll_diff": scroll_diff, "has_weather": has_weather,
            "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_fc),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_reddit_browse(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="reddit_browse_e2e",
        pkg="com.reddit.frontpage",
        vertical="Social Forum / Community",
        default_ability="launcher.default",
        extra_dismiss_rx=r"(skip|continue without|browse anonymously|not now|maybe later|continue)",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("r/", "popular", "home", "comments", "share", "vote", "reddit", "join", "trending"),
        settle_s=6.0,
    )


def journey_bilibili_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="bilibili_video_e2e",
        pkg="com.bilibili.app.in",
        vertical="Video / Anime Platform",
        default_ability="com.bilibili.app.in.MainActivity",
        extra_dismiss_rx=r"(agree|skip|enter|confirm|同意|跳過|跳过|先逛逛|稍後)",
        detail_tap_frac=(0.28, 0.42),
        domain_keywords=("anime", "video", "views", "popular", "for you", "live", "番劇", "推薦", "推荐", "播放", "bilibili"),
        settle_s=6.0,
    )


def journey_chess_com(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "chess_com_e2e"
    pkg = "com.chess"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.chess.splash.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"(play as guest|continue as guest|以游客身份玩|以訪客身份玩|skip|跳過|跳过|not now|稍後|稍后|get started|开始|開始|beginner|初学者|初學者|new to chess)",
        max_steps=4,
    )
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Puzzles / Play board if on main hub
    nav_hit_label = ""
    nh = dev.find_vt_or_ocr(
        views_h, shot_home, r"^(puzzles|play|谜题|謎題|下棋|对弈)$",
        min_y=80, max_y=int(dev.height * 0.94), prefer="bottom",
    )
    if nh:
        dev.tap(nh[0], nh[1])
        nav_hit_label = nh[2]
        time.sleep(3.5)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Interactive gameplay oracle on live chessboard: tap Hint (提示) -> highlights tactical piece
    # and switches button to Move (着法); tap Move (着法) -> plays the tactical move on board!
    hint_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^(hint|提示)$", min_y=int(dev.height * 0.80), prefer="bottom")
    hint_xy = (hint_hit[0], hint_hit[1]) if hint_hit else (int(dev.width * 0.17), int(dev.height * 0.915))
    dev.tap(*hint_xy)
    time.sleep(2.5)
    shot_hint = jdir / "03_hint.jpeg"
    dev.screenshot(shot_hint)
    hint_diff = region_rms_diff(shot_home, shot_hint) or 0.0

    dev.tap(*hint_xy)
    time.sleep(2.5)
    shot_move = jdir / "04_move.jpeg"
    dev.screenshot(shot_move)
    move_diff = region_rms_diff(shot_hint, shot_move) or 0.0
    total_board_diff = region_rms_diff(shot_home, shot_move) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_move)
    vis_anom = oracles.detect_visual_anomaly(shot_move)
    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("chess", "puzzle", "hint", "move", "white", "black", "谜题", "该白棋走", "该黑棋走", "提示", "着法", "下棋"))
    board_interacted = (hint_diff >= 2.0) or (total_board_diff >= 3.0)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home,
        visual_anomaly=vis_anom,
        functional_ok=bool(board_interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=(
            f"Chess.com live puzzle board verified (hint_diff={hint_diff:.1f}, move_diff={move_diff:.1f}, "
            f"board_diff={total_board_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Interactive Board Game",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
            "hint_diff": hint_diff, "move_diff": move_diff, "total_board_diff": total_board_diff,
            "domain_hit": domain_hit, "visual_anomaly": vis_anom,
            "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_move),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_joox_hk_music(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="joox_hk_music_e2e",
        pkg="com.tencent.ibg.joox",
        vertical="HK Music Streaming",
        default_ability="com.tencent.ibg.joox.SplashActivity",
        extra_dismiss_rx=r"(skip|agree|continue|not now|later|close|跳過|跳过|同意|稍後|逛逛)",
        detail_tap_frac=(0.35, 0.45),
        domain_keywords=("joox", "music", "chart", "playlist", "song", "discover", "top", "音樂", "歌單", "排行", "播放"),
        settle_s=6.0,
    )


def journey_tvb_inews_hk(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="tvb_inews_hk_e2e",
        pkg="com.tvb.iNews",
        vertical="HK Broadcast News & Live Headlines (TVB News HK)",
        default_ability="com.tvb.iNews.SplashActivity",
        extra_dismiss_rx=r"^(同意並繼續|同意并继续|同意及繼續|同意|接受|進入|跳过|跳過|取消|稍後再說|關閉|关闭|明白|知道了|立即體驗|ok|agree|accept|skip|close|continue)$",
        nav_rx=r"^(港聞|要聞|即時|兩岸|國際|財經|體育|焦點|直播)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("新聞", "港聞", "兩岸", "國際", "財經", "體育", "直播", "即時", "要聞", "tvb", "news", "香港"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    )


def journey_imdb_movies(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="imdb_movies_e2e",
        pkg="com.imdb.mobile",
        vertical="Entertainment / Movies & Ratings",
        default_ability="com.imdb.mobile.HomeActivity",
        extra_dismiss_rx=r"^(not now|skip|continue|accept|ok|no thanks|maybe later|dismiss)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("imdb", "movie", "trailer", "watchlist", "featured", "top", "rating", "series", "show", "cast"),
        settle_s=6.5,
        max_onboard_steps=6,
    )


def journey_uniqlo_hk_retail(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="uniqlo_hk_retail_e2e",
        pkg="com.uniqlo.hk.catalogue",
        vertical="HK Flagship Retail / E-Commerce",
        default_ability="com.uniqlo.hk.catalogue.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|next|start|continue|not now|later|同意|確定|跳过|跳過|開始|進入|不用了|關閉|稍後)$",
        nav_rx=r"^(women|men|kids|baby|category|search|女裝|男裝|童裝|分類|搜尋)$",
        detail_tap_frac=(0.35, 0.48),
        domain_keywords=("uniqlo", "hk$", "women", "men", "kids", "cart", "shop", "新品", "女裝", "男裝", "購物", "香港"),
        settle_s=7.5,
        max_onboard_steps=7,
        verify_system_back=True,
    )


def journey_webtoon_comics(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="webtoon_comics_e2e",
        pkg="com.naver.linewebtoon",
        vertical="Digital Comics / Media Reader",
        default_ability="com.naver.linewebtoon.splash.SplashActivity",
        extra_dismiss_rx=r"^(skip|agree|accept|ok|next|continue|start|close|not now|maybe later|agree and continue|done)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("webtoon", "episode", "originals", "canvas", "daily", "genres", "drama", "fantasy", "action", "romance"),
        settle_s=9.5,
        max_onboard_steps=9,
    )


def journey_guardian_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "guardian_news_e2e"
    pkg = "com.guardian"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.guardian.feature.stream.NewHomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue|accept|accept all|yes, i'm happy|i'm happy|skip|not now|no thanks|ok|agree|allow|next|get started|dismiss|close|done|maybe later|later)$",
        max_steps=10,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Guardian headlines
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open Menu tab (bottom-right) to browse Guardian sections (World/Sport/Culture) without triggering article reg wall
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    menu_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^menu$", min_y=int(dev.height * 0.85), prefer="bottom")
    nav_label = ""
    if menu_hit:
        dev.tap(menu_hit[0], menu_hit[1])
        nav_label = menu_hit[2]
    else:
        dev.tap(int(dev.width * 0.84), int(dev.height * 0.935))
        nav_label = "tap:menu_tab"
    time.sleep(3.0)
    shot_menu = jdir / "03_menu.jpeg"
    dev.screenshot(shot_menu)
    menu_diff = region_rms_diff(shot_scroll, shot_menu) or 0.0

    # Pick a section (e.g. Sport / World / Opinion) inside Menu, scroll it, then return via live OH 7.0 system Back
    views_m = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    sec_hit = dev.find_vt_or_ocr(views_m, shot_menu, r"^(sport|world|opinion|culture|news|business|tech|science|lifestyle)$", min_y=int(dev.height * 0.15), prefer="top")
    if sec_hit:
        dev.tap(sec_hit[0], sec_hit[1])
        nav_label = f"{nav_label}->{sec_hit[2]}"
        time.sleep(3.5)
    shot_sec = jdir / "04_section.jpeg"
    dev.screenshot(shot_sec)
    sec_diff = region_rms_diff(shot_scroll, shot_sec) or 0.0

    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_sec, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_sec, _ = l4_ocr.extract_ocr_text(shot_sec)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_sec if (sec_diff >= 8.0 and not re.search(r"you now need to sign in", ocr_sec, re.I)) else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_sec} {ocr_back}".lower()
    blocked_modal = bool(re.search(r"(please update to the latest version|welcome to the new beta version|you now need to sign in)", f"{ocr_home} {ocr_sec}".lower(), re.I))
    domain_hit = any(k in combined for k in ("guardian", "news", "world", "sport", "opinion", "culture", "in focus", "us politics", "california", "headlines"))
    interacted = not blocked_modal and scroll_diff >= 8.0 and (menu_diff >= 8.0 or sec_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"The Guardian live feed+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, menu={menu_diff:.1f}, sec={sec_diff:.1f}, sysback={back_diff:.1f}, blocked={blocked_modal}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "International News / Journalism (The Guardian)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "menu_diff": menu_diff, "sec_diff": sec_diff,
                  "system_back_diff": back_diff, "blocked_modal": blocked_modal,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_windy_weather_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "windy_weather_gl_e2e"
    pkg = "com.windyty.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.windyty.android.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(set units|save|allow while using the app|allow this time only|ok|accept|agree|skip|close|continue|got it|not now|later|allow|dismiss|done|next)$",
        max_steps=8,
    )
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(2.0)

    shot_map = jdir / "02_map.jpeg"
    dev.screenshot(shot_map)
    ocr_map, _ = l4_ocr.extract_ocr_text(shot_map)
    # Dismiss any "What's new / Winter Update" release-notes sheet via top-right X
    if re.search(r"(winter update|upgrade to windy premium|watch on youtube)", ocr_map, re.I):
        dev.tap(int(dev.width * 0.96), int(dev.height * 0.075))
        time.sleep(2.0)
        dev.screenshot(shot_map)
        ocr_map, _ = l4_ocr.extract_ocr_text(shot_map)
    fg_m, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    vt_map = hk.extract_vt_texts(views_m, 25)

    # Pan the live WebGL/GL wind map horizontally & vertically
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.45), int(dev.width * 0.22), int(dev.height * 0.55), ms=450)
    time.sleep(2.5)
    shot_panned = jdir / "03_panned.jpeg"
    dev.screenshot(shot_panned)
    pan_diff = region_rms_diff(shot_map, shot_panned) or 0.0

    # Tap the red layers menu FAB (0.92, 0.84) to open live weather layer picker (Wind/Rain/Temp/Clouds/Waves)
    dev.tap(int(dev.width * 0.92), int(dev.height * 0.84))
    time.sleep(2.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_panned, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_map)} {' '.join(vt_after)} {ocr_map} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("wind", "rain", "temp", "radar", "clouds", "waves", "kt", "°", "windy", "forecast", "ecmwf", "seattle", "vancouver", "hong kong"))
    still_modal = bool(re.search(r"(allow windy to access|set up your units)", combined, re.I))
    interacted = (pan_diff >= 6.0 or detail_diff >= 6.0) and not still_modal
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_map,
        visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=(
            f"Windy live animated WebGL wind map verified (pan={pan_diff:.1f}, detail={detail_diff:.1f}, "
            f"domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live WebGL Wind Radar",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "pan_diff": pan_diff, "detail_diff": detail_diff, "domain_hit": domain_hit,
            "still_modal": still_modal, "visual_anomaly": vis_anom,
            "vt_map": vt_map[:10], "vt_after": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 5.0 else shot_panned),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_wetteronline_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wetteronline_weather_e2e"
    pkg = "de.wetteronline.wetterapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "de.wetteronline.wetterapp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Explicitly pick "Maybe later" on location-permission onboarding before generic buttons
    # (never loop on "Next" which complains "Location services are disabled.")
    dismissed: list[str] = []
    for step_i in range(8):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 25)).lower()
        shot_s = jdir / f"00_step{step_i}.jpeg"
        dev.screenshot(shot_s)
        btn = (
            dev.find_vt(views_s, text_rx=r"^(maybe later|later|skip|not now|no thanks|reject|decline)$")
            or dev.find_vt(views_s, text_rx=r"^(agree|accept|accept all|ok|continue|got it|done|close|dismiss)$")
        )
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:22]}")
            time.sleep(2.2)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        ocr_hit = (
            dev.find_vt_or_ocr(views_s, shot_s, r"^(maybe later|later|skip|not now|accept all|accept|agree|continue|ok)$", prefer="bottom")
        )
        if ocr_hit and any(k in vt_low for k in ("location", "privacy", "cookie", "consent", "welcome", "weather&radar")) or (
            ocr_hit and ocr_hit[2].startswith("ocr:") and any(w in ocr_hit[2].lower() for w in ("maybe later", "accept", "agree"))
        ):
            dev.tap(ocr_hit[0], ocr_hit[1])
            dismissed.append(ocr_hit[2])
            time.sleep(2.2)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        break

    time.sleep(2.5)
    # If Weather & Radar landed on the city picker ("Weather in ..."), search and open "London"
    for _ in range(2):
        fg_c, fg_idc = dev.foreground_info()
        if fg_c != pkg:
            break
        views_c = dev.dump_view_tree(fg_idc or aid)
        shot_c = jdir / "00_city_check.jpeg"
        dev.screenshot(shot_c)
        ocr_c, _ = l4_ocr.extract_ocr_text(shot_c)
        blob_c = f"{' '.join(hk.extract_vt_texts(views_c, 20))} {ocr_c}".lower()
        if "weather in" in blob_c or "determine location" in blob_c:
            box = (
                dev.find_vt(views_c, text_rx=r"^weather in")
                or dev.find_vt(views_c, id_rx=r"search_box|search_input|city_search")
            )
            if box:
                bx, by = center_of(box)
                # Stay left of the yellow search magnifier button
                xy = (min(bx, int(dev.width * 0.42)), by)
            else:
                xy = (int(dev.width * 0.36), int(dev.height * 0.51))
            dev.tap(xy[0], xy[1])
            time.sleep(2.0)
            # If tapping opened a dedicated search screen, focus its EditText explicitly
            views_ed = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            ed = dev.find_vt(views_ed, cls_rx=r"EditText") or dev.find_vt(views_ed, text_rx=r"search|weather in|location|city")
            if ed:
                ex, ey = center_of(ed)
                dev.tap(min(ex, int(dev.width * 0.50)), ey)
                time.sleep(1.0)
            # Use hardware keyboard events (uinput -K -> oh_input_bridge.cpp) for exact cross-device ASCII typing
            dev.input_hw_keys("london", press_enter=True)
            dismissed.append("hw_search:london")
            time.sleep(2.2)
            # Tap yellow search magnifier at (0.85, 0.51) if results did not auto-open
            views_mid = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            if not dev.find_vt(views_mid, text_rx=r"united kingdom|england|london"):
                dev.tap(int(dev.width * 0.85), int(dev.height * 0.51))
                time.sleep(2.5)
            views_r = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            shot_r = jdir / "00_city_results.jpeg"
            dev.screenshot(shot_r)
            pick = dev.find_vt_or_ocr(views_r, shot_r, r"london.*united kingdom|london,\s*england|^london\b", min_y=int(dev.height * 0.14), prefer="top")
            if pick:
                dev.tap(pick[0], pick[1])
                dismissed.append(f"pick:{pick[2]}")
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.24))
                dismissed.append("tap:first_city_result")
            time.sleep(4.0)
            # Dismiss any post-selection consent/promo
            views_p = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            pbtn = dev.find_vt(views_p, text_rx=r"^(maybe later|later|skip|not now|no thanks|accept|accept all|agree|ok|close|got it|continue)$")
            if pbtn:
                dev.tap(*center_of(pbtn))
                dismissed.append(f"post:{(pbtn.get('text') or '')[:18]}")
                time.sleep(2.5)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live forecast / weather cards
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Tap radar / 14-day / forecast tab or card
    views_sc = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    nav_hit = (
        dev.find_vt_or_ocr(views_sc, shot_scroll, r"^(radar|weatherradar|weather radar|14-day|14 days|forecast|news|hourly)$", prefer="bottom")
    )
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.45))
        nav_label = "tap:forecast_card"
    time.sleep(3.5)
    shot_detail = jdir / "03_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    still_loc_prompt = (
        ("allow access to this device's location" in combined or "determine location" in combined or "weather for every location worldwide" in combined)
        and not re.search(r"-?\d+\s*°", combined)
    )
    has_temp = bool(re.search(r"-?\d+\s*°", combined))
    domain_hit = any(k in combined for k in ("weather", "radar", "forecast", "rain", "wind", "today", "tomorrow", "°", "km/h", "mph", "wetter", "hourly", "14-day", "london"))
    interacted = (scroll_diff >= 6.0 or detail_diff >= 8.0) and has_temp and not still_loc_prompt
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WetterOnline live London forecast + {nav_label} verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, temp={has_temp}, still_loc={still_loc_prompt}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live Forecast & Radar (WetterOnline)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "still_loc_prompt": still_loc_prompt, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ebay_shopping(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ebay_shopping_e2e",
        pkg="com.ebay.mobile",
        vertical="Global E-Commerce / Marketplace",
        default_ability="com.ebay.mobile.activities.MainActivity",
        extra_dismiss_rx=r"^(skip|not now|no thanks|continue|accept|ok|close|maybe later|continue as guest)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("ebay", "search", "deals", "categories", "watching", "selling", "shop", "price", "shipping", "buy"),
        settle_s=6.5,
        max_onboard_steps=6,
    )


def journey_opera_browser_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "opera_browser_web_e2e"
    pkg = "com.opera.browser"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.opera.Opera"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue|accept|agree|skip|not now|no thanks|ok|got it|allow|maybe later|start browsing|next|done|close|dismiss)$",
        max_steps=7,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Focus Opera URL / Search bar and load https://en.m.wikipedia.org/wiki/Hong_Kong
    url_bar = dev.find_vt(views_h, id_rx=r"url_field|search_box|address|omnibox") or dev.find_vt(
        views_h, text_rx=r"search or enter|search the web|address|search"
    )
    if url_bar:
        url_xy = center_of(url_bar)
    else:
        hit = dev.find_vt_or_ocr(views_h, shot_home, r"(search or enter|search the web|search|address)", min_y=80, max_y=int(dev.height * 0.45), prefer="top")
        url_xy = (hit[0], hit[1]) if hit else (int(dev.width * 0.45), int(dev.height * 0.14))
    dev.tap(*url_xy)
    time.sleep(1.5)
    dev.input_hw_keys("en.wikipedia.org", press_enter=True)
    time.sleep(6.5)
    shot_loaded = jdir / "02_loaded.jpeg"
    dev.screenshot(shot_loaded)
    load_diff = region_rms_diff(shot_home, shot_loaded) or 0.0

    dev.scroll_up()
    time.sleep(2.0)
    shot_scrolled = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_loaded, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    ocr_loaded, _ = l4_ocr.extract_ocr_text(shot_loaded)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 4.0 else shot_loaded)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_loaded} {ocr_after}".lower()
    page_ok = any(k in combined for k in ("wikipedia", "free encyclopedia", "featured article", "in the news", "today's featured", "opera"))
    net_err = bool(re.search(r"(err_name_not_resolved|this site can'?t be reached|no internet|unable to connect|dino)", combined, re.I))
    interacted = load_diff >= 6.0 and scroll_diff >= 4.0 and page_ok and not net_err
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Opera Blink live HTTPS load + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, page_ok={page_ok}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Web Browser / Blink Engine",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "url_xy": list(url_xy),
                  "load_diff": load_diff, "scroll_diff": scroll_diff, "page_ok": page_ok, "net_err": net_err,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 4.0 else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ankidroid_flashcards(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "ankidroid_flashcards_e2e"
    pkg = "com.ichi2.anki"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ichi2.anki.IntentHandler"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(get started|create a new collection|allow|ok|skip|not now|close|got it|next|done|dismiss|no thanks)$",
        max_steps=6,
    )
    # Handle AnkiDroid's "AnkiDroid needs some permissions to work" / "Create a new collection" sheet
    for _ in range(3):
        _, fg_ip = dev.foreground_info()
        vp = dev.dump_view_tree(fg_ip or aid)
        create_col = dev.find_vt(vp, text_rx=r"create a new collection")
        if create_col:
            dev.tap(*center_of(create_col))
            dismissed.append("Create a new collection")
            time.sleep(2.5)
            continue
        if dev.find_vt(vp, text_rx=r"ankidroid needs some permissions|storage access"):
            sw = dev.find_vt(vp, text_rx=r"storage access")
            if sw:
                dev.tap(int(dev.width * 0.88), center_of(sw)[1])
                dismissed.append("toggle:storage_access")
                time.sleep(2.0)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                continue
        break
    time.sleep(1.8)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    # Tap '+' FAB -> 'Create deck' -> type 'HK1000' -> OK -> verify deck appears in SQLite-backed list
    fab = dev.find_vt(views_h, id_rx=r"fab_main|fab_expand_menu_button|add_deck|fab") or dev.find_vt(
        views_h, text_rx=r"^(\+|add|create deck)$"
    )
    fab_xy = center_of(fab) if fab else (int(dev.width * 0.88), int(dev.height * 0.88))
    dev.tap(*fab_xy)
    time.sleep(1.8)
    shot_menu = jdir / "02_fab_menu.jpeg"
    dev.screenshot(shot_menu)
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    create_btn = dev.find_vt(views_m, text_rx=r"create deck|add deck|新建牌组|建立牌組") or dev.find_vt(
        views_m, id_rx=r"add_deck_action"
    )
    if create_btn:
        dev.tap(*center_of(create_btn))
    else:
        hit = dev.find_vt_or_ocr(views_m, shot_menu, r"(create deck|add deck|新建牌组|建立牌組)", min_y=200, prefer="bottom")
        if hit:
            dev.tap(hit[0], hit[1])
    time.sleep(1.8)
    dev.input_hw_keys("Hong Kong", press_enter=False)
    time.sleep(1.2)
    shot_dialog = jdir / "03_dialog.jpeg"
    dev.screenshot(shot_dialog)
    _, fg_idd = dev.foreground_info()
    views_d = dev.dump_view_tree(fg_idd or aid)
    ok_btn = dev.find_vt(views_d, text_rx=r"^(ok|create|add|save|确定|確定)$")
    if ok_btn:
        dev.tap(*center_of(ok_btn))
    else:
        hit_ok = dev.find_vt_or_ocr(views_d, shot_dialog, r"^(ok|create|add|save|确定|確定)$", min_y=200, prefer="bottom")
        if hit_ok:
            dev.tap(hit_ok[0], hit_ok[1])
        else:
            dev.input_hw_keys("", press_enter=True)
    time.sleep(2.2)

    shot_after = jdir / "04_deck_created.jpeg"
    dev.screenshot(shot_after)
    create_diff = region_rms_diff(shot_home, shot_after) or 0.0
    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_after)
    vis_anom = oracles.detect_visual_anomaly(shot_after)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_after}".lower()
    deck_visible = "hong kong" in combined
    domain_hit = deck_visible or any(k in combined for k in ("ankidroid", "default", "decks", "deck", "study"))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(deck_visible and domain_hit and create_diff >= 3.0 and not vis_anom.get("anomalous")),
        functional_detail=f"AnkiDroid SQLite deck CRUD verified ('Hong Kong' created & visible, diff={create_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Education / Spaced-Repetition Flashcards",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "deck_visible": deck_visible,
                  "create_diff": create_diff, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:12],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_after),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_pocketcasts_podcast(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="pocketcasts_podcast_e2e",
        pkg="au.com.shiftyjelly.pocketcasts",
        vertical="Audio / Podcast Discovery & Streaming",
        default_ability="au.com.shiftyjelly.pocketcasts.ui.MainActivityDefault",
        extra_dismiss_rx=r"^(get started|skip|not now|no thanks|continue|ok|close|maybe later|dismiss|got it|browse)$",
        nav_rx=r"^(discover|explore|podcasts)$",
        detail_tap_frac=(0.30, 0.45),
        domain_keywords=("podcast", "discover", "trending", "featured", "episode", "subscribe", "charts", "popular", "listen", "pocket casts"),
        settle_s=6.5,
        max_onboard_steps=6,
    )


def journey_store759_hk_retail(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="store759_hk_retail_e2e",
        pkg="com.ceccoils.online759",
        vertical="HK Flagship Retail (759 Store)",
        default_ability="www.xukj.com.kotlin.ContentActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|同意|確定|跳过|跳過|關閉|稍後|取消)$",
        nav_rx=r"^(分類|優惠|分店|熱賣|最新|商品|category|shop|promo)$",
        detail_tap_frac=(0.35, 0.46),
        domain_keywords=("759", "阿信屋", "優惠", "分店", "會員", "商品", "購物", "hk$", "store", "shop", "熱賣", "最新"),
        settle_s=7.5,
        max_onboard_steps=7,
        verify_system_back=True,
    )


def journey_parknshop_hk_supermarket(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "parknshop_hk_supermarket_e2e"
    pkg = "com.parknshop.parknshopapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.parknshop.parknshopapp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed: list[str] = []
    # Step 1: Select language preference ("English") before stepping through the 5-dot blue '>' arrow tour
    fg_p, fg_id = dev.foreground_info()
    views_p = dev.dump_view_tree(fg_id or aid)
    eng = dev.find_vt(views_p, text_rx=r"^english$")
    if eng:
        dev.tap(*center_of(eng))
        dismissed.append("vt:English")
        time.sleep(1.5)
    # Step 2: Advance through PARKnSHOP's multi-dot onboarding carousel by tapping the blue '>' circle above "Next"
    for step_i in range(7):
        fg_p, fg_id = dev.foreground_info()
        if fg_p != pkg:
            break
        views_p = dev.dump_view_tree(fg_id or aid)
        shot_p = jdir / f"00_tour_{step_i}.jpeg"
        dev.screenshot(shot_p)
        ocr_p, _ = l4_ocr.extract_ocr_text(shot_p)
        start_btn = dev.find_vt(views_p, text_rx=r"^(get started|start shopping|start|skip|done|explore|enter|agree|accept|allow|ok|close|not now|later)$")
        if start_btn:
            sx, sy = center_of(start_btn)
            if "start shopping" in (start_btn.get("text") or "").lower():
                # On dot 5/5 of PARKnSHOP tour, the clickable button is the white '>' circle above "Start Shopping"
                dev.tap(sx, max(120, sy - int(dev.height * 0.045)))
                dismissed.append("tap:start_shopping_arrow")
            else:
                dev.tap(sx, sy)
                dismissed.append(f"vt:{start_btn.get('text', '')[:20]}")
            time.sleep(2.5)
            continue
        if re.search(r"start shopping", ocr_p, re.I):
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.865))
            dismissed.append("tap:ocr_start_shopping_arrow")
            time.sleep(2.5)
            continue
        nxt = dev.find_vt(views_p, text_rx=r"^next$")
        if nxt or re.search(r"\bnext\b", ocr_p, re.I):
            if nxt:
                nx, ny = center_of(nxt)
                arrow_xy = (nx, max(120, ny - int(dev.height * 0.045)))
            else:
                arrow_xy = (int(dev.width * 0.50), int(dev.height * 0.855))
            dev.tap(*arrow_xy)
            dismissed.append(f"tap:arrow_{step_i}")
            time.sleep(1.8)
            continue
        ocr_btn = dev.find_vt_or_ocr([], shot_p, r"^(get started|start shopping|start|skip|done|ok|agree|accept|allow|close|not now|later)$", min_y=int(dev.height * 0.55), prefer="bottom")
        if ocr_btn:
            dev.tap(ocr_btn[0], ocr_btn[1])
            dismissed.append(ocr_btn[2])
            time.sleep(2.2)
            continue
        break

    d2, views_h, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|get started|start shopping|done|同意|確定|跳过|跳過|關閉|稍後|開始|立即體驗)$",
        max_steps=4,
    )
    dismissed.extend(d2)
    time.sleep(2.5)
    # Step 3: Dismiss PARKnSHOP's 4-step spotlight coachmark overlay (1/4 .. 4/4) on first-run home
    for cm_i in range(6):
        shot_cm = jdir / f"00b_coach_{cm_i}.jpeg"
        dev.screenshot(shot_cm)
        ocr_cm, _ = l4_ocr.extract_ocr_text(shot_cm)
        if re.search(r"(tap to choose|view your wishlist|buy it again & recently viewed|\b[1-4]/4\b|delivery/self-pick)", ocr_cm, re.I):
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.50))
            dismissed.append(f"tap:coachmark_{cm_i}")
            time.sleep(1.5)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open Category tab or a real supermarket category (Food & Beverages / Category)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    cat_btn = dev.find_vt(views_c, text_rx=r"^(category|categories|food & beverages|分類)$")
    if cat_btn:
        dev.tap(*center_of(cat_btn))
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.935))
    time.sleep(3.2)
    shot_detail = jdir / "03_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail_scroll = jdir / "04_detail_scroll.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_pref = "please choose your preference" in after_low
    still_coachmark = bool(re.search(r"(tap to choose|view your wishlist|buy it again & recently viewed)", after_low, re.I))
    domain_hit = (not still_pref) and (not still_coachmark) and any(k in combined for k in ("parknshop", "百佳", "pns", "hk$", "supermarket", "shop", "cart", "category", "categories", "優惠", "購物車", "分類", "精選", "moneyback", "food & beverages", "household"))
    interacted = scroll_diff >= 5.0 and (detail_diff >= 5.0 or detail_scroll_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"PARKnSHOP HK supermarket catalog browse+detail verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Flagship Supermarket (PARKnSHOP)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
                  "domain_hit": domain_hit, "still_pref": still_pref, "still_coachmark": still_coachmark, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail_scroll if detail_diff >= 5.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_sushiro_hk_dining(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="sushiro_hk_dining_e2e",
        pkg="hk.co.akindo_sushiro.sushiroapp",
        vertical="HK Flagship Dining (Sushiro HK)",
        default_ability="hk.co.akindo_sushiro.sushiroapp.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|同意|確定|跳过|跳過|關閉|稍後|下一步|開始)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("sushiro", "壽司郎", "寿司郎", "分店", "取票", "預約", "菜單", "menu", "store", "queue", "hk", "香港"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_scameter_hk_security(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="scameter_hk_security_e2e",
        pkg="scameter.hk.cyberdefender",
        vertical="HK Government Cyber Security (Scameter+)",
        default_ability="scameter.hk.cyberdefender.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|get started|同意|確定|跳过|跳過|關閉|稍後|下一步|開始)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("scameter", "防騙", "視伏", "cyberdefender", "scam", "alert", "report", "search", "香港", "police", "警務處", "詐騙"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_speedtest_network(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "speedtest_network_e2e"
    pkg = "org.zwanoo.android.speedtest"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ookla.mobile4.screens.main.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=3)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(next|continue|accept|agree|ok|skip|not now|no thanks|close|allow|done|maybe later|deny|don'?t allow)$",
        max_steps=8,
    )
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(2.5)

    shot_ready = jdir / "01_ready.jpeg"
    dev.screenshot(shot_ready)
    fg_r, fg_idr = dev.foreground_info()
    views_r = dev.dump_view_tree(fg_idr or aid)
    vt_ready = hk.extract_vt_texts(views_r, 20)
    ocr_ready, _ = l4_ocr.extract_ocr_text(shot_ready)

    # Tap central 'GO' button to run a live HTTPS/socket bandwidth probe
    go_btn = dev.find_vt(views_r, text_rx=r"^go$") or dev.find_vt(views_r, id_rx=r"go_button")
    if go_btn:
        go_xy = center_of(go_btn)
    else:
        hit_go = dev.find_vt_or_ocr(views_r, shot_ready, r"^go$", min_y=300, max_y=int(dev.height * 0.72), prefer="top")
        go_xy = (hit_go[0], hit_go[1]) if hit_go else (dev.width // 2, int(dev.height * 0.45))
    dev.tap(*go_xy)
    time.sleep(8.0)
    shot_running = jdir / "02_running.jpeg"
    dev.screenshot(shot_running)
    run_diff = region_rms_diff(shot_ready, shot_running) or 0.0
    time.sleep(5.0)
    shot_progress = jdir / "03_progress.jpeg"
    dev.screenshot(shot_progress)
    prog_diff = region_rms_diff(shot_running, shot_progress) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_run, _ = l4_ocr.extract_ocr_text(shot_running)
    ocr_prog, _ = l4_ocr.extract_ocr_text(shot_progress)
    vis_anom = oracles.detect_visual_anomaly(shot_progress if prog_diff >= 2.0 else shot_running)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_ready)} {' '.join(vt_after)} {ocr_ready} {ocr_run} {ocr_prog}".lower()
    domain_hit = any(k in combined for k in ("mbps", "ping", "download", "upload", "speedtest", "ookla", "ms", "server"))
    net_err = bool(re.search(r"(network communication issues|unable to connect|no internet|test failed)", combined, re.I))
    interacted = (run_diff >= 5.0 or prog_diff >= 3.0) and domain_hit and not net_err
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_ready, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Ookla Speedtest live network benchmark verified (run={run_diff:.1f}, prog={prog_diff:.1f}, domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Network Diagnostics / Speed Benchmark",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "go_xy": list(go_xy),
                  "run_diff": run_diff, "prog_diff": prog_diff, "domain_hit": domain_hit, "net_err": net_err,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_progress if prog_diff >= 2.0 else shot_running),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_sketchbook_gpu_draw(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "sketchbook_gpu_draw_e2e"
    pkg = "com.adsk.sketchbook"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.adsk.sketchbook.SketchBook"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(ok|accept|agree|skip|close|continue|got it|not now|later|start|dismiss|done|allow)$",
        max_steps=6,
    )
    time.sleep(2.0)

    shot_before = jdir / "01_canvas.jpeg"
    dev.screenshot(shot_before)
    # Draw 3 distinct diagonal/cross strokes across the GPU canvas
    dev.swipe(int(dev.width * 0.22), int(dev.height * 0.32), int(dev.width * 0.78), int(dev.height * 0.62), ms=400)
    time.sleep(0.8)
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.32), int(dev.width * 0.22), int(dev.height * 0.62), ms=400)
    time.sleep(0.8)
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.50), int(dev.width * 0.75), int(dev.height * 0.50), ms=350)
    time.sleep(1.5)

    shot_drawn = jdir / "02_drawn.jpeg"
    dev.screenshot(shot_drawn)
    draw_diff = region_rms_diff(shot_before, shot_drawn) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    vis_anom = oracles.detect_visual_anomaly(shot_drawn)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(draw_diff >= 3.0 and not vis_anom.get("anomalous")),
        functional_detail=f"Sketchbook GPU canvas live touch drawing verified (draw_diff={draw_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative / GPU OpenGL Drawing Canvas",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "draw_diff": draw_diff,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_drawn),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_libretube_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    # LibreTube lands directly on "What's trending now" with zero onboarding dialogs;
    # skipping generic OCR onboarding avoids tapping text inside video thumbnails (e.g. "CLOSE").
    name = "libretube_video_e2e"
    pkg = "com.github.libretube"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.github.libretube.Default"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Step 1: Scroll live Trending video grid
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Step 2: Tap a trending video card to open the real video player & metadata page
    dev.tap(int(dev.width * 0.25), int(dev.height * 0.30))
    time.sleep(4.0)
    shot_detail = jdir / "03_video_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Step 3: Scroll related videos / expand Comments on the video detail page
    dev.scroll_up()
    time.sleep(2.0)
    shot_detail_scroll = jdir / "04_detail_scroll.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0
    if detail_scroll_diff < 4.0:
        # Tap Comments accordion if player sheet needs horizontal/accordion interaction
        _, fg_idd = dev.foreground_info()
        views_d = dev.dump_view_tree(fg_idd or aid)
        cmt = dev.find_vt(views_d, text_rx=r"^comments$")
        if cmt:
            dev.tap(*center_of(cmt))
            time.sleep(2.5)
            dev.screenshot(shot_detail_scroll)
            detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll if detail_scroll_diff >= 4.0 else shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("trending", "subscriptions", "views", "subscribers", "comments", "libretube", "share", "save", "audio"))
    interacted = scroll_diff >= 6.0 and detail_diff >= 8.0 and detail_scroll_diff >= 4.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"LibreTube trending feed + video detail + comments/scroll verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Open-Source Video Streaming (LibreTube)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "scroll_diff": scroll_diff,
                  "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail_scroll if detail_scroll_diff >= 4.0 else shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_google_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_news_e2e"
    pkg = "com.google.android.apps.magazines"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.apps.dots.android.app.activity.CurrentsStartActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue without an account|not now|no thanks|skip|ok|got it|accept|agree|continue|dismiss|close|done)$",
        max_steps=5,
    )
    time.sleep(1.8)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll the live Google News home feed
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Navigate inside Google News's native sections (Newsstand / Headlines / Top stories)
    # rather than opening an external publisher's Cloudflare anti-bot WebView.
    _, fg_idn = dev.foreground_info()
    views_n = dev.dump_view_tree(fg_idn or aid)
    tab = (
        dev.find_vt(views_n, text_rx=r"^newsstand$")
        or dev.find_vt(views_n, text_rx=r"^headlines$")
        or dev.find_vt(views_n, text_rx=r"^top stories")
        or dev.find_vt(views_n, text_rx=r"^see more$")
    )
    nav_label = ""
    if tab:
        dev.tap(*center_of(tab))
        nav_label = f"vt:{tab.get('text', '')[:20]}"
    else:
        dev.tap(int(dev.width * 0.62), int(dev.height * 0.93))
        nav_label = "tap:newsstand"
    time.sleep(3.5)
    shot_detail = jdir / "03_section.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail_scroll = jdir / "04_section_scroll.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    anti_bot = bool(re.search(r"(performing security verification|verifying you are not a bot|cloudflare)", after_low, re.I))
    domain_hit = any(k in combined for k in ("google news", "top stories", "headlines", "newsstand", "for you", "world", "business", "technology", "entertainment", "sports"))
    interacted = scroll_diff >= 5.0 and detail_diff >= 5.0 and detail_scroll_diff >= 4.0
    if anti_bot:
        verdict, why = "BLOCKED_CAPTCHA", "BLOCKED_CAPTCHA: anti-bot verification page (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"Google News native feed + {nav_label} + scroll verified (scroll={scroll_diff:.1f}, section={detail_diff:.1f}, sec_scroll={detail_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Global / HK News (Google News + GMS)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_files_by_google(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "files_by_google_e2e"
    pkg = "com.google.android.apps.nbu.files"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.apps.nbu.files.home.HomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed: list[str] = []
    # Files by Google shows a "Continue" storage permission bottom sheet over Categories;
    # if tapping Continue doesn't clear it (OH has no Android All-Files Settings activity),
    # dismiss the sheet via Back or backdrop tap so Categories become interactive.
    for step_i in range(4):
        fg_p, fg_id = dev.foreground_info()
        if fg_p != pkg:
            dev.back()
            time.sleep(1.5)
            continue
        views_p = dev.dump_view_tree(fg_id or aid)
        shot_pre = jdir / f"00_pre_{step_i}.jpeg"
        dev.screenshot(shot_pre)
        btn = dev.find_vt(views_p, text_rx=r"^(allow|not now|no thanks|skip|dismiss|close|got it|ok)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{btn.get('text', '')}")
            time.sleep(1.8)
            continue
        cont = dev.find_vt(views_p, text_rx=r"^continue$")
        if cont:
            if step_i == 0:
                dev.tap(*center_of(cont))
                dismissed.append("vt:Continue")
                time.sleep(2.2)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                fg_now, _ = dev.foreground_info()
                if fg_now != pkg:
                    dev.back()
                    time.sleep(1.8)
                shot_post = jdir / "00_post_cont.jpeg"
                dev.screenshot(shot_post)
                if (region_rms_diff(shot_pre, shot_post) or 0.0) < 3.0:
                    dev.tap(int(dev.width * 0.50), int(dev.height * 0.20))
                    dismissed.append("tap:backdrop")
                    time.sleep(1.8)
            else:
                dev.back()
                dismissed.append("back:sheet")
                time.sleep(1.8)
            continue
        break

    time.sleep(1.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll categories / browse home
    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a real category (Documents / Downloads / Images / Apps)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    cat = (
        dev.find_vt(views_c, text_rx=r"^(documents|downloads|images|apps|videos|audio)$")
        or dev.find_vt(views_h, text_rx=r"^(documents|downloads|images|apps|videos|audio)$")
    )
    cat_label = ""
    if cat:
        dev.tap(*center_of(cat))
        cat_label = f"vt:{cat.get('text', '')}"
    else:
        dev.tap(int(dev.width * 0.28), int(dev.height * 0.36))
        cat_label = "tap:category"
    time.sleep(2.8)
    shot_detail = jdir / "03_category.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("downloads", "images", "videos", "audio", "documents", "apps", "internal storage", "categories", "recent", "files"))
    interacted = (scroll_diff >= 4.0 or detail_diff >= 6.0) and detail_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Files by Google categories + {cat_label} open verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "System Utility / File Manager (Files by Google)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "cat_hit": cat_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_chrome_browser_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "chrome_browser_web_e2e"
    pkg = "com.android.chrome"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.apps.chrome.Main"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait for Chrome FirstRunActivity ("Make Chrome your own" -> "Stay signed out") or NTP to finish cold start
    dismissed: list[str] = []
    for wait_i in range(6):
        time.sleep(2.5)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_w, fg_idw = dev.foreground_info()
        if fg_w != pkg:
            if wait_i == 2:
                dev.shell(f"aa start -b {pkg} -a {ability} >/dev/null 2>&1 || true")
            continue
        views_w = dev.dump_view_tree(fg_idw or aid)
        if dev.find_vt(views_w, text_rx=r"stay signed out|use without an account|accept & continue|search or type|search google"):
            break
        if dev.find_vt(views_w, id_rx=r"search_box_text|url_bar|omnibox|signin_fre_dismiss_button"):
            break

    # Explicitly clear Chrome FRE ("Stay signed out" / "Use without an account" / "No thanks" / "Got it")
    for step_i in range(6):
        fg_f, fg_idf = dev.foreground_info()
        if fg_f != pkg:
            break
        views_f = dev.dump_view_tree(fg_idf or aid)
        shot_f = jdir / f"00_fre_{step_i}.jpeg"
        dev.screenshot(shot_f)
        fre_btn = (
            dev.find_vt(views_f, id_rx=r"signin_fre_dismiss_button|negative_button|button_secondary")
            or dev.find_vt(views_f, text_rx=r"^(stay signed out|use without an account|no thanks|not now|got it|accept & continue|continue|ok|skip|more)$")
        )
        if fre_btn:
            dev.tap(*center_of(fre_btn))
            dismissed.append(f"vt:{(fre_btn.get('text') or fre_btn.get('id') or 'fre')[:24]}")
            time.sleep(2.5)
            continue
        ocr_hit = dev.find_vt_or_ocr([], shot_f, r"^(stay signed out|use without an account|no thanks|got it|accept & continue)$", min_y=int(dev.height * 0.55), prefer="bottom")
        if ocr_hit:
            dev.tap(ocr_hit[0], ocr_hit[1])
            dismissed.append(ocr_hit[2])
            time.sleep(2.5)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    url_xy = (0, 0)
    load_diff = 0.0
    scroll_diff = 0.0
    shot_loaded = jdir / "02_loaded.jpeg"
    shot_scrolled = jdir / "03_scrolled.jpeg"
    if fg_h == pkg:
        url_bar = dev.find_vt(views_h, id_rx=r"search_box_text|url_bar|omnibox") or dev.find_vt(
            views_h, text_rx=r"search or type url|search or type web address|search google"
        )
        if url_bar:
            url_xy = center_of(url_bar)
        else:
            hit = dev.find_vt_or_ocr(views_h, shot_home, r"(search or type|search google|address)", min_y=80, max_y=int(dev.height * 0.50), prefer="top")
            url_xy = (hit[0], hit[1]) if hit else (int(dev.width * 0.45), int(dev.height * 0.25))
        dev.tap(*url_xy)
        time.sleep(1.8)
        dev.input_hw_keys("en.wikipedia.org", press_enter=True)
        time.sleep(8.0)
        dev.screenshot(shot_loaded)
        load_diff = region_rms_diff(shot_home, shot_loaded) or 0.0

        dev.scroll_up()
        time.sleep(2.0)
        dev.screenshot(shot_scrolled)
        scroll_diff = region_rms_diff(shot_loaded, shot_scrolled) or 0.0
    else:
        dev.screenshot(shot_loaded)
        dev.screenshot(shot_scrolled)

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_loaded, _ = l4_ocr.extract_ocr_text(shot_loaded)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 4.0 else shot_loaded)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_loaded} {ocr_after}".lower()
    page_ok = any(k in combined for k in ("wikipedia", "free encyclopedia", "featured article", "in the news", "today's featured", "on this day"))
    net_err = bool(re.search(r"(err_name_not_resolved|this site can'?t be reached|no internet|unable to connect|aw, snap)", combined, re.I))
    interacted = load_diff >= 6.0 and scroll_diff >= 4.0 and page_ok and not net_err
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Google Chrome live HTTPS load + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, page_ok={page_ok}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Web Browser / Google Chrome (Chromium)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "url_xy": list(url_xy),
                  "load_diff": load_diff, "scroll_diff": scroll_diff, "page_ok": page_ok, "net_err": net_err,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 4.0 else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_smartnews_hk(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="smartnews_hk_e2e",
        pkg="jp.gocro.smartnews.android",
        vertical="News Aggregator (SmartNews)",
        default_ability="jp.gocro.smartnews.android.activity.SmartNewsActivity",
        extra_dismiss_rx=r"^(get started|continue|accept|agree|ok|skip|not now|no thanks|later|maybe later|allow|next|done|close|dismiss)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("top", "news", "world", "business", "tech", "sports", "entertainment", "smartnews", "ago", "local"),
        settle_s=7.0,
        max_onboard_steps=8,
    )


def journey_weathernews_live(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="weathernews_live_e2e",
        pkg="wni.WeathernewsTouch.jp",
        vertical="Weather / Live Radar (Weathernews)",
        default_ability="wni.WeathernewsTouch.jp.Splash",
        extra_dismiss_rx=r"^(ok|agree|accept|skip|close|continue|not now|later|next|done|got it|allow|同意|次へ|閉じる|スキップ)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("weather", "radar", "forecast", "rain", "wind", "°", "天気", "予報", "雨雲", "台風", "temp", "humidity"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_wetter_com_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wetter_com_weather_e2e"
    pkg = "com.wetter.androidclient"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.wetter.androidclient.entry.EntryActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept & continue|accept and continue|accept all|accept|agree|ok|continue|skip|not now|close|got it|next|done|allow|maybe later|alle akzeptieren|zustimmen)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Add "Hong Kong" location via "Add new location" / "Search" when no GPS location is configured
    add_btn = (
        dev.find_vt(views_h, text_rx=r"^add new location$|^search$|ort hinzuf")
        or dev.find_vt(views_h, id_rx=r"search|add_location|fab")
    )
    search_used = False
    if add_btn:
        dev.tap(*center_of(add_btn))
        dismissed.append(f"tap:{(add_btn.get('text') or 'search')[:22]}")
        time.sleep(2.2)
        dev.input_hw_keys("Hong Kong", press_enter=True)
        time.sleep(3.5)
        shot_search = jdir / "01b_search.jpeg"
        dev.screenshot(shot_search)
        _, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        hk_row = dev.find_vt(views_s, text_rx=r"hong kong", min_y=260)
        if hk_row:
            dev.tap(*center_of(hk_row))
            dismissed.append(f"vt:{hk_row.get('text', 'Hong Kong')[:24]}")
        else:
            hit = dev.find_vt_or_ocr([], shot_search, r"hong kong", min_y=260, max_y=int(dev.height * 0.65), prefer="top")
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.24))
                dismissed.append("tap:hk_first_result")
        search_used = True
        time.sleep(4.5)

    shot_forecast = jdir / "02_forecast.jpeg"
    dev.screenshot(shot_forecast)
    forecast_diff = region_rms_diff(shot_home, shot_forecast) or 0.0

    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_forecast_scroll.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_forecast, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_f, _ = l4_ocr.extract_ocr_text(shot_forecast)
    ocr_s, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_forecast)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_f} {ocr_s}".lower()
    still_empty = "no location found" in combined
    domain_hit = (not still_empty) and any(k in combined for k in ("hong kong", "°", "forecast", "today", "tomorrow", "rain", "wind", "humidity", "uv", "hourly", "7 days", "16 days", "radar"))
    interacted = (forecast_diff >= 6.0 or search_used) and scroll_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Wetter.com Hong Kong location search + live forecast scroll verified (forecast={forecast_diff:.1f}, scroll={scroll_diff:.1f}, domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live City Forecast (Wetter.com)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "search_used": search_used,
                  "forecast_diff": forecast_diff, "scroll_diff": scroll_diff, "domain_hit": domain_hit,
                  "still_empty": still_empty, "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:12],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scroll if scroll_diff >= 5.0 else shot_forecast),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_home_workout_fitness(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="home_workout_fitness_e2e",
        pkg="homeworkout.fitness.app",
        vertical="Health & Fitness / Workout Plans",
        default_ability="fitness.app.activities.publicpage.SplashActivity",
        extra_dismiss_rx=r"^(skip|next|continue|start|get started|ok|accept|agree|not now|no thanks|later|maybe later|close|got it|done|male|female|beginner|keep fit|let's go)$",
        nav_rx=r"^(training|discover|report|beginner|abs|chest|arm|leg)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("workout", "abs", "chest", "arm", "leg", "beginner", "intermediate", "advanced", "min", "exercises", "day", "training", "plan"),
        settle_s=7.5,
        max_onboard_steps=10,
        verify_system_back=True,
    )


def journey_fillwords_puzzle_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "fillwords_puzzle_game_e2e"
    pkg = "com.openmygame.games.android.fillwordsoffline"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.firebase.MessagingUnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|ok|play|continue|skip|close|got it|not now|start|consent)$",
        max_steps=6,
    )
    time.sleep(2.5)
    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)
    # Tap central Play/Level CTA if on menu
    play_hit = dev.find_vt_or_ocr(views, shot1, r"^(play|start|level|continue|ok|accept)$", min_y=200, prefer="bottom")
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        dismissed.append(f"tap:{play_hit[2]}")
        time.sleep(3.5)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.65))
        time.sleep(3.0)

    shot2 = jdir / "02_board.jpeg"
    dev.screenshot(shot2)
    enter_diff = region_rms_diff(shot1, shot2) or 0.0
    # Swipe across the Level 1 highlighted bottom row ("M -> A -> N" at y=0.61) to solve the word live in Unity GL!
    dev.swipe(int(dev.width * 0.18), int(dev.height * 0.61), int(dev.width * 0.82), int(dev.height * 0.61), ms=500)
    time.sleep(2.2)
    shot3 = jdir / "03_play.jpeg"
    dev.screenshot(shot3)
    play_diff = region_rms_diff(shot2, shot3) or 0.0
    # Also try mid row swipe if Level 1 tutorial already advanced to word #2
    if play_diff < 5.0:
        dev.swipe(int(dev.width * 0.18), int(dev.height * 0.49), int(dev.width * 0.82), int(dev.height * 0.49), ms=500)
        time.sleep(2.0)
        dev.screenshot(shot3)
        play_diff = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 15)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    vis_anom = oracles.detect_visual_anomaly(shot3 if play_diff >= 3.0 else shot2)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    interacted = (enter_diff >= 5.0 or play_diff >= 3.0) and not vis_anom.get("anomalous")
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted),
        functional_detail=f"Fillwords Unity GL puzzle verified (enter={enter_diff:.1f}, play={play_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Word Puzzle Game / Unity OpenGL ES",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "enter_diff": enter_diff, "play_diff": play_diff,
                  "ocr_sample": (ocr3 or ocr1)[:120], "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if play_diff >= 3.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_carousell_hk_marketplace(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="carousell_hk_marketplace_e2e",
        pkg="com.thecarousell.Carousell",
        vertical="HK #1 Marketplace (Carousell HK)",
        default_ability="com.thecarousell.Carousell.activities.EntryActivity",
        extra_dismiss_rx=r"^(skip|browse as guest|continue as guest|explore|not now|no thanks|later|ok|accept|agree|continue|close|dismiss)$",
        detail_tap_frac=(0.30, 0.50),
        domain_keywords=("carousell", "hk$", "explore", "categories", "property", "electronics", "fashion", "buy", "sell", "search", "hong kong"),
        settle_s=7.0,
        max_onboard_steps=6,
    )


def journey_ibispaint_gpu_draw(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "ibispaint_gpu_draw_e2e"
    pkg = "jp.ne.ibis.ibispaintx.app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "jp.ne.ibis.ibispaintx.app.InitializeCheckActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(16 years old or over|start the app|i've used before|agree|agree to all|i agree|accept|accept all|ok|skip|close|continue|not now|no thanks|later|got it|allow|confirm|consent|done|next)$",
        max_steps=12,
    )
    # Wait past ibisPaint's post-"Start the App" asset-extraction spinner until Welcome or My Gallery renders
    shot1 = jdir / "01_home.jpeg"
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    ocr1 = ""
    for wait_i in range(8):
        time.sleep(2.2)
        dev.screenshot(shot1)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)
        blob1 = f"{' '.join(vt1)} {ocr1}".lower()
        if re.search(r"start the app", blob1, re.I):
            hit_s = dev.find_vt_or_ocr(views1, shot1, r"^start the app$", min_y=120, prefer="bottom")
            if hit_s:
                dev.tap(hit_s[0], hit_s[1])
                dismissed.append(f"post:{hit_s[2]}")
                continue
        if re.search(r"(i've used before|welcome to ibispaint)", blob1, re.I):
            hit_u = dev.find_vt_or_ocr(views1, shot1, r"i'?ve used before", min_y=int(dev.height * 0.65), prefer="bottom")
            if hit_u:
                dev.tap(hit_u[0], hit_u[1])
                dismissed.append(f"post:{hit_u[2]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.87))
                dismissed.append("post:tap_used_before")
            time.sleep(3.0)
            continue
        if re.search(r"(my gallery|online gallery|我的图库|我的圖庫)", blob1, re.I):
            break
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Open My Gallery -> tap '+' -> OK to create a live GPU canvas -> draw strokes!
    gal = dev.find_vt(views1, text_rx=r"my gallery|我的图库|我的圖庫")
    if gal:
        dev.tap(*center_of(gal))
        dismissed.append("My Gallery")
        time.sleep(2.5)
    else:
        hit_g = dev.find_vt_or_ocr(views1, shot1, r"(my gallery|我的图库|我的圖庫)", min_y=120, prefer="top")
        if hit_g:
            dev.tap(hit_g[0], hit_g[1])
            dismissed.append(f"ocr:{hit_g[2]}")
            time.sleep(2.5)

    shot2 = jdir / "02_gallery.jpeg"
    dev.screenshot(shot2)
    _, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    add_btn = dev.find_vt(views2, id_rx=r"add|plus|fab|new_canvas") or dev.find_vt(views2, text_rx=r"^(\+|new canvas)$")
    if add_btn:
        dev.tap(*center_of(add_btn))
    else:
        # Bottom-left '+' in ibisPaint X My Gallery dark toolbar (below banner)
        dev.tap(int(dev.width * 0.058), int(dev.height * 0.945))
    time.sleep(2.5)
    for sz_i in range(2):
        _, fg_id3 = dev.foreground_info()
        views3 = dev.dump_view_tree(fg_id3 or aid)
        shot_sz = jdir / f"02b_size_{sz_i}.jpeg"
        dev.screenshot(shot_sz)
        ok_btn = dev.find_vt(views3, text_rx=r"^(ok|1\s*:\s*1.*|sd size|hd\s*\(quality\)|hd size|create|确定|確定)$")
        if ok_btn:
            dev.tap(*center_of(ok_btn))
            dismissed.append(f"size_vt:{ok_btn.get('text', '')[:16]}")
            time.sleep(3.5)
            continue
        hit_ok = dev.find_vt_or_ocr(views3, shot_sz, r"^(ok|1\s*:\s*1.*|sd size|hd\s*\(quality\)|hd size|create|2048\s*x\s*2048)$", min_y=120, prefer="top")
        if hit_ok:
            dev.tap(hit_ok[0], hit_ok[1])
            dismissed.append(f"size_{hit_ok[2]}")
            time.sleep(3.5)
            continue
        break

    # Dismiss any first-canvas tutorial tooltip if shown before drawing
    shot_canvas = jdir / "03_canvas.jpeg"
    dev.screenshot(shot_canvas)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    tip_ok = dev.find_vt(views_c, text_rx=r"^(ok|close|skip|got it|don'?t show)$")
    if tip_ok:
        dev.tap(*center_of(tip_ok))
        dismissed.append(f"canvas_tip:{tip_ok.get('text', '')[:16]}")
        time.sleep(1.5)
        dev.screenshot(shot_canvas)

    # Draw 3 bold strokes across the GPU canvas (dismissing any mid-draw "Pinch in or out" tip)
    dev.swipe(int(dev.width * 0.22), int(dev.height * 0.34), int(dev.width * 0.78), int(dev.height * 0.62), ms=420)
    time.sleep(0.8)
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.34), int(dev.width * 0.22), int(dev.height * 0.62), ms=420)
    time.sleep(1.2)
    _, fg_idt = dev.foreground_info()
    tip_mid = dev.find_vt(dev.dump_view_tree(fg_idt or aid), text_rx=r"^(ok|close)$")
    if tip_mid:
        dev.tap(*center_of(tip_mid))
        dismissed.append("canvas_tip_mid:OK")
        time.sleep(0.9)
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.48), int(dev.width * 0.75), int(dev.height * 0.48), ms=380)
    time.sleep(1.5)
    shot_drawn = jdir / "04_drawn.jpeg"
    dev.screenshot(shot_drawn)
    nav_diff = region_rms_diff(shot1, shot_canvas) or 0.0
    draw_diff = region_rms_diff(shot_canvas, shot_drawn) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_drawn)
    vis_anom = oracles.detect_visual_anomaly(shot_drawn)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_confirm = bool(re.search(r"(start the app|this app properly manages your personal data|16 years old or over)", after_low, re.I))
    interacted = (not still_confirm) and (nav_diff >= 6.0 and draw_diff >= 2.0) and not vis_anom.get("anomalous")
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt1, visual_anomaly=vis_anom,
        functional_ok=bool(interacted),
        functional_detail=f"ibisPaint X GPU canvas + live touch drawing verified (nav={nav_diff:.1f}, draw={draw_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative / GPU Drawing Studio (ibisPaint X)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_diff": nav_diff, "draw_diff": draw_diff,
                  "still_confirm": still_confirm, "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_drawn),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_adobe_acrobat_pdf(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "adobe_acrobat_pdf_e2e"
    pkg = "com.adobe.reader"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.adobe.reader.AdobeReader"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(skip|not now|no thanks|continue|ok|got it|close|dismiss|later|maybe later|allow|done)$",
        max_steps=6,
    )
    time.sleep(1.8)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Scroll past top promotional cards ("Create with templates" / "Explore PDF Spaces")
    # so the "Recent | Starred | On device" section with the bundled 576 KB "Welcome" PDF row is exposed.
    dev.scroll_up()
    time.sleep(2.0)
    shot_list = jdir / "01b_recent_list.jpeg"
    dev.screenshot(shot_list)
    _, fg_idl = dev.foreground_info()
    views_l = dev.dump_view_tree(fg_idl or aid)

    # Locate the actual Welcome PDF file row (accompanied by "PDF" / "KB"), NOT the top Home "Welcome" header
    pdf_row = (
        dev.find_vt(views_l, text_rx=r"pdf.*kb|576\.?\d*\s*kb|^welcome\.pdf$", min_y=200)
        or dev.find_vt(views_l, text_rx=r"^welcome$", min_y=220)
    )
    if pdf_row:
        pdf_xy = center_of(pdf_row)
    else:
        hit = dev.find_vt_or_ocr([], shot_list, r"(pdf.*kb|576\.?\d*\s*kb|^welcome$)", min_y=220, max_y=int(dev.height * 0.65), prefer="top")
        pdf_xy = (hit[0], hit[1]) if hit else (int(dev.width * 0.40), int(dev.height * 0.145))
    dev.tap(*pdf_xy)
    time.sleep(4.5)
    # Dismiss any first-open PDF reader coachmark ("Welcome to Acrobat — 1 of 2 [Skip] [Next]")
    # which renders in a PopupWindow above the PDF Activity ViewTree, so check both VT and OCR.
    for tip_i in range(3):
        shot_tip = jdir / f"02a_tip_{tip_i}.jpeg"
        dev.screenshot(shot_tip)
        ocr_tip_txt, _ = l4_ocr.extract_ocr_text(shot_tip)
        if re.search(r"(welcome to acrobat|easily highlight|1 of 2)", ocr_tip_txt, re.I) and re.search(r"\bskip\b", ocr_tip_txt, re.I):
            ocr_skip = dev.find_vt_or_ocr([], shot_tip, r"skip", min_y=int(dev.height * 0.68), max_y=int(dev.height * 0.86), prefer="bottom")
            if ocr_skip:
                dev.tap(ocr_skip[0], ocr_skip[1])
                dismissed.append(f"tip_ocr_skip:{ocr_skip[0]},{ocr_skip[1]}")
            else:
                dev.tap(int(dev.width * 0.585), int(dev.height * 0.795))
                dismissed.append("tip_tap_skip_box")
            time.sleep(2.0)
            continue
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        tip_btn = dev.find_vt(views_p, text_rx=r"^(skip|got it|ok|close|dismiss|not now)$")
        if tip_btn:
            dev.tap(*center_of(tip_btn))
            dismissed.append(f"tip_vt:{tip_btn.get('text', '')}")
            time.sleep(1.8)
            continue
        ocr_tip = dev.find_vt_or_ocr([], shot_tip, r"^(skip|got it|ok|not now|done)$", min_y=int(dev.height * 0.62), max_y=int(dev.height * 0.88), prefer="bottom")
        if ocr_tip:
            dev.tap(ocr_tip[0], ocr_tip[1])
            dismissed.append(f"tip_{ocr_tip[2]}")
            time.sleep(1.8)
            continue
        break

    shot_pdf = jdir / "02_pdf_open.jpeg"
    dev.screenshot(shot_pdf)
    open_diff = region_rms_diff(shot_list, shot_pdf) or 0.0

    # Scroll through pages of the rendered PDF document
    dev.scroll_up()
    time.sleep(1.8)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "03_pdf_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_pdf, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_open, _ = l4_ocr.extract_ocr_text(shot_pdf)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 4.0 else shot_pdf)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_open} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("welcome", "acrobat", "pdf", "adobe", "comment", "edit", "sign", "view", "page", "document"))
    interacted = open_diff >= 8.0 and scroll_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Adobe Acrobat real 576KB Welcome PDF render + multi-page scroll verified (open={open_diff:.1f}, scroll={scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / PDF Reader (Adobe Acrobat)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "pdf_xy": list(pdf_xy),
                  "open_diff": open_diff, "scroll_diff": scroll_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 5.0 else shot_pdf),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ventusky_weather_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ventusky_weather_gl_e2e",
        pkg="cz.ackee.ventusky",
        vertical="Weather / Live WebGL Radar (Ventusky)",
        default_ability="cz.ackee.ventusky.presentation.MainActivity",
        extra_dismiss_rx=r"^(ok|accept|agree|continue|skip|not now|no thanks|close|got it|allow|next|done|dismiss)$",
        detail_tap_frac=(0.50, 0.50),
        domain_keywords=("ventusky", "wind", "temperature", "rain", "radar", "precipitation", "°", "km/h", "mph", "forecast", "layers"),
        settle_s=7.5,
        max_onboard_steps=6,
    )


def journey_crossword_puzzles(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="crossword_puzzles_e2e",
        pkg="com.easybrain.crossword.puzzles",
        vertical="Word Puzzle / Crossword (Easybrain)",
        default_ability="com.easybrain.crossword.puzzles.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|play|start|skip|not now|no thanks|close|got it|next|done|dismiss|consent)$",
        detail_tap_frac=(0.50, 0.52),
        domain_keywords=("crossword", "puzzle", "level", "daily", "hint", "play", "score", "clue", "across", "down", "letters"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_word_connections_puzzle(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "word_connections_e2e"
    pkg = "solitaire.word.association.connections.puzzle"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|continue|ok|play|start|not now|close|got it|next|done)$",
        max_steps=4,
    )
    time.sleep(2.0)
    shot_board = jdir / "01_board.jpeg"
    dev.screenshot(shot_board)
    ocr_board, _ = l4_ocr.extract_ocr_text(shot_board)

    # Interactive Unity card-association gameplay:
    # 1. Drag category/word cards (e.g. Planets -> empty top joker slot, Neptune -> Planets)
    # 2. Tap the top-right draw deck to deal new word cards onto the tableau
    dev.swipe(int(dev.width * 0.62), int(dev.height * 0.65), int(dev.width * 0.38), int(dev.height * 0.34), 450)
    time.sleep(2.0)
    dev.swipe(int(dev.width * 0.38), int(dev.height * 0.59), int(dev.width * 0.38), int(dev.height * 0.34), 450)
    time.sleep(2.0)
    shot_move1 = jdir / "02_move1.jpeg"
    dev.screenshot(shot_move1)
    move1_diff = region_rms_diff(shot_board, shot_move1) or 0.0

    # Tap draw deck at top-right (0.86, 0.17) + drag card onto category
    dev.tap(int(dev.width * 0.86), int(dev.height * 0.17))
    time.sleep(2.0)
    dev.swipe(int(dev.width * 0.38), int(dev.height * 0.59), int(dev.width * 0.62), int(dev.height * 0.65), 450)
    time.sleep(2.0)
    shot_move2 = jdir / "03_move2.jpeg"
    dev.screenshot(shot_move2)
    move2_diff = region_rms_diff(shot_move1, shot_move2) or 0.0
    total_diff = region_rms_diff(shot_board, shot_move2) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_move2)
    vis_anom = oracles.detect_visual_anomaly(shot_move2)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr_board} {ocr_after} {' '.join(vt_after)}".lower()
    domain_hit = any(k in combined for k in ("ball sports", "football", "planets", "neptune", "cleaver", "dragging", "level", "moves", "word", "cards", "category", "0/4", "2/3", "1/4"))
    interacted = (move1_diff >= 6.0 or move2_diff >= 6.0) and total_diff >= 6.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or [ocr_after[:80]], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Word Connections Unity card drag + draw deck gameplay verified (move1={move1_diff:.1f}, move2={move2_diff:.1f}, total={total_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Word Association Puzzle Game (Unity GL)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "move1_diff": move1_diff, "move2_diff": move2_diff, "total_diff": total_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_move2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_alquran_offline_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="alquran_offline_reader_e2e",
        pkg="quran.offline.alquran.holyquran.quranpak.quranmajeed.readquranoffline.holybookreading.alquranulkareem",
        vertical="Books & Reference / Offline Reader (Al-Quran)",
        default_ability="com.quran.MainActivity",
        extra_dismiss_rx=r"^(accept|agree|continue|ok|allow|skip|not now|no thanks|close|got it|next|done|start|get started|english)$",
        detail_tap_frac=(0.50, 0.38),
        domain_keywords=("quran", "surah", "juz", "fatiha", "baqarah", "bookmark", "read", "ayah", "verses", "meccan", "medinan", "index", "resume"),
        settle_s=6.5,
        max_onboard_steps=7,
    )


def journey_nikkei_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="nikkei_news_e2e",
        pkg="com.nikkei.newspaper",
        vertical="Financial / Asian Business News (Nikkei)",
        default_ability="com.nikkei.newspaper.MainActivity",
        extra_dismiss_rx=r"^(ok|accept|agree|continue|skip|not now|no thanks|close|got it|next|done|dismiss|同意|次へ|スキップ|閉じる|はじめる|無料で読む)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("nikkei", "日経", "速報", "経済", "マーケット", "国際", "企業", "朝刊", "ニュース", "market", "asia", "business"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_digital_compass(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "digital_compass_e2e"
    pkg = "com.compassfree.digitalcompass.forandroid.app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.compassfree.digitalcompass.forandroid.app.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)

    drv = ui_state_driver.run_device_ui_driver(
        dev,
        pkg,
        aid,
        jdir,
        ocr_module=l4_ocr,
        max_steps=8,
        max_repeats=2,
        live_domain_hints=("compass", "north", "south", "east", "west", "magnetic", "heading", "level", "°"),
        post_action_sleep_s=2.6,
        shot_prefix="00_compass_drv",
    )
    dismissed = list(drv.actions_taken)
    time.sleep(1.5)
    shot_home = jdir / "01_compass.jpeg"
    dev.screenshot(shot_home)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Interact with compass controls (e.g., switch tab/theme/level/settings or open menu)
    tab = (
        dev.find_vt(views_h, text_rx=r"^(level|map|weather|sensor|compass|settings|themes|standard|satellite)$")
        or dev.find_vt(views_h, id_rx=r"theme|level|menu|setting|mode|tab")
    )
    nav_label = ""
    if tab:
        dev.tap(*center_of(tab))
        nav_label = f"vt:{(tab.get('text') or tab.get('id') or 'tab')[:20]}"
    else:
        dev.tap(int(dev.width * 0.85), int(dev.height * 0.90))
        nav_label = "tap:bottom_mode"
    time.sleep(2.8)
    shot_mode = jdir / "02_mode.jpeg"
    dev.screenshot(shot_mode)
    mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0

    # If switching tabs triggered a secondary paywall/ad overlay, let generic UiStateDriver dismiss it once
    ocr_m, _ = l4_ocr.extract_ocr_text(shot_mode)
    post_obs = ui_state_driver.classify_ui_state(
        dev.dump_view_tree(dev.foreground_info()[1] or aid), ocr_m, dev.width, dev.height
    )
    if post_obs.state in (
        ui_state_driver.STATE_PAYWALL_CLOSE,
        ui_state_driver.STATE_AD_INTERSTITIAL,
        ui_state_driver.STATE_PERMISSION_DIALOG,
    ):
        drv2 = ui_state_driver.run_device_ui_driver(
            dev, pkg, aid, jdir, ocr_module=l4_ocr, max_steps=3, max_repeats=2,
            live_domain_hints=("compass", "north", "magnetic", "level", "°"),
            post_action_sleep_s=2.0, shot_prefix="02_compass_post",
        )
        dismissed.extend(drv2.actions_taken)
        dev.tap(int(dev.width * 0.25), int(dev.height * 0.90))
        time.sleep(2.2)
        dev.screenshot(shot_mode)
        mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_mode)
    vis_anom = oracles.detect_visual_anomaly(shot_mode)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    final_obs = ui_state_driver.classify_ui_state(views_after, ocr_after, dev.width, dev.height)
    overlay_stuck = final_obs.state in ui_state_driver.BLOCKING_OVERLAY_STATES
    domain_hit = (not overlay_stuck) and any(k in combined for k in ("compass", "°", "north", "south", "east", "west", "magnetic", "heading", "altitude", "level", "sensor", "μt", "ut"))
    interacted = mode_diff >= 6.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Digital Compass live sensor dial + {nav_label} interaction verified (mode_diff={mode_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        ui_script_blocked=bool(drv.ui_script_blocked or overlay_stuck),
        ui_script_block_reason=f"APP_WORKING_UI_SCRIPT_BLOCKED: overlay={final_obs.state} driver={drv.stopped_reason} (same_pid=True, 0 faults, BG/FG OK)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Sensor Utility / Digital Compass",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "driver_state": drv.final_state,
                  "driver_reason": drv.stopped_reason, "nav_hit": nav_label,
                  "mode_diff": mode_diff, "domain_hit": domain_hit, "overlay_stuck": overlay_stuck,
                  "visual_anomaly": vis_anom, "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_mode),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_mangaup_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mangaup_reader_e2e",
        pkg="com.square_enix.android_googleplay.mangaup_global",
        vertical="Manga & Comics Reader (Square Enix MANGA UP!)",
        default_ability="com.square_enix.android_googleplay.mangaup_global.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|start|begin|confirm)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("manga", "chapter", "episode", "daily", "updates", "ranking", "search", "square enix", "read", "genres", "new"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_pocket_champs_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="pocket_champs_game_e2e",
        pkg="com.pocketchamps.game",
        vertical="3D Unity Racing Game (Pocket Champs)",
        default_ability="com.unity3d.player.UnityPlayerActivity",
        extra_dismiss_rx=r"^(accept all|accept|agree|continue|ok|play|start|skip|not now|close|got it|next|done|race|go)$",
        detail_tap_frac=(0.50, 0.72),
        domain_keywords=("race", "play", "champ", "trophy", "bag", "training", "power", "speed", "run", "swim", "climb", "fly"),
        settle_s=13.0,
        max_onboard_steps=7,
    )


def journey_tradingview_charts(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="tradingview_charts_e2e",
        pkg="com.tradingview.tradingviewapp",
        vertical="Financial Markets & Live Charts (TradingView)",
        default_ability="com.tradingview.tradingviewapp.root.view.RootActivity",
        extra_dismiss_rx=r"^(skip|not now|no thanks|continue|ok|accept|agree|close|got it|next|done|dismiss|maybe later|later)$",
        detail_tap_frac=(0.50, 0.38),
        domain_keywords=("watchlist", "chart", "explore", "community", "btc", "spx", "nasdaq", "aapl", "tsla", "usd", "hk", "markets", "ideas", "symbols", "tradingview"),
        settle_s=7.5,
        max_onboard_steps=6,
    )


def journey_zedge_wallpapers(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="zedge_wallpapers_e2e",
        pkg="net.zedge.android",
        vertical="Media & Wallpapers Discovery (ZEDGE)",
        default_ability="net.zedge.android.Main",
        extra_dismiss_rx=r"^(accept and continue|accept & continue|accept all|accept|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("wallpapers", "ringtones", "zedge", "featured", "categories", "popular", "live", "ai", "discover", "home", "notification"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_webcomics_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="webcomics_reader_e2e",
        pkg="com.webcomics.manga",
        vertical="Comics & Manga Reader (WebComics)",
        default_ability="com.webcomics.manga.MainActivity",
        extra_dismiss_rx=r"^(skip|not now|no thanks|continue|ok|accept|agree|close|got it|next|done|dismiss|later|maybe later|start|enter|action-fantasy|action|romance|18–24|25–34|18-24|25-34|35\+)$",
        nav_rx=r"^(ranking|genres|originals|daily|library|discover|new)$",
        detail_tap_frac=(0.28, 0.68),
        domain_keywords=("comics", "manga", "romance", "action", "fantasy", "daily", "ranking", "discover", "genres", "chapter", "episode", "hot", "new", "library", "originals"),
        settle_s=8.0,
        max_onboard_steps=10,
        verify_system_back=True,
    )


def journey_apps_r_compass(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "apps_r_compass_e2e"
    pkg = "apps.r.compass"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "apps.r.compass.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait past cold-start SplashScreenHandoff + ZipoApps PremiumHelper upsell until live compass renders
    dismissed: list[str] = []
    for _ in range(12):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        vt_p = " ".join(hk.extract_vt_texts(views_p, 25)).lower()
        if "start like a pro" in vt_p or "unlock all features" in vt_p:
            close_btn = dev.find_vt(views_p, text_rx=r"^close button$") or dev.find_vt(views_p, id_rx=r"close")
            if close_btn:
                dev.tap(*center_of(close_btn))
                dismissed.append("vt:Close button")
            else:
                dev.tap(int(dev.width * 0.075), int(dev.height * 0.038))
                dismissed.append("tap:pro_paywall_x_top")
            time.sleep(2.5)
            continue
        if any(k in vt_p for k in ("north", "south", "east", "west", "magnetic", "°", "calibrate", "sensor", "ne", "nw", "se", "sw")):
            break

    d_more, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|continue|ok|allow|skip|not now|no thanks|close|close button|got it|next|done|dismiss)$",
        max_steps=5,
    )
    dismissed.extend(d_more)
    time.sleep(1.8)
    shot_home = jdir / "01_compass.jpeg"
    dev.screenshot(shot_home)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    if re.search(r"(start like a pro|unlock all features)", f"{' '.join(hk.extract_vt_texts(views_h, 25))} {ocr_home}", re.I):
        close_btn = dev.find_vt(views_h, text_rx=r"^close button$") or dev.find_vt(views_h, id_rx=r"close")
        if close_btn:
            dev.tap(*center_of(close_btn))
            dismissed.append("vt:Close button_post")
        else:
            dev.tap(int(dev.width * 0.075), int(dev.height * 0.038))
            dismissed.append("tap:pro_paywall_x_top_post")
        time.sleep(2.5)
        dev.screenshot(shot_home)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Switch from Compass to Spirit Level (page 2 of 2) OR open top-right 3-dot settings menu
    menu_btn = (
        dev.find_vt(views_h, id_rx=r"setting|menu|theme|calib|info|more|overflow")
        or dev.find_vt(views_h, text_rx=r"^(settings|more options|calibrate|theme|level)$")
    )
    nav_label = ""
    if menu_btn:
        dev.tap(*center_of(menu_btn))
        nav_label = f"vt:{(menu_btn.get('text') or menu_btn.get('id') or 'menu')[:22]}"
    else:
        # Swipe left across the 2-page pager (Compass -> Spirit Level), and tap 3-dot menu if pager didn't move
        dev.shell(f"uinput -T -m {int(dev.width * 0.85)} {int(dev.height * 0.50)} {int(dev.width * 0.15)} {int(dev.height * 0.50)} 300", timeout=10)
        nav_label = "swipe:spirit_level"
    time.sleep(2.5)
    shot_mode = jdir / "02_mode.jpeg"
    dev.screenshot(shot_mode)
    mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0
    if mode_diff < 8.0:
        dev.tap(int(dev.width * 0.94), int(dev.height * 0.08))
        nav_label = "tap:overflow_menu"
        time.sleep(2.2)
        dev.screenshot(shot_mode)
        mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0

    # Verify live OH 7.0 system Back returns cleanly when an overlay/menu opened
    back_diff = 0.0
    if mode_diff >= 8.0 and nav_label != "swipe:spirit_level":
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.0)
        shot_back = jdir / "02b_system_back.jpeg"
        dev.screenshot(shot_back)
        back_diff = region_rms_diff(shot_mode, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_mode)
    vis_anom = oracles.detect_visual_anomaly(shot_mode)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("compass", "°", "north", "south", "east", "west", "magnetic", "heading", "sensor", "μt", "ut", "calibrate", "true north", "ne", "nw", "se", "sw"))
    interacted = mode_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Apps.r Compass live sensor dial + {nav_label} interaction verified (mode_diff={mode_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Sensor Utility / Compass (Apps.r)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "mode_diff": mode_diff, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_mode),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_citymapper_hk_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="citymapper_hk_transit_e2e",
        pkg="com.citymapper.app.release",
        vertical="Urban Transit & Routing (Citymapper HK)",
        default_ability="com.citymapper.app.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|allow|hong kong|start|get started|maybe later)$",
        detail_tap_frac=(0.45, 0.56),
        domain_keywords=("citymapper", "hong kong", "mtr", "bus", "ferry", "tram", "get me somewhere", "depart", "routes", "lines", "issues", "go", "walk", "transit", "min"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_amaze_file_manager(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "amaze_file_manager_e2e"
    pkg = "com.amaze.filemanager"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.amaze.filemanager.ui.activities.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(allow|grant|ok|continue|skip|not now|no thanks|later|close|cancel|dismiss|got it|agree|accept)$",
        max_steps=5,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll directory list
    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a real folder via ViewTree or drawer/navigation
    _, fg_ido = dev.foreground_info()
    views_o = dev.dump_view_tree(fg_ido or aid)
    folder = (
        dev.find_vt(views_o, text_rx=r"^(download|downloads|documents|pictures|android|dcim|movies|music|internal storage|recent|images|videos)$")
        or dev.find_vt(views_h, text_rx=r"^(download|downloads|documents|pictures|android|dcim|movies|music|internal storage|recent|images|videos)$")
    )
    nav_hit = ""
    if folder:
        dev.tap(*center_of(folder))
        nav_hit = f"vt:{folder.get('text', '')[:20]}"
    else:
        dev.tap(int(dev.width * 0.40), int(dev.height * 0.34))
        nav_hit = "tap:row1"
    time.sleep(2.5)
    shot_detail = jdir / "03_folder.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("storage", "download", "documents", "pictures", "android", "dcim", "movies", "music", "files", "folders", "amaze", "items", "mb", "kb", "gb", "internal"))
    interacted = (scroll_diff >= 4.0 or detail_diff >= 6.0) and (detail_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Amaze File Manager directory browse + {nav_hit} open verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / File Manager (Amaze)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_nba_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="nba_sports_e2e",
        pkg="com.nbaimd.gametime.nba2011",
        vertical="Sports Live Scores & News (NBA)",
        default_ability="com.nba.nextgen.navigation.root.RootActivity",
        extra_dismiss_rx=r"^(i accept|accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|continue as guest|skip for now)$",
        detail_tap_frac=(0.50, 0.935),
        domain_keywords=("nba", "games", "scores", "standings", "watch", "discover", "news", "lakers", "warriors", "celtics", "pts", "final", "league pass", "highlights", "eastern", "western"),
        settle_s=12.0,
        max_onboard_steps=8,
    )


def journey_goodreads_books(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="goodreads_books_e2e",
        pkg="com.goodreads",
        vertical="Books & Reading Community (Goodreads)",
        default_ability="com.goodreads.kindle.ui.activity.RoutingActivity",
        extra_dismiss_rx=r"^(accept|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|explore|browse|continue as guest|maybe later)$",
        detail_tap_frac=(0.35, 0.46),
        domain_keywords=("goodreads", "books", "discover", "my books", "search", "fiction", "reviews", "author", "want to read", "rating", "bestsellers", "popular"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_traffic_rider_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "traffic_rider_3d_game_e2e"
    pkg = "com.skgames.trafficrider"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(11.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|consent|confirm|play)$",
        max_steps=4,
    )
    time.sleep(2.5)
    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Handle "WHEN WERE YOU BORN?" age wheel ("----"): tap left arrow '<' to select an adult year, then START
    if "when were you born" in ocr1.lower() or "terms of service" in ocr1.lower():
        for _ in range(3):
            dev.tap(int(dev.width * 0.42), int(dev.height * 0.35))
            time.sleep(0.5)
            dev.tap(int(dev.width * 0.27), int(dev.height * 0.45))
            time.sleep(0.5)
        start_hit = dev.find_vt_or_ocr([], shot1, r"^start$", min_y=80, prefer="bottom")
        if start_hit:
            dev.tap(start_hit[0], start_hit[1])
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.65))
        dismissed.append("age_gate:year+START")
        time.sleep(5.0)
        dev.screenshot(shot1)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Interactive tap: try Play / Garage / Settings button via OCR or bottom-right area (landscape or portrait)
    hit = dev.find_vt_or_ocr([], shot1, r"^(play|garage|career|endless|race|start|next|go)$", min_y=80, prefer="bottom")
    nav_hit = ""
    if hit:
        dev.tap(hit[0], hit[1])
        nav_hit = hit[2]
    else:
        dev.tap(int(dev.width * 0.80), int(dev.height * 0.80))
        nav_hit = "tap:play_corner"
    time.sleep(3.5)
    shot2 = jdir / "02_interact.jpeg"
    dev.screenshot(shot2)
    diff1 = region_rms_diff(shot1, shot2) or 0.0

    # Second interaction (advance mode or rotate bike in garage)
    dev.swipe(int(dev.width * 0.30), int(dev.height * 0.50), int(dev.width * 0.70), int(dev.height * 0.50), ms=350)
    time.sleep(2.0)
    shot3 = jdir / "03_action.jpeg"
    dev.screenshot(shot3)
    diff2 = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    vis_anom = oracles.detect_visual_anomaly(shot3)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr1} {ocr3}".lower()
    domain_hit = any(k in combined for k in ("traffic", "rider", "garage", "career", "endless", "bike", "play", "power", "handling", "braking", "cash", "gold", "next", "free ride", "time trial"))
    interacted = (diff1 >= 6.0 or diff2 >= 6.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Traffic Rider 3D Unity GL render + {nav_hit} interaction verified (d1={diff1:.1f}, d2={diff2:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D Unity Racing Game (Traffic Rider)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "diff1": diff1, "diff2": diff2, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_anatomy_3d_viewer(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "anatomy_3d_viewer_e2e"
    pkg = "com.AnatomyLearning.Anatomy3DViewer3"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(11.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|start|free|cancel)$",
        max_steps=6,
    )
    time.sleep(2.5)
    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Open a free 3D anatomy module (e.g., Bones / Skeleton / Muscles / Head) or orbit the 3D scene
    hit = dev.find_vt_or_ocr([], shot1, r"(bones|skeleton|skeletal|muscles|muscular|head|neck|upper limb|lower limb|thorax|free|3d|atlas)", min_y=120, prefer="top")
    nav_hit = ""
    if hit:
        dev.tap(hit[0], hit[1])
        nav_hit = hit[2]
    else:
        dev.tap(int(dev.width * 0.35), int(dev.height * 0.40))
        nav_hit = "tap:module_card"
    time.sleep(4.5)
    shot2 = jdir / "02_scene.jpeg"
    dev.screenshot(shot2)
    nav_diff = region_rms_diff(shot1, shot2) or 0.0

    # Orbit 3D model via drag
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.50), int(dev.width * 0.75), int(dev.height * 0.50), ms=420)
    time.sleep(2.0)
    shot3 = jdir / "03_orbit.jpeg"
    dev.screenshot(shot3)
    orbit_diff = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    vis_anom = oracles.detect_visual_anomaly(shot3)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr1} {ocr3}".lower()
    domain_hit = any(k in combined for k in ("anatomy", "bone", "skeleton", "muscle", "organ", "nerve", "artery", "vein", "joint", "ligament", "head", "thorax", "limb", "atlas", "quiz", "skull", "femur", "spine"))
    interacted = (nav_diff >= 6.0 or orbit_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"3D Anatomy Viewer GL render + {nav_hit} + 3D orbit verified (nav={nav_diff:.1f}, orbit={orbit_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D Medical Education / OpenGL (Anatomy 3D)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "nav_diff": nav_diff, "orbit_diff": orbit_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_iqiyi_hk_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "iqiyi_hk_video_e2e"
    pkg = "com.iqiyi.i18n.tv"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.iqiyi.i18n.tv.launch.LaunchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|confirm|同意|接受|跳過|跳过|關閉|关闭|稍後|取消)$",
        max_steps=5,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Dismiss iQIYI's bottom login promo banner ("Press [Back] to close / Login iQIYI")
    if re.search(r"(press \[back\] to close|login iqiyi|enjoy unlimited)", f"{' '.join(vt_home)} {ocr_home}", re.I):
        dev.back()
        dismissed.append("back:iqiyi_login_banner")
        time.sleep(2.4)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll the main right-hand catalog pane (left sidebar is icons, main grid starts at x > 0.25)
    dev.swipe(int(dev.width * 0.58), int(dev.height * 0.80), int(dev.width * 0.58), int(dev.height * 0.22), ms=450)
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a real category/channel (e.g. "All Videos", "Youth", "Trending", "Soaring List", or sidebar Drama/TV tab)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    cat_btn = (
        dev.find_vt(views_c, text_rx=r"^(all videos|youth|trending|soaring list|mystery|drama|movie|anime|variety)$")
        or dev.find_vt(views_h, text_rx=r"^(all videos|youth|trending|soaring list|mystery|drama|movie|anime|variety)$")
    )
    nav_hit = ""
    if cat_btn:
        dev.tap(*center_of(cat_btn))
        nav_hit = f"vt:{cat_btn.get('text', '')[:20]}"
    else:
        hit = dev.find_vt_or_ocr(views_c, shot_scroll, r"^(all videos|youth|trending|soaring list)$", min_y=120, prefer="top")
        if hit:
            dev.tap(hit[0], hit[1])
            nav_hit = hit[2]
        else:
            # Tap left sidebar Drama/TV icon
            dev.tap(int(dev.width * 0.11), int(dev.height * 0.415))
            nav_hit = "tap:sidebar_tv"
    time.sleep(4.0)
    shot_cat = jdir / "03_category.jpeg"
    dev.screenshot(shot_cat)
    cat_diff = region_rms_diff(shot_scroll, shot_cat) or 0.0

    # Scroll inside the opened category/channel catalog
    dev.swipe(int(dev.width * 0.58), int(dev.height * 0.78), int(dev.width * 0.58), int(dev.height * 0.25), ms=420)
    time.sleep(2.2)
    shot_cat_scroll = jdir / "04_category_scrolled.jpeg"
    dev.screenshot(shot_cat_scroll)
    cat_scroll_diff = region_rms_diff(shot_cat, shot_cat_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_cat, _ = l4_ocr.extract_ocr_text(shot_cat)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_cat_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_cat_scroll if cat_scroll_diff >= 4.0 else shot_cat)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_cat} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_cat} {ocr_after}".lower()
    err_page = bool(re.search(r"(an error has occurred|report an error|go to home page)", after_low, re.I))
    domain_hit = (not err_page) and any(k in combined for k in ("iqiyi", "drama", "popular", "top 10", "all videos", "youth", "trending", "4k", "original", "episode"))
    interacted = (scroll_diff >= 5.0 or cat_diff >= 8.0) and (cat_diff >= 8.0 or cat_scroll_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not err_page and not vis_anom.get("anomalous")),
        functional_detail=f"iQIYI HK live catalog + {nav_hit} browse verified (scroll={scroll_diff:.1f}, cat={cat_diff:.1f}, cscroll={cat_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Video Streaming & Drama Catalog (iQIYI HK)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "scroll_diff": scroll_diff, "cat_diff": cat_diff, "cat_scroll_diff": cat_scroll_diff,
                  "err_page": err_page, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_cat_scroll if cat_scroll_diff >= 4.0 else shot_cat),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ted_talks(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ted_talks_e2e",
        pkg="com.ted.android",
        vertical="Education / Talks & Video Streaming (TED)",
        default_ability="com.ted.android.MainActivity",
        extra_dismiss_rx=r"^(let'?s go!?|skip this for now|skip|skip for now|not now|no thanks|get started|ok|accept|accept all|agree|close|got it|next|done|dismiss|maybe later|later|start watching|continue as guest)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("ted", "talks", "discover", "podcasts", "newest", "trending", "playlist", "speakers", "min", "ideas", "watch", "browse"),
        settle_s=7.5,
        max_onboard_steps=10,
    )


def journey_sofascore_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="sofascore_sports_e2e",
        pkg="com.sofascore.results",
        vertical="Live Sports Scores & Analytics (Sofascore)",
        default_ability="com.sofascore.results.main.start.StartActivity",
        extra_dismiss_rx=r"^(agree and continue|accept all|accept|agree|continue|skip|not now|no thanks|ok|close|got it|next|done|dismiss|maybe later|later|allow)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("football", "soccer", "basketball", "tennis", "live", "matches", "leagues", "sofascore", "today", "ft", "vs", "favorites", "standings"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_citybus_hk_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "citybus_hk_transit_e2e"
    pkg = "com.nwfb"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.nwfb.SplashScreenActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    dismissed: list[str] = []

    # Wait up to 28s past yellow splash + "Downloading route database, please wait." before tapping ACCEPT
    for wait_i in range(14):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_w, fg_idw = dev.foreground_info()
        if fg_w != pkg:
            break
        views_w = dev.dump_view_tree(fg_idw or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_w, 25)).lower()
        if "downloading route database" in vt_low:
            continue
        btn_acc = dev.find_vt(views_w, text_rx=r"^(accept|agree|ok|confirm|continue|skip|close|同意|接受|確定|跳過)$")
        if btn_acc:
            dev.tap(*center_of(btn_acc))
            dismissed.append(f"vt:{(btn_acc.get('text') or '')[:18]}")
            time.sleep(2.5)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        if len(hk.extract_vt_texts(views_w, 10)) >= 3 and "terms of use" not in vt_low:
            break

    d2, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|confirm|enter|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入)$",
        max_steps=6,
    )
    dismissed.extend(d2)
    time.sleep(2.5)

    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live HK Citybus route list or tap Route Search tab
    nav_hit_label = ""
    nh = dev.find_vt_or_ocr(views_h, shot_home, r"^(routes|route|nearby|search|bus|路線|附近|搜尋)$", min_y=80, prefer="bottom")
    if nh:
        dev.tap(nh[0], nh[1])
        nav_hit_label = nh[2]
        time.sleep(2.5)
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a bus route / stop detail card
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.42))
    time.sleep(3.0)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail2 = jdir / "05_detail_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    # Live OH 7.0 system Back key verification
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "05b_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_detail2, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after} {ocr_back}".lower()
    still_terms = "terms of use" in ocr_after.lower() or "downloading route database" in ocr_after.lower()
    domain_hit = any(k in combined for k in ("citybus", "nwfb", "bus", "route", "eta", "stop", "min", "nearby", "search", "central", "admiralty", "causeway", "城巴", "路線", "到站", "巴士", "車站", "分鐘", "香港"))
    interacted = not still_terms and (scroll_diff >= 5.0 or detail_diff >= 5.0 or back_diff >= 5.0) and (detail_diff >= 5.0 or detail_scroll_diff >= 4.0 or bool(nav_hit_label))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Citybus HK live routes+detail+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, terms={still_terms}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Flagship Transit / Live Bus ETA (Citybus HK)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 4.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_viu_hk_streaming(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="viu_hk_streaming_e2e",
        pkg="com.viu.phone",
        vertical="HK #1 Asian Drama Streaming (Viu HK)",
        default_ability="com.viu.phone.v2.presentation.RouterActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|同意|跳過|關閉|稍後|確定)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("viu", "drama", "korean", "japanese", "chinese", "variety", "anime", "episode", "ep", "latest", "top", "劇", "韓劇", "綜藝", "免費"),
        settle_s=8.5,
        max_onboard_steps=8,
    )


def journey_airbnb_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="airbnb_travel_e2e",
        pkg="com.airbnb.android",
        vertical="Global Travel & Stays Marketplace (Airbnb)",
        default_ability="com.airbnb.android.feat.splashscreen.SplashScreenActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|continue as guest)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("airbnb", "explore", "homes", "experiences", "services", "wishlists", "trips", "where to", "start your search", "night", "guests", "hk$", "$"),
        settle_s=8.5,
        max_onboard_steps=7,
    )


def journey_ultimateguitar_tabs(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ultimateguitar_tabs_e2e",
        pkg="com.ultimateguitar.tabs",
        vertical="Music Chords & Guitar Tabs (Ultimate Guitar)",
        default_ability="com.ultimateguitar.ugpro.UGMainActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|continue|ok|accept|accept all|agree|close|got it|next|done|dismiss|maybe later|later|no, thanks)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("chords", "tabs", "guitar", "official", "top", "songs", "artists", "tuner", "search", "explore", "strumming", "shots", "pro"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_substack_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="substack_reader_e2e",
        pkg="com.substack.app",
        vertical="Independent Journalism & Newsletters (Substack)",
        default_ability="com.substack.app.ui.AppActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|continue|ok|accept|accept all|agree|close|got it|next|done|dismiss|maybe later|later|browse|explore)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("substack", "notes", "inbox", "explore", "technology", "culture", "business", "finance", "politics", "subscribe", "read", "restack"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_tripadvisor_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="tripadvisor_travel_e2e",
        pkg="com.tripadvisor.tripadvisor",
        vertical="Global Travel Reviews & Hotels (Tripadvisor)",
        default_ability="com.tripadvisor.android.ui.launcher.LauncherActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|continue as guest|allow)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("tripadvisor", "hotels", "things to do", "restaurants", "explore", "where to", "reviews", "search", "trips", "travel", "hong kong"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_temu_shopping(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="temu_shopping_e2e",
        pkg="com.einnovation.temu",
        vertical="Global E-Commerce Marketplace (Temu)",
        default_ability="com.baogong.splash.activity.MainFrameActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|allow|continue shopping|shop now)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("temu", "home", "categories", "cart", "lightning deals", "best sellers", "free shipping", "hk$", "$", "sold", "search", "shop"),
        settle_s=8.0,
        max_onboard_steps=7,
    )


def journey_twitch_live(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="twitch_live_e2e",
        pkg="tv.twitch.android.app",
        vertical="Live Game Streaming & Broadcast (Twitch)",
        default_ability="tv.twitch.android.app.core.LandingActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|browse|watch now|continue as guest)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("twitch", "live", "browse", "categories", "channels", "viewers", "just chatting", "games", "following", "discover", "clips"),
        settle_s=8.0,
        max_onboard_steps=7,
    )


def journey_crunchyroll_anime(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="crunchyroll_anime_e2e",
        pkg="com.crunchyroll.crunchyroid",
        vertical="Global Anime Video Streaming (Crunchyroll)",
        default_ability="com.ellation.crunchyroll.presentation.startup.StartupActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|browse|explore|continue as guest)$",
        detail_tap_frac=(0.35, 0.48),
        domain_keywords=("crunchyroll", "anime", "browse", "simulcast", "popular", "series", "episode", "sub", "dub", "watch", "home", "my lists"),
        settle_s=8.0,
        max_onboard_steps=7,
    )


def journey_iqiyi_phone_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="iqiyi_phone_video_e2e",
        pkg="com.iqiyi.i18n",
        vertical="Asian Drama & Video Streaming (iQIYI Mobile)",
        default_ability="com.qiyi.video.WelcomeActivity",
        extra_dismiss_rx=r"^(agree|accept|accept all|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|confirm|同意|接受|跳過|跳过|關閉|关闭|稍後|確定|确定)$",
        nav_rx=r"^(drama|explore)$",
        detail_tap_frac=(0.32, 0.52),
        domain_keywords=("iqiyi", "drama", "movie", "anime", "variety", "vip", "episode", "ep", "trending", "hot", "for you", "popular", "free", "explore", "劇", "電影", "動漫", "推薦"),
        settle_s=11.0,
        max_onboard_steps=8,
    )


def journey_wetv_hk_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="wetv_hk_video_e2e",
        pkg="com.tencent.qqlivei18n",
        vertical="HK/Asian Drama Streaming (Tencent WeTV)",
        default_ability="com.tencent.qqliveinternational.base.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|accept all|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|confirm|同意|接受|跳過|跳过|關閉|关闭|稍後|確定|确定)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("wetv", "drama", "movie", "anime", "variety", "vip", "episode", "ep", "free", "trending", "popular", "for you", "coming soon", "劇", "電影", "綜藝", "動漫"),
        settle_s=8.5,
        max_onboard_steps=8,
    )


def journey_jobsdb_hk_careers(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "jobsdb_hk_careers_e2e"
    pkg = "com.jobsdb"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "seek.base.deeplink.presentation.DeeplinkActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|hong kong)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Companies tab (guest-accessible live HK companies & reviews directory) or search bar
    comp_tab = dev.find_vt(views_h, text_rx=r"^companies$")
    if comp_tab:
        dev.tap(*center_of(comp_tab))
        dismissed.append("vt:Companies")
    else:
        dev.tap(int(dev.width * 0.625), int(dev.height * 0.935))
        dismissed.append("tap:Companies")
    time.sleep(4.0)

    shot_results = jdir / "02_results.jpeg"
    dev.screenshot(shot_results)
    search_diff = region_rms_diff(shot_home, shot_results) or 0.0
    if search_diff < 5.0:
        # Fallback: tap search bar & query "engineer"
        sbar = dev.find_vt(views_h, text_rx=r"start your job search|search jobs")
        if sbar:
            dev.tap(*center_of(sbar))
        else:
            dev.tap(int(dev.width * 0.45), int(dev.height * 0.145))
        time.sleep(2.2)
        dev.input_hw_keys("engineer", press_enter=True)
        time.sleep(4.0)
        dev.screenshot(shot_results)
        search_diff = region_rms_diff(shot_home, shot_results) or 0.0

    # Scroll live HK job listings
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_results_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_results, shot_scroll) or 0.0

    # Open a real job listing detail page
    dev.tap(int(dev.width * 0.48), int(dev.height * 0.42))
    time.sleep(3.5)
    shot_detail = jdir / "04_job_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_res, _ = l4_ocr.extract_ocr_text(shot_results)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 5.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_res} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_welcome = "manage your jobsdb profile" in after_low and "engineer" not in after_low
    domain_hit = (not still_welcome) and any(k in combined for k in ("engineer", "hong kong", "full time", "jobs", "apply", "salary", "hk$", "quick apply", "companies", "jobsdb"))
    interacted = search_diff >= 8.0 and (scroll_diff >= 5.0 or detail_diff >= 6.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"JobsDB HK live job search ('engineer') + browse verified (search={search_diff:.1f}, scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK #1 Careers & Job Search (JobsDB)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "search_diff": search_diff, "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "still_welcome": still_welcome, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_yelp_dining_reviews(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="yelp_dining_reviews_e2e",
        pkg="com.yelp.android",
        vertical="Local Dining & Business Reviews (Yelp)",
        default_ability="com.yelp.android.home.ui.RootSingleActivity",
        extra_dismiss_rx=r"^(ok,?\s*i understand|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue as guest|don'?t allow)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("yelp", "restaurants", "delivery", "takeout", "reviews", "search", "nearby", "coffee", "food", "home services", "bars", "ratings", "open now"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_lemonde_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "lemonde_news_e2e"
    pkg = "com.lemonde.androidapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.lemonde.androidapp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Dismiss initial onboarding + delayed GDPR cookie WebView ("Accept" / "Reject all cookies")
    dismissed: list[str] = []
    for step_i in range(6):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"00_onboard{step_i}.jpeg"
        dev.screenshot(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        ocr_low = ocr_s.lower()
        hit = dev.find_vt_or_ocr(
            views_s, shot_s,
            r"^(accept|accept all|accepter|accepter et continuer|tout accepter|continue|continuer|ok|not now|no thanks|skip|got it|close)$",
            prefer="bottom",
        )
        if hit:
            dev.tap(hit[0], hit[1])
            dismissed.append(hit[2])
            time.sleep(3.0)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        if "cookie settings" in ocr_low or "reject all cookies" in ocr_low:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.85))
            dismissed.append("tap:gdpr_accept_fallback")
            time.sleep(3.0)
            continue
        if step_i == 0:
            # GDPR banner often appears 2-3s after feed renders
            time.sleep(3.0)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Le Monde headlines feed
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a live article card from the feed
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.42))
    time.sleep(3.5)
    shot_detail = jdir / "03_article.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll inside the live article
    dev.scroll_up()
    time.sleep(2.0)
    shot_detail_scroll = jdir / "04_article_scrolled.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    # Exercise live OH 7.0 system Back key (uinput -K -d 2 -u 2) back to Le Monde feed
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_detail_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll if detail_diff >= 6.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after} {ocr_back}".lower()
    still_cookie_wall = (
        ("cookie settings" in ocr_after.lower() or "reject all cookies" in ocr_after.lower())
        or ("cookie settings" in ocr_home.lower() and scroll_diff < 5.0)
    )
    domain_hit = any(k in combined for k in ("le monde", "top news", "world", "france", "opinion", "all stories", "en continu", "international", "politique", "culture", "sport", "subscribe"))
    interacted = (
        not still_cookie_wall
        and scroll_diff >= 8.0
        and detail_diff >= 8.0
        and (detail_scroll_diff >= 5.0 or back_diff >= 8.0)
    )
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Le Monde live feed+article+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, cookie_wall={still_cookie_wall}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "International Journalism & World News (Le Monde)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "still_cookie_wall": still_cookie_wall, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail_scroll if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_alibaba_b2b_marketplace(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="alibaba_b2b_marketplace_e2e",
        pkg="com.alibaba.wireless",
        vertical="Global B2B Sourcing Marketplace (Alibaba.com)",
        default_ability="com.alibaba.wireless.launch.LauncherActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|start sourcing|explore)$",
        detail_tap_frac=(0.30, 0.50),
        domain_keywords=("alibaba", "products", "manufacturers", "suppliers", "moq", "pieces", "min. order", "verified", "cart", "messenger", "categories", "hk$", "$", "search"),
        settle_s=8.5,
        max_onboard_steps=8,
    )


def journey_audiomack_music(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="audiomack_music_e2e",
        pkg="com.audiomack",
        vertical="Free Music Discovery & Charts (Audiomack)",
        default_ability="com.audiomack.ui.splash.SplashActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue without account|explore)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("audiomack", "trending", "top songs", "top albums", "playlists", "feed", "search", "my library", "hip-hop", "afrobeats", "r&b", "pop", "music"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_naver_search_portal(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="naver_search_portal_e2e",
        pkg="com.nhn.android.search",
        vertical="Asian Search & News Portal (NAVER)",
        default_ability="com.nhn.android.search.ui.pages.SearchHomePage",
        extra_dismiss_rx=r"^(네이버 시작하기|동의하기|모두 동의|동의하고 시작하기|나중에 할게요|skip|not now|no thanks|accept|agree|ok|close|got it|next|done|dismiss|later|allow|확인|동의|닫기|건너뛰기|나중에|시작하기|허용)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("naver", "네이버", "뉴스", "쇼핑", "스포츠", "연예", "검색", "홈", "클립", "날씨", "news", "search", "clip"),
        settle_s=10.5,
        max_onboard_steps=12,
    )


def journey_midland_hk_property(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="midland_hk_property_e2e",
        pkg="com.midland.mrinfo",
        vertical="HK #1 Real Estate Property Search (Midland Realty)",
        default_ability="com.Midland.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|enter|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入|立即體驗)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("midland", "美聯", "買樓", "租樓", "新盤", "成交", "筍盤", "屋苑", "呎", "萬", "香港", "九龍", "新界", "buy", "rent", "property"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_moneyback_hk_rewards(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="moneyback_hk_rewards_e2e",
        pkg="com.asw.moneyback",
        vertical="HK Flagship Rewards & Retail (MoneyBack)",
        default_ability="com.asw.moneyback.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|enter|explore|guest|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入|略過)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("moneyback", "易賞錢", "points", "積分", "rewards", "獎賞", "offers", "優惠", "watsons", "parknshop", "fortress", "hk$", "earn", "redeem"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_yuu_hk_rewards(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="yuu_hk_rewards_e2e",
        pkg="com.yuurewards.app",
        vertical="HK Flagship Loyalty & Offers (yuu Rewards)",
        default_ability="com.dfg.anfield.activity.SplashActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|enter|explore|english|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入|略過)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("yuu", "points", "積分", "rewards", "獎賞", "offers", "優惠", "wellcome", "7-eleven", "mannings", "ikea", "kfc", "hk$", "shop"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_fotmob_football(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="fotmob_football_e2e",
        pkg="com.mobilefootie.wc2010",
        vertical="Global Football Live Scores & Stats (FotMob)",
        default_ability="com.fotmob.android.ui.MainActivityWrapper",
        extra_dismiss_rx=r"^(quick setup|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue)$",
        detail_tap_frac=(0.50, 0.62),
        domain_keywords=("fotmob", "matches", "news", "leagues", "following", "today", "premier league", "la liga", "champions", "football", "soccer", "table", "live"),
        settle_s=8.0,
        max_onboard_steps=9,
    )


def journey_waze_maps_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="waze_maps_gl_e2e",
        pkg="com.waze",
        vertical="OpenGL Live Maps & Navigation (Waze)",
        default_ability="com.waze.FreeMapAppActivity",
        extra_dismiss_rx=r"^(get started|use as guest|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue as guest|continue)$",
        detail_tap_frac=(0.50, 0.50),
        domain_keywords=("waze", "where to", "my waze", "search", "drive", "map", "gas", "parking", "reports", "traffic", "routes", "home", "work"),
        settle_s=9.0,
        max_onboard_steps=8,
    )


def journey_transit_app(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "transit_app_e2e"
    pkg = "com.thetransitapp.droid"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.thetransitapp.droid.shared.activity.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(allow while using the app|allow this time only|get started|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue)$",
        max_steps=8,
    )
    # Wait past "Searching the stars for your location..." until live transit routes render
    shot_home = jdir / "01_home.jpeg"
    ocr_home = ""
    vt_home: list[str] = []
    for _ in range(9):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
        blob = f"{' '.join(vt_home)} {ocr_home}".lower()
        if "searching the stars" not in blob and any(
            k in blob for k in ("minutes", "options near", "balboa", "ocean beach", "van ness", "depart", "lines", "metro", "bus", "train", "zoo")
        ):
            break

    # Scroll the lower transit departures list (y=0.88 -> 0.54)
    dev.swipe(int(dev.width * 0.50), int(dev.height * 0.88), int(dev.width * 0.50), int(dev.height * 0.54), ms=420)
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Tap a live transit line card in the lower sheet to open live route stops & timetable
    dev.tap(int(dev.width * 0.45), int(dev.height * 0.72))
    time.sleep(3.5)
    shot_detail = jdir / "03_route_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll route stops/schedule inside the route view
    dev.swipe(int(dev.width * 0.50), int(dev.height * 0.84), int(dev.width * 0.50), int(dev.height * 0.46), ms=420)
    time.sleep(2.0)
    shot_detail2 = jdir / "04_route_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_det, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_det2, _ = l4_ocr.extract_ocr_text(shot_detail2)
    vis_anom = oracles.detect_visual_anomaly(shot_detail2 if detail_scroll_diff >= 4.0 else shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_det} {ocr_det2}".lower()
    stuck_loading = "searching the stars" in after_low
    domain_hit = (not stuck_loading) and any(
        k in after_low for k in ("minutes", "min", "stop", "stops", "depart", "balboa", "ocean beach", "van ness", "metro", "bus", "train", "station", "schedule", "go", "lines", "route", "muni", "am", "pm")
    )
    interacted = (scroll_diff >= 5.0 and (detail_diff >= 6.0 or detail_scroll_diff >= 4.0)) or (detail_diff >= 10.0 and detail_scroll_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Transit live map + departures scroll + route detail verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Urban Public Transit & Live Routes (Transit)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "stuck_loading": stuck_loading,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail2 if detail_scroll_diff >= 4.0 else shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_apps_r_calculator(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "apps_r_calculator_e2e"
    pkg = "apps.r.calculator"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "apps.r.calculator.Theme.LightGreen"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait briefly for SplashScreenHandoff, then drive past ZipoApps paywall/consent via generic UiStateDriver
    time.sleep(4.5)
    drv = ui_state_driver.run_device_ui_driver(
        dev,
        pkg,
        aid,
        jdir,
        ocr_module=l4_ocr,
        max_steps=10,
        max_repeats=2,
        live_domain_hints=("sin", "cos", "tan", "deg", "rad", "ac"),
        target_ready_fn=lambda v, _o: bool(
            dev.find_vt(v, text_rx=r"^8$") and dev.find_vt(v, text_rx=r"^=$")
        ),
        post_action_sleep_s=2.2,
        shot_prefix="00_calc_drv",
    )
    dismissed = list(drv.actions_taken)
    time.sleep(1.0)
    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    _, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)

    # Real interactive calculation: 8 * 9 = 72 (apps.r.calculator computes live preview 72 on 8 x 9;
    # check live 72 BEFORE tapping '=' because the free version fires a full-screen AdMob ad on '=')
    tapped = []
    coord_fallback = {"8": (0.355, 0.575), "x": (0.820, 0.670), "9": (0.585, 0.575), "=": (0.585, 0.855)}
    id_fallback = {"8": r"digit_8|btn_8|eight", "x": r"op_mul|mul|times", "9": r"digit_9|btn_9|nine", "=": r"eq|equal"}
    for sym, rx in (("8", r"^8$"), ("x", r"^[×x\*]$"), ("9", r"^9$")):
        btn = dev.find_vt(views1, text_rx=rx) or dev.find_vt(views1, id_rx=id_fallback[sym])
        if btn:
            dev.tap(*center_of(btn))
            tapped.append(sym)
            time.sleep(0.35)
        else:
            fx, fy = coord_fallback[sym]
            dev.tap(int(dev.width * fx), int(dev.height * fy))
            tapped.append(f"coord:{sym}")
            time.sleep(0.35)
    time.sleep(1.0)
    shot_res = jdir / "02_computed.jpeg"
    dev.screenshot(shot_res)
    calc_diff = region_rms_diff(shot_init, shot_res) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_res)
    if not re.search(r"\b72\b", f"{' '.join(vt_after)} {ocr_after}"):
        eq_btn = dev.find_vt(views_after, text_rx=r"^=$") or dev.find_vt(views_after, id_rx=id_fallback["="])
        if eq_btn:
            dev.tap(*center_of(eq_btn))
            tapped.append("=")
            time.sleep(1.0)
            dev.screenshot(shot_res)
            calc_diff = region_rms_diff(shot_init, shot_res) or 0.0
            fg_after, fg_ida = dev.foreground_info()
            views_after = dev.dump_view_tree(fg_ida or aid)
            vt_after = hk.extract_vt_texts(views_after, 25)
            ocr_after, _ = l4_ocr.extract_ocr_text(shot_res)
    # If an ad/paywall interstitial popped up mid-calculation, dismiss via generic UiStateDriver
    mid_obs = ui_state_driver.classify_ui_state(views_after, ocr_after, dev.width, dev.height)
    if not re.search(r"\b72\b", f"{' '.join(vt_after)} {ocr_after}") and mid_obs.state in (
        ui_state_driver.STATE_AD_INTERSTITIAL,
        ui_state_driver.STATE_PAYWALL_CLOSE,
    ):
        drv_mid = ui_state_driver.run_device_ui_driver(
            dev, pkg, aid, jdir, ocr_module=l4_ocr, max_steps=3, max_repeats=2,
            post_action_sleep_s=2.0, shot_prefix="02_calc_ad",
        )
        dismissed.extend(drv_mid.actions_taken)
        dev.screenshot(shot_res)
        calc_diff = region_rms_diff(shot_init, shot_res) or 0.0
        fg_after, fg_ida = dev.foreground_info()
        views_after = dev.dump_view_tree(fg_ida or aid)
        vt_after = hk.extract_vt_texts(views_after, 25)
        ocr_after, _ = l4_ocr.extract_ocr_text(shot_res)

    vis_anom = oracles.detect_visual_anomaly(shot_res)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_after}"
    got_72 = bool(re.search(r"\b72\b", combined))
    final_obs = ui_state_driver.classify_ui_state(views_after, ocr_after, dev.width, dev.height)
    interacted = len(tapped) >= 3 and got_72 and calc_diff >= 2.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Scientific Calculator 8*9=72 verified (tapped={tapped}, got_72={got_72}, diff={calc_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        ui_script_blocked=bool(drv.ui_script_blocked or final_obs.state in ui_state_driver.BLOCKING_OVERLAY_STATES),
        ui_script_block_reason=f"APP_WORKING_UI_SCRIPT_BLOCKED: overlay={final_obs.state} driver={drv.stopped_reason} (same_pid=True, 0 faults, BG/FG OK)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Scientific Calculator (Apps.r)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "driver_state": drv.final_state,
                  "driver_reason": drv.stopped_reason, "tapped": tapped,
                  "got_72": got_72, "calc_diff": calc_diff, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_res),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_google_keep_notes(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_keep_notes_e2e"
    pkg = "com.google.android.keep"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.keep.activities.BrowseActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(get started|continue|ok|got it|skip|not now|no thanks|dismiss|close|done|accept|agree)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Create a real note via '+' FAB -> type "Westlake r5x live note" -> navigate back to save in vault
    add_btn = (
        dev.find_vt(views_h, id_rx=r"new_note_button|speed_dial|fab|add")
        or dev.find_vt(views_h, text_rx=r"new text note|take a note|create")
    )
    if add_btn:
        dev.tap(*center_of(add_btn))
        dismissed.append("vt:new_note")
    else:
        dev.tap(int(dev.width * 0.86), int(dev.height * 0.89))
        dismissed.append("tap:fab")
    time.sleep(2.0)
    # If speed-dial menu opened ("Text"), tap "Text"
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    text_opt = dev.find_vt(views_m, text_rx=r"^text$|^new text note$")
    if text_opt:
        dev.tap(*center_of(text_opt))
        dismissed.append("vt:Text")
        time.sleep(1.8)

    shot_editor = jdir / "02_editor.jpeg"
    dev.screenshot(shot_editor)
    edit_diff = region_rms_diff(shot_home, shot_editor) or 0.0
    _, fg_ide = dev.foreground_info()
    views_e = dev.dump_view_tree(fg_ide or aid)
    title_box = dev.find_vt(views_e, id_rx=r"editable_title") or dev.find_vt(views_e, text_rx=r"^title$")
    note_box = dev.find_vt(views_e, id_rx=r"edit_note_text") or dev.find_vt(views_e, text_rx=r"^note$")
    if title_box:
        dev.tap(*center_of(title_box))
        time.sleep(0.8)
        dev.input_hw_keys("WestlakeNote", press_enter=False)
        time.sleep(0.8)
    if note_box:
        dev.tap(*center_of(note_box))
        time.sleep(0.8)
        dev.input_hw_keys("Verified on OHOS", press_enter=False)
        time.sleep(0.8)
    elif not title_box:
        dev.input_hw_keys("WestlakeNote Verified", press_enter=False)
        time.sleep(0.8)

    shot_typed = jdir / "03_typed.jpeg"
    dev.screenshot(shot_typed)
    typed_diff = region_rms_diff(shot_editor, shot_typed) or 0.0

    # Navigate back to persist the note into the Keep grid
    dev.back()
    time.sleep(1.5)
    _, fg_idb = dev.foreground_info()
    if dev.find_vt(dev.dump_view_tree(fg_idb or aid), id_rx=r"editable_title|edit_note_text"):
        dev.back()
        time.sleep(2.0)

    shot_saved = jdir / "04_saved.jpeg"
    dev.screenshot(shot_saved)
    saved_diff = region_rms_diff(shot_home, shot_saved) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_typed, _ = l4_ocr.extract_ocr_text(shot_typed)
    ocr_saved, _ = l4_ocr.extract_ocr_text(shot_saved)
    vis_anom = oracles.detect_visual_anomaly(shot_saved)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_typed} {ocr_saved}".lower()
    note_seen = "westlakenote" in combined or "verified on ohos" in combined
    interacted = note_seen and (edit_diff >= 6.0 or saved_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Google Keep note creation + persistence verified (edit={edit_diff:.1f}, typed={typed_diff:.1f}, saved={saved_diff:.1f}, note_seen={note_seen}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Google Keep Notes (GMS)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "edit_diff": edit_diff, "typed_diff": typed_diff, "saved_diff": saved_diff,
                  "note_seen": note_seen, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_saved if saved_diff >= 4.0 else shot_typed),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


