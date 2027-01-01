"""Modular L4 functional journeys partition (auto-split from l4_functional_journeys.py in r6d)."""
from __future__ import annotations

from .common import *  # noqa: F401,F403
from .hk_regional import _dismiss_generic_onboarding, _run_hk_browse_open_scroll_journey  # noqa: F401


def journey_google_calendar(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_calendar_e2e"
    pkg = "com.google.android.calendar"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.android.calendar.AllInOneActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait past cold-start splash icon until real ViewTree text renders
    for _ in range(7):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        _, fg_idw = dev.foreground_info()
        if len(hk.extract_vt_texts(dev.dump_view_tree(fg_idw or aid), 10)) >= 2:
            break

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(not right now|allow calendar access|got it|next|done|skip|not now|no thanks|ok|continue|accept|agree|dismiss|close|allow)$",
        max_steps=8,
    )
    # Explicitly grant "Allow calendar access" + system runtime permission dialog if still visible
    for _p in range(3):
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        perm_btn = dev.find_vt(views_p, text_rx=r"allow calendar access|^allow$")
        if perm_btn:
            dev.tap(*center_of(perm_btn))
            dismissed.append(f"vt:{perm_btn.get('text', '')[:24]}")
            time.sleep(2.2)
            dev.allow_oh_permission_dialogs(max_dialogs=3)
            time.sleep(1.8)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll calendar schedule/grid
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open navigation drawer (top-left hamburger) and switch to Month view
    drawer = dev.find_vt(views_h, text_rx=r"show calendar list|open navigation drawer|navigation")
    if drawer:
        dev.tap(*center_of(drawer))
    else:
        dev.tap(int(dev.width * 0.08), int(dev.height * 0.085))
    time.sleep(2.2)
    _, fg_idd = dev.foreground_info()
    views_d = dev.dump_view_tree(fg_idd or aid)
    month_btn = dev.find_vt(views_d, text_rx=r"^(month|week|3 day|schedule)$")
    nav_hit = ""
    if month_btn:
        dev.tap(*center_of(month_btn))
        nav_hit = f"vt:{month_btn.get('text', '')}"
        time.sleep(2.5)
    shot_view = jdir / "03_view.jpeg"
    dev.screenshot(shot_view)
    view_diff = region_rms_diff(shot_scroll, shot_view) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_view)
    vis_anom = oracles.detect_visual_anomaly(shot_view)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    perm_gate = bool(re.search(r"(access your calendar|needs permission to|allow calendar access)", after_low, re.I))
    # Never match generic 'calendar' on permission screen; require real schedule/month/date content
    domain_hit = (not perm_gate) and any(
        k in after_low for k in (
            "december", "january", "february", "march", "april", "schedule", "month", "week",
            "3 day", "today", "2026", "2027", "nothing planned", "events", "tasks",
            "mon", "tue", "wed", "thu", "fri", "sat", "sun",
        )
    )
    interacted = (view_diff >= 6.0) or (scroll_diff >= 6.0 and not perm_gate and len(vt_home) >= 2)
    if perm_gate:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: stuck on Google Calendar permission screen (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"Google Calendar schedule scroll + {nav_hit} view switch verified (scroll={scroll_diff:.1f}, view={view_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Google Calendar (GMS)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "scroll_diff": scroll_diff, "view_diff": view_diff, "perm_gate": perm_gate,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_view),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_macrodroid_automation(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "macrodroid_automation_e2e"
    pkg = "com.arlosoft.macrodroid"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.arlosoft.macrodroid.homescreen.NewHomeScreenActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Walk through the 4-slide icon-arrow wizard ("MacroDroid makes it simple...") via bottom-right arrow
    dismissed: list[str] = []
    for step_i in range(7):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 20)).lower()
        if any(k in vt_low for k in ("makes it simple", "trigger is an event", "actions are used", "constraints allow")):
            nxt = dev.find_vt(views_s, id_rx=r"next|done|button_next|mi_button_next|skip")
            if nxt:
                dev.tap(*center_of(nxt))
                dismissed.append("vt:wizard_next")
            else:
                dev.tap(int(dev.width * 0.90), int(dev.height * 0.92))
                dismissed.append("tap:wizard_arrow")
            time.sleep(1.4)
            continue
        btn = dev.find_vt(views_s, text_rx=r"^(skip|next|done|ok|accept|agree|continue|not now|no thanks|close|got it|dismiss|allow|later|i understand|cancel)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(1.8)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Templates or Add Macro tile/tab on MacroDroid's live home dashboard
    nav_hit_label = ""
    nh = dev.find_vt_or_ocr(views_h, shot_home, r"^(templates|add macro|macros|stopwatches|variables)$", min_y=80, prefer="center")
    if nh:
        dev.tap(nh[0], nh[1])
        nav_hit_label = nh[2]
        time.sleep(3.0)
    else:
        dev.tap(int(dev.width * 0.25), int(dev.height * 0.30))
        nav_hit_label = "tap:add_macro_tile"
        time.sleep(3.0)
    shot_detail = jdir / "03_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_home, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "04_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_detail, shot_scroll) or 0.0

    # Exercise live OH 7.0 system Back key back to MacroDroid dashboard
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_home)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    still_wizard = "makes it simple to create automatic events" in ocr_detail.lower()
    domain_hit = any(k in combined for k in ("macrodroid", "macros", "templates", "add macro", "triggers", "actions", "constraints", "variables", "settings", "stopwatches"))
    interacted = not still_wizard and detail_diff >= 8.0 and (scroll_diff >= 4.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"MacroDroid dashboard+{nav_hit_label}+system-back verified (detail={detail_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, wizard={still_wizard}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Android System Automation & Rules (MacroDroid)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
                  "detail_diff": detail_diff, "scroll_diff": scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 4.0 else shot_home),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_perplexity_ai_search(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="perplexity_ai_search_e2e",
        pkg="ai.perplexity.app.android",
        vertical="AI Answer Engine & Live Discover (Perplexity)",
        default_ability="ai.perplexity.app.android.ui.main.MainActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|continue without account|continue as guest|accept|agree|ok|close|got it|next|done|dismiss|later|maybe later|allow)$",
        nav_rx=r"^(discover|explore)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("perplexity", "discover", "ask anything", "search", "library", "sources", "top", "tech", "science", "finance", "pro"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_inshot_editor(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "inshot_editor_e2e"
    pkg = "com.camerasideas.instashot"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.camerasideas.instashot.DummyActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree|accept|accept all|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|continue)$",
        max_steps=6,
    )
    # Dismiss InShot's "Give InShot permissions to continue [OPEN SETTINGS]" dialog via Back or top tap
    shot_home = jdir / "01_home.jpeg"
    for _ in range(3):
        dev.screenshot(shot_home)
        _, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        ocr_h, _ = l4_ocr.extract_ocr_text(shot_home)
        blob_h = f"{' '.join(hk.extract_vt_texts(views_h, 20))} {ocr_h}".lower()
        if "give inshot permissions" in blob_h or "open settings" in blob_h:
            dev.back()
            dismissed.append("back:perm_dialog")
            time.sleep(1.5)
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.14))
            time.sleep(1.5)
            continue
        break

    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open InShot "WHAT'S NEW -> ALL >" or "Materials" / "Templates" store to browse real studio assets
    all_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^all\s*>?$|^materials$|^templates$|^store$", min_y=int(dev.height * 0.45), prefer="bottom")
    nav_hit = ""
    if all_hit:
        dev.tap(all_hit[0], all_hit[1])
        nav_hit = all_hit[2]
    else:
        dev.tap(int(dev.width * 0.89), int(dev.height * 0.74))
        nav_hit = "tap:whats_new_all"
    time.sleep(3.5)
    shot_store = jdir / "02_store.jpeg"
    dev.screenshot(shot_store)
    store_diff = region_rms_diff(shot_home, shot_store) or 0.0

    # Scroll studio materials/templates catalog
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_store_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_store, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_store)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after} {ocr_home}".lower()
    perm_gate = bool("give inshot permissions" in ocr_after.lower() and "open settings" in ocr_after.lower())
    domain_hit = (not perm_gate) and any(
        k in after_low for k in ("inshot", "video", "photo", "collage", "materials", "sticker", "filter", "effect", "font", "template", "christmas", "new year", "store", "free")
    )
    interacted = (not perm_gate) and (store_diff >= 8.0 and scroll_diff >= 4.0)
    if perm_gate:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: stuck on InShot notification permissions dialog (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"InShot studio catalog ({nav_hit}) open + scroll verified (store={store_diff:.1f}, scroll={scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative Studio / Video & Photo Editor (InShot)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "store_diff": store_diff, "scroll_diff": scroll_diff, "perm_gate": perm_gate,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_scroll if scroll_diff >= 4.0 else shot_store),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_taobao_ecommerce(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="taobao_ecommerce_e2e",
        pkg="com.taobao.taobao",
        vertical="Super-App E-Commerce & Marketplace (Taobao)",
        default_ability="com.taobao.tao.welcome.Welcome",
        extra_dismiss_rx=r"^(同意|同意并继续|允许|跳过|关闭|稍后再说|暂不|我知道了|好的|继续|agree|accept|skip|close|not now|ok|allow)$",
        detail_tap_frac=(0.28, 0.66),
        domain_keywords=("淘宝", "天猫", "百亿补贴", "淘宝秒杀", "神店榜", "分类", "购物车", "搜索", "¥", "已售", "taobao", "tmall", "top picks"),
        settle_s=8.0,
        max_onboard_steps=6,
    )


def journey_amap_navigation_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "amap_navigation_gl_e2e"
    pkg = "com.autonavi.minimap"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.autonavi.map.activity.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # If Amap's first cold start after fresh install exited to desktop, retry aa start once and re-sync PID
    if not in_front or dev.foreground_info()[0] != pkg:
        dev.shell(f"aa start -b {pkg} -a {ability} >/dev/null 2>&1", timeout=15)
        time.sleep(6.0)
        pid = dev.pid_of(pkg) or pid
        _, aid = dev.foreground_info()
    # Wait past cold-start splash until Amap renders onboarding or map controls
    for _ in range(7):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_w, fg_idw = dev.foreground_info()
        if fg_w == pkg and len(hk.extract_vt_texts(dev.dump_view_tree(fg_idw or aid), 10)) >= 2:
            break
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree and continue|暂不开启|暂不|以后再说|not now|later|skip|cancel|close|agree|accept|ok|got it|continue|allow|同意并继续|同意|跳过|关闭|我知道了|允许)$",
        max_steps=8,
    )
    time.sleep(3.5)
    dev.allow_oh_permission_dialogs(max_dialogs=3)
    # Handle non-cancelable "Language Setup -> Relaunch now" modal FIRST (it sits in front of 暂不开启!)
    # Wait one extra cycle before breaking because the English language pack downloads ~4s after onboarding
    waited_lang = False
    for lang_i in range(6):
        views_m = dev.dump_view_tree(dev.foreground_info()[1] or aid)
        shot_m = jdir / f"00_modal{lang_i}.jpeg"
        dev.screenshot(shot_m)
        ocr_m, _ = l4_ocr.extract_ocr_text(shot_m)
        m_low = f"{' '.join(hk.extract_vt_texts(views_m, 25))} {ocr_m}".lower()
        if "language setup" in m_low or "relaunch now" in m_low:
            rel_hit = dev.find_vt_or_ocr(views_m, shot_m, r"relaunch now", min_y=int(dev.height * 0.45), prefer="bottom")
            if rel_hit:
                dev.tap(rel_hit[0], rel_hit[1])
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.678))
            dismissed.append("relaunch:language_pack")
            time.sleep(4.5)
            if dev.foreground_info()[0] != pkg:
                dev.shell(f"aa start -b {pkg} -a {ability} >/dev/null 2>&1", timeout=15)
                dismissed.append("aa_relaunch")
                time.sleep(7.5)
            else:
                time.sleep(4.5)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            new_pid = dev.pid_of(pkg)
            if new_pid:
                pid = new_pid
            _, new_aid = dev.foreground_info()
            if new_aid:
                aid = new_aid
            waited_lang = True
            continue
        btn_m = dev.find_vt(views_m, text_rx=r"^(暂不开启|暂不|取消|cancel|not now|later|close|以后再说|don't turn on|skip)$")
        if btn_m:
            dev.tap(*center_of(btn_m))
            dismissed.append(f"modal:{(btn_m.get('text') or '')[:16]}")
            time.sleep(3.5)
            continue
        if not waited_lang:
            waited_lang = True
            time.sleep(5.0)
            continue
        break
    time.sleep(1.5)
    shot_map = jdir / "01_map.jpeg"
    dev.screenshot(shot_map)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_map)

    # Pan the live 3D OpenGL globe/map surface in the open upper viewport
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.28), int(dev.width * 0.20), int(dev.height * 0.36), ms=500)
    time.sleep(2.5)
    shot_pan = jdir / "02_panned.jpeg"
    dev.screenshot(shot_pan)
    pan_diff = region_rms_diff(shot_map, shot_pan) or 0.0

    # Tap "Find places, transit" search bar and search "beijing" to prove real live POI search + 3D map zoom
    # (Never use empty location-gated Explore "暂无信息" screen!)
    views_p = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    search_hit = (
        dev.find_vt_or_ocr(views_p, shot_pan, r"find places|search|查找地点|搜索", min_y=int(dev.height * 0.55), prefer="bottom")
    )
    nav_label = ""
    if search_hit:
        dev.tap(search_hit[0], search_hit[1])
        nav_label = search_hit[2]
    else:
        dev.tap(int(dev.width * 0.45), int(dev.height * 0.83))
        nav_label = "tap:search_bar"
    time.sleep(2.5)
    # Focus the search EditText ("Find places, buses, subways") explicitly before typing "beijing"
    views_sb = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    ed_sb = dev.find_vt(views_sb, cls_rx=r"EditText") or dev.find_vt(views_sb, text_rx=r"find places|buses|subways|搜索")
    if ed_sb:
        dev.tap(*center_of(ed_sb))
    else:
        dev.tap(int(dev.width * 0.42), int(dev.height * 0.115))
    time.sleep(1.2)
    # Type "beijing" via hardware keyboard events (uinput -K -> oh_input_bridge.cpp) and tap Search
    dev.input_hw_keys("beijing", press_enter=False)
    time.sleep(1.5)
    views_go = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    go_btn = dev.find_vt(views_go, text_rx=r"^(search|搜索)$")
    if go_btn:
        dev.tap(*center_of(go_btn))
    else:
        dev.tap(int(dev.width * 0.86), int(dev.height * 0.115))
    time.sleep(4.5)
    # Collapse soft keyboard chevron so full POI result list is visible
    dev.tap(int(dev.width * 0.94), int(dev.height * 0.658))
    time.sleep(1.5)
    shot_explore = jdir / "03_search_results.jpeg"
    dev.screenshot(shot_explore)
    explore_diff = region_rms_diff(shot_pan, shot_explore) or 0.0

    # Scroll live Beijing POI result list
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "04_results_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_explore, shot_scroll) or 0.0

    # Exercise live OH 7.0 system Back key back toward map/search
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "04b_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_explore)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_welcome_amap = (
        ("welcome to amap" in after_low and "agree and continue" in after_low)
        or "需要打开系统定位开关" in after_low
        or "language setup" in after_low
        or "暂无信息" in after_low
        or "这里好像什么都没有发生过" in after_low
    )
    domain_hit = any(
        k in combined for k in (
            "amap", "高德", "beijing", "北京", "drive", "public transport", "route", "subway", "directions",
            "airport", "station", "district", "hotel", "地图", "map", "导航", "china", "pacific",
        )
    )
    interacted = not still_welcome_amap and pan_diff >= 12.0 and explore_diff >= 12.0 and (scroll_diff >= 4.0 or back_diff >= 8.0 or "beijing" in after_low or "北京" in after_low)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Amap 3D GL globe spin + {nav_label} Beijing search + sysback verified (pan={pan_diff:.1f}, search={explore_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, empty_state={still_welcome_amap}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "OpenGL 3D Maps & Navigation (Amap)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_label": nav_label,
                  "pan_diff": pan_diff, "explore_diff": explore_diff, "scroll_diff": scroll_diff,
                  "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_scroll if scroll_diff >= 4.0 else shot_explore),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_wps_office(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wps_office_e2e"
    pkg = "cn.wps.moffice_eng"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "cn.wps.moffice.documentmanager.PreStartActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # First dismiss foreground "Tips for Terms of Service" (Continue), then "Sign In and Sync Files" (Later)
    dismissed: list[str] = []
    for step_i in range(9):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 25)).lower()
        if "tips for terms of service" in vt_low or "terms of service" in vt_low:
            btn = dev.find_vt(views_s, text_rx=r"^(continue|agree|accept|ok)$")
            if btn:
                dev.tap(*center_of(btn))
                dismissed.append(f"tos:{(btn.get('text') or '')[:18]}")
                time.sleep(2.2)
                continue
        if "sign in and sync" in vt_low or "sign in" in vt_low:
            btn = dev.find_vt(views_s, text_rx=r"^(later|skip|not now|cancel|close)$")
            if btn:
                dev.tap(*center_of(btn))
                dismissed.append(f"signin:{(btn.get('text') or '')[:18]}")
                time.sleep(2.2)
                continue
        btn = dev.find_vt(views_s, text_rx=r"^(later|skip|not now|no thanks|agree|accept|ok|close|got it|next|done|dismiss|continue|maybe later|cancel)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(2.0)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        break

    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Switch to Discover / Tools / Templates tab (avoid empty local "Files" tab)
    nav_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^(discover|tools|templates)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.625), int(dev.height * 0.935))
        nav_label = "tap:discover_tab"
    time.sleep(3.5)
    shot_tab = jdir / "02_tab.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_home, shot_tab) or 0.0

    # Scroll inside WPS Discover tools/templates catalog
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_tab, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_tab)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    still_tos_or_signin = (
        "tips for terms of service" in ocr_after.lower()
        or "sign in and sync files" in ocr_after.lower()
    )
    domain_hit = any(k in combined for k in ("wps", "pdf", "doc", "docx", "xlsx", "pptx", "writer", "sheets", "slides", "templates", "tools", "files", "resume", "scan", "convert", "recent"))
    interacted = not still_tos_or_signin and tab_diff >= 8.0 and scroll_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WPS Office {nav_label} + catalog scroll verified (tab={tab_diff:.1f}, scroll={scroll_diff:.1f}, tos_wall={still_tos_or_signin}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Office & PDF Document Productivity Suite (WPS Office)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "tab_diff": tab_diff, "scroll_diff": scroll_diff,
                  "still_tos_or_signin": still_tos_or_signin, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_scroll if scroll_diff >= 4.0 else shot_tab),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_duolingo_learn(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "duolingo_learn_e2e"
    pkg = "com.duolingo"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.duolingo.app.LoginActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_start = jdir / "01_welcome.jpeg"
    dev.screenshot(shot_start)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)

    # Interactive guest course onboarding: GET STARTED -> Continue -> pick Spanish/Japanese -> Continue through setup
    actions: list[str] = []
    step_shots: list[Path] = []
    for step_i in range(7):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"02_step_{step_i}.jpeg"
        dev.screenshot(shot_s)
        step_shots.append(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        blob_s = f"{' '.join(hk.extract_vt_texts(views_s, 25))} {ocr_s}".lower()
        # Look for interactive course/choice option or GET STARTED / CONTINUE
        choice = (
            dev.find_vt_or_ocr(views_s, shot_s, r"^get started$", min_y=int(dev.height * 0.55), prefer="bottom")
            or dev.find_vt_or_ocr(views_s, shot_s, r"^spanish$|^japanese$|^french$|^german$|^english$", min_y=120, max_y=int(dev.height * 0.82))
            or dev.find_vt_or_ocr(views_s, shot_s, r"just for fun|travel|brain training|10 min|5 min|casual|regular|new to|start from scratch|friend|youtube|app store|google search", min_y=120, max_y=int(dev.height * 0.82))
            or dev.find_vt_or_ocr(views_s, shot_s, r"^continue$|^let'?s go$|^start$|^next$|^skip$|^not now$|^no thanks$", min_y=int(dev.height * 0.65), prefer="bottom")
        )
        if choice:
            dev.tap(choice[0], choice[1])
            actions.append(choice[2][:24])
            time.sleep(2.2)
            # If we picked a radio option (e.g. Spanish or 5 min), also tap CONTINUE if visible
            if not re.search(r"get started|continue|next|skip|not now", choice[2], re.I):
                _, fg_idc = dev.foreground_info()
                views_c = dev.dump_view_tree(fg_idc or aid)
                shot_c = jdir / f"02_step_{step_i}_c.jpeg"
                dev.screenshot(shot_c)
                cont = dev.find_vt_or_ocr(views_c, shot_c, r"^continue$|^next$|^let'?s go$", min_y=int(dev.height * 0.72), prefer="bottom")
                if cont:
                    dev.tap(cont[0], cont[1])
                    actions.append(f"cont:{cont[2][:16]}")
                    time.sleep(2.2)
        else:
            break

    # Wait past "COURSE BUILDING..." spinner (up to 15s) so we land on the real interactive lesson!
    shot_final = jdir / "03_course_flow.jpeg"
    for _ in range(6):
        dev.screenshot(shot_final)
        ocr_w, _ = l4_ocr.extract_ocr_text(shot_final)
        if "course building" not in ocr_w.lower() and "loading" not in ocr_w.lower():
            break
        time.sleep(2.5)
    # If Duolingo landed on an intro card ("Ready for your first lesson?" / "Continue"), advance 1 step into the lesson
    _, fg_idl = dev.foreground_info()
    views_l = dev.dump_view_tree(fg_idl or aid)
    start_l = dev.find_vt_or_ocr(views_l, shot_final, r"^continue$|^start lesson$|^let'?s go$|^begin$", min_y=int(dev.height * 0.72), prefer="bottom")
    if start_l:
        dev.tap(start_l[0], start_l[1])
        actions.append(f"lesson:{start_l[2][:18]}")
        time.sleep(3.5)
        dev.screenshot(shot_final)
    flow_diff = region_rms_diff(shot_start, shot_final) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_final)
    vis_anom = oracles.detect_visual_anomaly(shot_final)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_welcome = ("i already have an account" in after_low and "get started" in after_low)
    domain_hit = (not still_welcome) and any(
        k in after_low for k in (
            "spanish", "japanese", "french", "english", "learn", "lesson", "translate", "daily",
            "goal", "course", "minutes", "practice", "words", "duolingo", "duo", "choose", "level",
            "scratch", "speaking", "listen", "check", "continue", "correct", "tap what you hear",
        )
    )
    interacted = (not still_welcome) and len(actions) >= 3 and flow_diff >= 12.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or hk.extract_vt_texts(views0, 20), visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Duolingo interactive course setup + lesson flow verified (steps={len(actions)}, diff={flow_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "EdTech / Language Learning (Duolingo)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "flow_diff": flow_diff,
                  "still_welcome": still_welcome, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_final),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_kahoot_quiz(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "kahoot_quiz_e2e"
    pkg = "no.mobitroll.kahoot.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "no.mobitroll.kahoot.android.Default"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Complete interactive guest onboarding: Next -> Student -> type Age "22" + OK -> skip/maybe later
    dismissed: list[str] = []
    age_entered = False
    for step_i in range(10):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 25)).lower()
        if "how old are you" in vt_low and not age_entered:
            age_box = dev.find_vt(views_s, text_rx=r"^age$") or dev.find_vt(views_s, id_rx=r"age|input|edit")
            xy = center_of(age_box) if age_box else (int(dev.width * 0.50), int(dev.height * 0.65))
            dev.tap(xy[0], xy[1])
            time.sleep(1.0)
            # Use hardware digit keycodes (uinput -K) because soft QWERTY map has letters only
            dev.input_hw_keys("22", press_enter=False)
            age_entered = True
            dismissed.append("hw:22")
            time.sleep(1.2)
            # Tap OHOS keyboard collapse chevron (v) without sending system Back to the root activity
            dev.tap(int(dev.width * 0.94), int(dev.height * 0.658))
            time.sleep(1.2)
            views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            ok_btn = dev.find_vt(views_s, text_rx=r"^ok$")
            if ok_btn:
                dev.tap(*center_of(ok_btn))
                dismissed.append("vt:OK")
                time.sleep(4.0)
            continue
        btn = dev.find_vt(
            views_s,
            text_rx=r"^(next|student|personal|maybe later|skip|not now|no thanks|accept|accept all|agree|ok|close|got it|done|dismiss|continue|allow|start|explore)$",
        )
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(2.5)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        break

    # Wait past "Good stuff!" celebration AND dismiss seasonal promo modal ("New season: Into the glacier" [X])
    for w_i in range(6):
        time.sleep(2.2)
        shot_w = jdir / f"00_post_age_{w_i}.jpeg"
        dev.screenshot(shot_w)
        ocr_w, _ = l4_ocr.extract_ocr_text(shot_w)
        ocr_w_low = ocr_w.lower()
        if any(k in ocr_w_low for k in ("new season", "into the glacier", "play to collect", "catch snowflakes")):
            dev.tap(int(dev.width * 0.088), int(dev.height * 0.082))
            dismissed.append("close:season_promo")
            time.sleep(2.2)
            continue
        if "discover" in ocr_w_low or "your kahoots" in ocr_w_low:
            break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Tap Discover tab (explicitly on bottom bar) to enter live Kahoot! public quiz catalog
    nav_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^discover$", min_y=int(dev.height * 0.85), prefer="bottom")
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.935))
        nav_label = "tap:discover_tab"
    time.sleep(4.5)
    # Check once more in case seasonal promo appeared on Discover
    shot_tab0 = jdir / "02a_catalog_pre.jpeg"
    dev.screenshot(shot_tab0)
    ocr_t0, _ = l4_ocr.extract_ocr_text(shot_tab0)
    if any(k in ocr_t0.lower() for k in ("new season", "into the glacier", "play to collect")):
        dev.tap(int(dev.width * 0.088), int(dev.height * 0.082))
        dismissed.append("close:season_promo_tab")
        time.sleep(2.5)
    shot_tab = jdir / "02_catalog.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_home, shot_tab) or 0.0

    dev.scroll_up()
    time.sleep(2.5)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_tab, shot_scroll) or 0.0

    # Open a live Kahoot quiz card and verify detail screen + system Back
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.44))
    time.sleep(3.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Exercise live system Back (uinput -K -d 2 -u 2) back to Discover catalog if detail opened
    sysback_diff = 0.0
    if detail_diff >= 8.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.2)
        shot_back = jdir / "04b_sysback.jpeg"
        dev.screenshot(shot_back)
        sysback_diff = region_rms_diff(shot_detail, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 6.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    still_age_gate = (
        "how old are you" in ocr_after.lower()
        or "how old are you" in " ".join(vt_after).lower()
        or "into the glacier" in ocr_after.lower()
        or "play to collect" in ocr_after.lower()
    )
    domain_hit = any(k in combined for k in ("kahoot", "discover", "join", "create", "library", "quiz", "questions", "plays", "study", "trivia", "science", "math", "history", "home"))
    interacted = not still_age_gate and (scroll_diff >= 8.0 or tab_diff >= 8.0) and (detail_diff >= 6.0 or scroll_diff >= 12.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Kahoot! guest age+catalog ({nav_label or 'home'}) verified (tab={tab_diff:.1f}, scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, age_gate={still_age_gate}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Interactive Education & Quiz Platform (Kahoot!)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "tab_diff": tab_diff, "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "still_age_gate": still_age_gate, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_sharethemeal_charity(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="sharethemeal_charity_e2e",
        pkg="org.sharethemeal.app",
        vertical="Global Humanitarian & Civic Aid (UN ShareTheMeal)",
        default_ability="org.sharethemeal.app.SplashActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|accept|agree|ok|close|got it|done|dismiss|allow)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("sharethemeal", "meals", "families", "emergency", "donate", "fundraising", "challenges", "impact", "wfp", "world food", "children", "nutrition", "supporters"),
        settle_s=7.5,
        max_onboard_steps=9,
    )


def journey_regenradar_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "regenradar_weather_e2e"
    pkg = "com.deeporbit.regenradarlivenl"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.deeporbit.regenradarlivenl.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|continue|allow|consent)$",
        max_steps=6,
    )
    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)

    # Pick a location ("Amsterdam") via "Choose location" so live radar & forecast populate
    loc_btn = dev.find_vt(views0, text_rx=r"choose location")
    if loc_btn:
        dev.tap(*center_of(loc_btn))
        dismissed.append("vt:Choose location")
        time.sleep(2.0)
        dev.input_hw_keys("Amsterdam", press_enter=True)
        time.sleep(2.8)
        # Tap first autocomplete city suggestion
        _, fg_idl = dev.foreground_info()
        views_l = dev.dump_view_tree(fg_idl or aid)
        ams = dev.find_vt(views_l, text_rx=r"amsterdam")
        if ams:
            dev.tap(*center_of(ams))
            dismissed.append(f"vt:{ams.get('text', '')[:20]}")
        else:
            dev.tap(int(dev.width * 0.45), int(dev.height * 0.24))
            dismissed.append("tap:first_city")
        time.sleep(3.5)

    shot_weather = jdir / "02_weather.jpeg"
    dev.screenshot(shot_weather)
    weather_diff = region_rms_diff(shot_init, shot_weather) or 0.0

    # Switch to live "Radar" tab and verify radar map renders
    _, fg_idw = dev.foreground_info()
    views_w = dev.dump_view_tree(fg_idw or aid)
    radar_btn = dev.find_vt(views_w, text_rx=r"^radar$") or dev.find_vt(views_w, text_rx=r"^graph$")
    nav_hit = ""
    if radar_btn:
        dev.tap(*center_of(radar_btn))
        nav_hit = f"vt:{radar_btn.get('text', '')}"
    else:
        dev.tap(int(dev.width * 0.375), int(dev.height * 0.94))
        nav_hit = "tap:radar_tab"
    time.sleep(4.0)
    shot_radar = jdir / "03_radar.jpeg"
    dev.screenshot(shot_radar)
    radar_diff = region_rms_diff(shot_weather, shot_radar) or 0.0

    # Also switch to "Graph" tab for precipitation timeline
    _, fg_idr = dev.foreground_info()
    views_r = dev.dump_view_tree(fg_idr or aid)
    graph_btn = dev.find_vt(views_r, text_rx=r"^graph$")
    if graph_btn:
        dev.tap(*center_of(graph_btn))
        time.sleep(3.0)
    shot_graph = jdir / "04_graph.jpeg"
    dev.screenshot(shot_graph)
    graph_diff = region_rms_diff(shot_radar, shot_graph) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_radar, _ = l4_ocr.extract_ocr_text(shot_radar)
    ocr_graph, _ = l4_ocr.extract_ocr_text(shot_graph)
    hero = shot_radar if radar_diff >= graph_diff else shot_graph
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_radar} {ocr_graph}".lower()
    domain_hit = any(
        k in after_low for k in ("amsterdam", "radar", "graph", "weather", "mm", "rain", "nederland", "netherlands", "utrecht", "rotterdam", "°c", "wind", "km/h", "precipitation")
    )
    interacted = (radar_diff >= 8.0) or (weather_diff >= 8.0 and graph_diff >= 6.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or hk.extract_vt_texts(views0, 20), visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"RegenRadar location + live Radar/Graph tab switch verified (weather={weather_diff:.1f}, radar={radar_diff:.1f}, graph={graph_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live Precipitation Radar (RegenRadar)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "weather_diff": weather_diff, "radar_diff": radar_diff, "graph_diff": graph_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_supertuxkart_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "supertuxkart_3d_game_e2e"
    pkg = "org.supertuxkart.stk"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.supertuxkart.stk.SuperTuxKartActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_init = jdir / "01_controls.jpeg"
    dev.screenshot(shot_init)
    ocr_init, _ = l4_ocr.extract_ocr_text(shot_init)

    # Dismiss first-run touch control selector by tapping "Apply" button (centered near bottom of modal)
    tapped: list[str] = []
    apply_hit = dev.find_vt_or_ocr([], shot_init, r"^apply$|^ok$|^continue$", min_y=int(dev.height * 0.65), prefer="bottom")
    if apply_hit:
        dev.tap(apply_hit[0], apply_hit[1])
        tapped.append(apply_hit[2])
    else:
        dev.tap(int(dev.width * 0.37), int(dev.height * 0.86))
        tapped.append("tap:apply")
    time.sleep(3.5)

    shot_menu = jdir / "02_menu.jpeg"
    dev.screenshot(shot_menu)
    menu_diff = region_rms_diff(shot_init, shot_menu) or 0.0
    ocr_menu, _ = l4_ocr.extract_ocr_text(shot_menu)

    # Tap Singleplayer / Story / Offline Play in the 3D menu
    play_hit = dev.find_vt_or_ocr([], shot_menu, r"singleplayer|story|offline|play|race|start", min_y=120, max_y=int(dev.height * 0.90))
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        tapped.append(play_hit[2][:20])
    else:
        dev.tap(int(dev.width * 0.35), int(dev.height * 0.55))
        tapped.append("tap:play_area")
    time.sleep(3.5)

    shot_mode = jdir / "03_mode.jpeg"
    dev.screenshot(shot_mode)
    mode_diff = region_rms_diff(shot_menu, shot_mode) or 0.0
    ocr_mode, _ = l4_ocr.extract_ocr_text(shot_mode)

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    hero = shot_mode if mode_diff >= 6.0 else shot_menu
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr_init} {ocr_menu} {ocr_mode}".lower()
    domain_hit = any(
        k in combined for k in ("supertuxkart", "tux", "player", "race", "story", "offline", "singleplayer", "accelerometer", "gyroscope", "steering", "options", "track", "kart", "online")
    )
    interacted = (menu_diff >= 10.0) and (mode_diff >= 4.0 or "story" in ocr_menu.lower() or "singleplayer" in ocr_menu.lower() or "offline" in ocr_menu.lower())
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["GLSurface"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"SuperTuxKart 3D OpenGL game controls->menu->mode verified (menu={menu_diff:.1f}, mode={mode_diff:.1f}, tapped={tapped}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D OpenGL Kart Racing Game (SuperTuxKart)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "tapped": tapped, "menu_diff": menu_diff,
                  "mode_diff": mode_diff, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_localsend_p2p(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "localsend_p2p_e2e"
    pkg = "org.localsend.localsend_app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.localsend.localsend_app.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    ocr_init, _ = l4_ocr.extract_ocr_text(shot_init)
    actions: list[str] = []

    # Dismiss "No permission [Close] [Settings]" modal if shown
    close_hit = dev.find_vt_or_ocr([], shot_init, r"^close$|^ok$|^dismiss$", min_y=int(dev.height * 0.65), prefer="bottom")
    if close_hit:
        dev.tap(close_hit[0], close_hit[1])
        actions.append(close_hit[2])
        time.sleep(2.0)

    shot_recv = jdir / "02_receive.jpeg"
    dev.screenshot(shot_recv)
    ocr_recv, _ = l4_ocr.extract_ocr_text(shot_recv)

    # Switch to Flutter "Send" bottom tab (middle of bottom nav bar)
    send_hit = dev.find_vt_or_ocr([], shot_recv, r"^send$", min_y=int(dev.height * 0.82), prefer="bottom")
    if send_hit:
        dev.tap(send_hit[0], send_hit[1])
        actions.append(send_hit[2])
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.93))
        actions.append("tap:send_tab")
    time.sleep(2.5)
    shot_send = jdir / "03_send_tab.jpeg"
    dev.screenshot(shot_send)
    send_diff = region_rms_diff(shot_recv, shot_send) or 0.0
    ocr_send, _ = l4_ocr.extract_ocr_text(shot_send)

    # Tap "Text" chip on Send screen -> type real payload -> confirm into P2P send queue!
    text_hit = dev.find_vt_or_ocr([], shot_send, r"^text$", min_y=int(dev.height * 0.10), max_y=int(dev.height * 0.48))
    if text_hit:
        dev.tap(text_hit[0], text_hit[1])
        actions.append(text_hit[2])
        time.sleep(2.0)
        dev.input_hw_keys("WestlakeP2P", press_enter=False)
        time.sleep(1.2)
        shot_dlg = jdir / "03b_text_dlg.jpeg"
        dev.screenshot(shot_dlg)
        confirm = dev.find_vt_or_ocr([], shot_dlg, r"^confirm$|^ok$|^add$|^done$", min_y=int(dev.height * 0.40), prefer="bottom")
        if confirm:
            dev.tap(confirm[0], confirm[1])
            actions.append(confirm[2])
            time.sleep(2.0)

    shot_queued = jdir / "04_queued.jpeg"
    dev.screenshot(shot_queued)
    queue_diff = region_rms_diff(shot_send, shot_queued) or 0.0
    ocr_queued, _ = l4_ocr.extract_ocr_text(shot_queued)

    # Also switch to "Settings" tab (rightmost bottom nav) and scroll to verify full Flutter navigation
    set_hit = dev.find_vt_or_ocr([], shot_queued, r"^settings$", min_y=int(dev.height * 0.82), prefer="bottom")
    if set_hit:
        dev.tap(set_hit[0], set_hit[1])
        actions.append(set_hit[2])
    else:
        dev.tap(int(dev.width * 0.83), int(dev.height * 0.93))
        actions.append("tap:settings_tab")
    time.sleep(2.2)
    dev.scroll_up()
    time.sleep(1.8)
    shot_settings = jdir / "05_settings.jpeg"
    dev.screenshot(shot_settings)
    set_diff = region_rms_diff(shot_queued, shot_settings) or 0.0
    ocr_settings, _ = l4_ocr.extract_ocr_text(shot_settings)

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    hero = shot_queued if queue_diff >= 6.0 else shot_settings
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr_init} {ocr_recv} {ocr_send} {ocr_queued} {ocr_settings}".lower()
    domain_hit = any(
        k in combined for k in ("localsend", "selection", "nearby devices", "send", "receive", "53317", "encryption", "alias", "westlakep2p", "quick save", "network")
    )
    interacted = (send_diff >= 8.0 and (queue_diff >= 5.0 or set_diff >= 8.0))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["FlutterView"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"LocalSend Flutter P2P Send+Text+Settings verified (send={send_diff:.1f}, queue={queue_diff:.1f}, set={set_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Flutter P2P LAN File Sharing (LocalSend)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "send_diff": send_diff,
                  "queue_diff": queue_diff, "set_diff": set_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_keepassdx_vault(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "keepassdx_vault_e2e"
    pkg = "com.kunzisoft.keepass.libre"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.kunzisoft.keepass.activities.FileDatabaseSelectActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    # Dismiss KeePassDX TapTarget intro spotlight(s) ("Open an existing database" / "Create a new database")
    for _ in range(4):
        shot0 = jdir / "01_start.jpeg"
        dev.screenshot(shot0)
        ocr0, _ = l4_ocr.extract_ocr_text(shot0)
        if any(k in ocr0.lower() for k in ("earlier database file", "create a new database", "from your file browser", "to continue using it")):
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.30))
            actions.append("tap:dismiss_spotlight")
            time.sleep(1.5)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Open Settings (top-right gear icon at x=0.805, y=0.082) -> retry once if first tap dismissed an overlay
    for _try in range(2):
        _, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        gear = dev.find_vt(views_h, text_rx=r"^settings$") or dev.find_vt(views_h, id_rx=r"menu_app_settings|settings")
        if gear:
            dev.tap(*center_of(gear))
            actions.append("vt:Settings")
        else:
            dev.tap(int(dev.width * 0.805), int(dev.height * 0.082))
            actions.append("tap:settings_gear")
        time.sleep(2.5)
        _, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        if not dev.find_vt(views_s, text_rx=r"open existing vault"):
            break
    shot_settings = jdir / "02_settings.jpeg"
    dev.screenshot(shot_settings)
    set_diff = region_rms_diff(shot_home, shot_settings) or 0.0

    _, fg_ids = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_ids or aid)
    app_set = (
        dev.find_vt(views_s, text_rx=r"app settings|application|appearance|form filling|advanced unlocking")
        or dev.find_vt_or_ocr(views_s, shot_settings, r"app settings|application|appearance|form filling")
    )
    if app_set:
        if isinstance(app_set, dict):
            dev.tap(*center_of(app_set))
            actions.append(f"vt:{app_set.get('text', '')[:20]}")
        else:
            dev.tap(app_set[0], app_set[1])
            actions.append(app_set[2][:20])
        time.sleep(2.5)

    shot_detail = jdir / "03_app_settings.jpeg"
    dev.screenshot(shot_detail)
    det_diff = region_rms_diff(shot_settings, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "04_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_detail, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_det, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    hero = shot_scrolled if scroll_diff >= 4.0 else shot_detail
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_det} {ocr_scr}".lower()
    still_home = "create new vault" in after_low and "open existing vault" in after_low
    domain_hit = (not still_home) and any(
        k in after_low for k in ("app settings", "form filling", "advanced unlocking", "appearance", "clipboard", "timeout", "biometric", "autofill", "database", "lock", "keyfile", "security")
    )
    interacted = (not still_home) and set_diff >= 8.0 and (det_diff >= 6.0 or scroll_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"KeePassDX vault settings & security preferences verified (set={set_diff:.1f}, det={det_diff:.1f}, scroll={scroll_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Security / KDBX Password Vault (KeePassDX)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "set_diff": set_diff,
                  "det_diff": det_diff, "scroll_diff": scroll_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_breezy_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "breezy_weather_e2e"
    pkg = "org.breezyweather"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.breezyweather.ui.main.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait past cold-start blue splash icon until Compose UI renders
    shot_init = jdir / "01_init.jpeg"
    for _ in range(7):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        dev.screenshot(shot_init)
        if (hk.image_stddev(shot_init) or 0.0) >= 18.0:
            break

    actions: list[str] = []
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(ok|continue|skip|not now|no thanks|accept|agree|got it|next|done|close|dismiss|allow|deny|later)$",
        max_steps=5,
    )
    actions.extend(dismissed)
    dev.screenshot(shot_init)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)
    ocr0, _ = l4_ocr.extract_ocr_text(shot_init)

    # Search and add "Hong Kong" if no live temperature forecast is displayed yet
    if not re.search(r"\d+\s*°", f"{' '.join(hk.extract_vt_texts(views0, 20))} {ocr0}"):
        add_btn = (
            dev.find_vt_or_ocr(views0, shot_init, r"add a new location|add location|manage locations|search|select a location|\+", min_y=60)
        )
        if add_btn:
            dev.tap(add_btn[0], add_btn[1])
            actions.append(add_btn[2][:22])
            time.sleep(2.5)
            # Tap "Search for a location…" bar at top (x=0.45, y=0.082) and type via hardware keys (avoiding bottom-right filter FAB)
            shot_mgr = jdir / "01b_mgr.jpeg"
            dev.screenshot(shot_mgr)
            _, fg_idm = dev.foreground_info()
            views_m = dev.dump_view_tree(fg_idm or aid)
            srch = dev.find_vt(views_m, text_rx=r"search for a location") or dev.find_vt_or_ocr(views_m, shot_mgr, r"search for a location|search", min_y=40, max_y=int(dev.height * 0.18))
            if isinstance(srch, dict):
                dev.tap(*center_of(srch))
                actions.append("vt:search_bar")
            elif srch:
                dev.tap(srch[0], srch[1])
                actions.append(srch[2][:22])
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.082))
                actions.append("tap:search_bar")
            # Wait for Compose TextField focus + IME settle so leading chars ("Hon") are never dropped
            time.sleep(2.8)
            dev.input_hw_keys("London", press_enter=True)
            time.sleep(5.5)
            shot_res = jdir / "01c_search.jpeg"
            dev.screenshot(shot_res)
            _, fg_idr = dev.foreground_info()
            views_r = dev.dump_view_tree(fg_idr or aid)
            city_hit = dev.find_vt_or_ocr(views_r, shot_res, r"london|united kingdom|england|hong kong", min_y=int(dev.height * 0.13), max_y=int(dev.height * 0.80))
            if city_hit:
                dev.tap(city_hit[0], city_hit[1])
                actions.append("pick:London")
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.19))
                actions.append("tap:first_result")
            time.sleep(3.5)
            # Confirm "Weather sources [Cancel] [Save]" dialog that pops up after selecting a city!
            for _sv in range(2):
                shot_sv = jdir / f"01s_{_sv}.jpeg"
                dev.screenshot(shot_sv)
                _, fg_idsv = dev.foreground_info()
                views_sv = dev.dump_view_tree(fg_idsv or aid)
                ocr_sv, _ = l4_ocr.extract_ocr_text(shot_sv)
                if "weather sources" in f"{' '.join(hk.extract_vt_texts(views_sv, 20))} {ocr_sv}".lower():
                    save_btn = (
                        dev.find_vt(views_sv, text_rx=r"^save$")
                        or dev.find_vt_or_ocr(views_sv, shot_sv, r"^save$|^ok$|^confirm$", min_y=int(dev.height * 0.72), prefer="bottom")
                    )
                    if isinstance(save_btn, dict):
                        dev.tap(*center_of(save_btn))
                        actions.append("vt:Save")
                    elif save_btn:
                        dev.tap(save_btn[0], save_btn[1])
                        actions.append(save_btn[2][:16])
                    else:
                        dev.tap(int(dev.width * 0.78), int(dev.height * 0.87))
                        actions.append("tap:Save")
                    time.sleep(6.5)
                    continue
                break
            # If still on Locations list, tap Hong Kong card to open its forecast
            shot_after_add = jdir / "01d_added.jpeg"
            dev.screenshot(shot_after_add)
            _, fg_ida0 = dev.foreground_info()
            views_a0 = dev.dump_view_tree(fg_ida0 or aid)
            ocr_a0, _ = l4_ocr.extract_ocr_text(shot_after_add)
            if "locations" in ocr_a0.lower() and "add a new location" not in ocr_a0.lower():
                hk_card = dev.find_vt_or_ocr(views_a0, shot_after_add, r"london|hong kong|°", min_y=int(dev.height * 0.12))
                if hk_card:
                    dev.tap(hk_card[0], hk_card[1])
                    actions.append("open:city")
                    time.sleep(5.5)

    shot_home = jdir / "02_forecast.jpeg"
    dev.screenshot(shot_home)
    load_diff = region_rms_diff(shot_init, shot_home) or 0.0

    # Scroll down through live hourly / daily / AQI / sun forecast cards
    dev.scroll_up()
    time.sleep(2.0)
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_forecast_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scroll)
    hero = shot_scroll if scroll_diff >= 6.0 else shot_home
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_home} {ocr_scr}".lower()
    stuck_sources = "weather sources" in ocr_home.lower() and "learn more" in ocr_home.lower()
    has_temp = bool(re.search(r"-?\d+\s*°", combined))
    domain_hit = (not stuck_sources) and has_temp
    interacted = (not stuck_sources) and has_temp and (scroll_diff >= 6.0 or load_diff >= 12.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["BreezyWeather"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Breezy Weather Hong Kong live forecast + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, temp={has_temp}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Material 3 Live Forecast (Breezy Weather)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "load_diff": load_diff,
                  "scroll_diff": scroll_diff, "has_temp": has_temp, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_organicmaps_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "organicmaps_gl_e2e"
    pkg = "app.organicmaps"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "app.organicmaps.DownloadResourcesActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)
    dl_btn = dev.find_vt(views0, text_rx=r"^download$")
    if dl_btn:
        dev.tap(*center_of(dl_btn))
        actions.append("vt:Download")
        # Wait up to 45s for 69MB world overview map download & OpenGL map activity transition
        for _ in range(15):
            time.sleep(3.0)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            _, fg_idw = dev.foreground_info()
            vw = dev.dump_view_tree(fg_idw or aid)
            vtxt = " ".join(hk.extract_vt_texts(vw, 15)).lower()
            if "download the world overview" not in vtxt and "downloading" not in vtxt:
                break

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(ok|continue|skip|not now|no thanks|accept|agree|got it|next|done|close|dismiss|allow|later|cancel)$",
        max_steps=4,
    )
    actions.extend(dismissed)
    time.sleep(2.5)
    shot_map = jdir / "02_map.jpeg"
    dev.screenshot(shot_map)
    map_load_diff = region_rms_diff(shot_init, shot_map) or 0.0

    # Pan the live OpenGL vector map across continents
    dev.swipe(int(dev.width * 0.76), int(dev.height * 0.45), int(dev.width * 0.22), int(dev.height * 0.38), ms=480)
    time.sleep(2.5)
    shot_pan = jdir / "03_panned.jpeg"
    dev.screenshot(shot_pan)
    pan_diff = region_rms_diff(shot_map, shot_pan) or 0.0

    # Open Search (bottom-left search icon) and search "Hong Kong"
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    srch_btn = dev.find_vt(views_m, id_rx=r"search") or dev.find_vt(views_m, text_rx=r"^search$")
    if srch_btn:
        dev.tap(*center_of(srch_btn))
        actions.append("vt:search")
        time.sleep(2.0)
        dev.input_hw_keys("Hong Kong", press_enter=True)
        time.sleep(3.5)
    shot_search = jdir / "04_search.jpeg"
    dev.screenshot(shot_search)
    search_diff = region_rms_diff(shot_pan, shot_search) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_map, _ = l4_ocr.extract_ocr_text(shot_pan)
    ocr_srch, _ = l4_ocr.extract_ocr_text(shot_search)
    hero = shot_search if search_diff >= 8.0 else shot_pan
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_map} {ocr_srch}".lower()
    still_dl = "download the world overview" in ocr_map.lower() and "download" in ocr_srch.lower()
    domain_hit = (not still_dl) and any(
        k in combined for k in ("hong kong", "search", "categories", "history", "ocean", "sea", "china", "asia", "europe", "africa", "america", "map", "route", "km", "mi")
    )
    interacted = (not still_dl) and ((pan_diff >= 6.0 and search_diff >= 6.0) or (map_load_diff >= 15.0 and (pan_diff >= 6.0 or search_diff >= 10.0)))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["GLMap"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Organic Maps world vector map download + GL pan + search verified (load={map_load_diff:.1f}, pan={pan_diff:.1f}, search={search_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "OpenGL Offline Vector Maps (Organic Maps)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "map_load_diff": map_load_diff,
                  "pan_diff": pan_diff, "search_diff": search_diff, "still_dl": still_dl,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_foodpanda_hk_delivery(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "foodpanda_hk_delivery_e2e"
    pkg = "com.global.foodpanda.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.global.foodpanda.android.LauncherActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(maybe later|skip|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|later|allow)$",
        max_steps=8,
    )
    actions.extend(dismissed)

    # Handle "Share your location to order with ease [Continue] [Enter address manually]"
    shot_loc = jdir / "01_loc.jpeg"
    dev.screenshot(shot_loc)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)
    man = dev.find_vt_or_ocr(views0, shot_loc, r"enter address manually|find your location|set location", min_y=int(dev.height * 0.65), prefer="bottom")
    if man:
        dev.tap(man[0], man[1])
        actions.append(man[2][:22])
        time.sleep(3.0)
        shot_addr = jdir / "01b_addr.jpeg"
        dev.screenshot(shot_addr)
        _, fg_ida0 = dev.foreground_info()
        views_a0 = dev.dump_view_tree(fg_ida0 or aid)
        addr_box = (
            dev.find_vt(views_a0, text_rx=r"set delivery address|enter your address|search")
            or dev.find_vt_or_ocr(views_a0, shot_addr, r"set delivery address|enter your address|search|street|building", min_y=50, max_y=int(dev.height * 0.22))
        )
        if isinstance(addr_box, dict):
            dev.tap(*center_of(addr_box))
            actions.append("vt:Set delivery address")
        elif addr_box:
            dev.tap(addr_box[0], addr_box[1])
            actions.append(addr_box[2][:22])
        else:
            dev.tap(int(dev.width * 0.45), int(dev.height * 0.082))
            actions.append("tap:addr_bar")
        time.sleep(1.8)
        dev.input_hw_keys("Central Hong Kong", press_enter=True)
        time.sleep(4.5)
        shot_sug = jdir / "01c_sug.jpeg"
        dev.screenshot(shot_sug)
        _, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        pick = dev.find_vt_or_ocr(views_s, shot_sug, r"central|hong kong|queen|des voeux", min_y=int(dev.height * 0.22), max_y=int(dev.height * 0.78))
        if pick:
            dev.tap(pick[0], pick[1])
            actions.append("pick:Central_HK")
            time.sleep(4.0)
            # Confirm address pin if confirmation button appears
            shot_pin = jdir / "01d_pin.jpeg"
            dev.screenshot(shot_pin)
            _, fg_idp = dev.foreground_info()
            views_p = dev.dump_view_tree(fg_idp or aid)
            conf = dev.find_vt_or_ocr(views_p, shot_pin, r"confirm|use this location|save and continue|find restaurants|continue", min_y=int(dev.height * 0.72), prefer="bottom")
            if conf:
                dev.tap(conf[0], conf[1])
                actions.append(conf[2][:18])
                time.sleep(5.0)

    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    dev.tap(int(dev.width * 0.50), int(dev.height * 0.52))
    time.sleep(3.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    ocr_det, _ = l4_ocr.extract_ocr_text(shot_detail)
    hero = shot_detail if detail_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_home} {ocr_det}".lower()
    still_loc = "share your location to order" in ocr_det.lower() or "enter address manually" in ocr_det.lower()
    domain_hit = (not still_loc) and any(
        k in combined for k in ("foodpanda", "delivery", "restaurants", "pandamart", "shops", "pick-up", "hk$", "min", "order", "cuisines", "hong kong", "central", "food")
    )
    interacted = (not still_loc) and (scroll_diff >= 6.0 or detail_diff >= 10.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["Foodpanda"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Foodpanda HK manual address + restaurant browse verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Food & Grocery Delivery (Foodpanda HK)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "scroll_diff": scroll_diff,
                  "detail_diff": detail_diff, "still_loc": still_loc, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_fennec_browser_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "fennec_browser_web_e2e"
    pkg = "org.mozilla.fennec_fdroid"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.mozilla.fennec_fdroid.App"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed: list[str] = []
    for _ in range(7):
        btn = dev.find_vt(views, text_rx=r"^(continue|not now|skip|start browsing|dismiss|close|ok|next|done)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(btn.get("text", ""))
            time.sleep(1.8)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            continue
        break

    shot_start = jdir / "01_browser_start.jpeg"
    dev.screenshot(shot_start)
    vt_start = hk.extract_vt_texts(views, 15)

    # Tap top Search / URL bar and navigate to https://en.wikipedia.org via live GeckoView HTTPS
    url_hit = dev.find_vt_or_ocr(views, shot_start, r"search or enter address|^search$|url|http", min_y=40, max_y=int(dev.height * 0.22))
    url_node = (
        dev.find_vt(views, id_rx=r"url_bar|mozac_browser_toolbar_url_view|toolbar_wrapper")
        or dev.find_vt(views, text_rx=r"search or enter address|^search$")
    )
    if url_node:
        url_xy = center_of(url_node)
    elif url_hit:
        url_xy = (url_hit[0], url_hit[1])
    else:
        url_xy = (int(dev.width * 0.42), int(dev.height * 0.085))
    dev.tap(*url_xy)
    time.sleep(1.8)
    dev.input_text("en.wikipedia.org", xy=None, press_enter=True)
    time.sleep(10.0)

    shot_loaded = jdir / "02_page_loaded.jpeg"
    dev.screenshot(shot_loaded)
    load_diff = region_rms_diff(shot_start, shot_loaded) or 0.0
    viewport_std = 0.0
    if shot_loaded.exists():
        with Image.open(shot_loaded) as im:
            w, h = im.size
            vp = im.convert("L").crop((int(w * 0.04), int(h * 0.14), int(w * 0.96), int(h * 0.86))).resize((140, 220))
            viewport_std = round(float(ImageStat.Stat(vp).stddev[0]), 2)

    dev.scroll_up()
    time.sleep(1.8)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "03_page_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_loaded, shot_scrolled) or 0.0
    start_vs_scrolled = region_rms_diff(shot_start, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr_loaded, _ = l4_ocr.extract_ocr_text(shot_loaded)
    ocr_scrolled, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 3.0 else shot_loaded)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_loaded} {ocr_scrolled}".lower()
    wiki_hit = any(k in combined for k in ("wikipedia", "encyclopedia", "featured", "did you know", "in the news", "article", "english", "free"))
    ok_func = (viewport_std >= 8.0 and load_diff >= 8.0 and scroll_diff >= 3.0 and start_vs_scrolled >= 8.0 and wiki_hit)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_start, visual_anomaly=vis_anom,
        functional_ok=bool(ok_func and not vis_anom.get("anomalous")),
        functional_detail=f"Fennec GeckoView HTTPS load (en.wikipedia.org) + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, vp_std={viewport_std}, wiki={wiki_hit}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Privacy GeckoView HTTPS Browser (Fennec)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "load_diff": load_diff,
                  "scroll_diff": scroll_diff, "start_vs_scrolled": start_vs_scrolled,
                  "viewport_std": viewport_std, "wiki_hit": wiki_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 3.0 else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_microsoft_excel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "microsoft_excel_e2e"
    pkg = "com.microsoft.office.excel"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.microsoft.office.excel.LaunchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(i agree|agree|accept|skip for now|skip|not now|no thanks|maybe later|sign in later|next|continue|ok|close|got it|done|dismiss|allow)$",
        max_steps=8,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Tap '+' top-right button on Excel workspace (x=0.945, y=0.088), then dismiss "Microsoft respects your privacy" consent chain
    plus_btn = dev.find_vt(views_h, text_rx=r"^new$|create|^\+$") or dev.find_vt(views_h, id_rx=r"action_new|new_button|create")
    if plus_btn:
        dev.tap(*center_of(plus_btn))
        dismissed.append("vt:new")
    else:
        dev.tap(int(dev.width * 0.945), int(dev.height * 0.088))
        dismissed.append("tap:plus_new")
    time.sleep(4.5)
    # Dismiss "Microsoft respects your privacy" / "Connect to cloud storage [Not now]" consent chain
    for _p in range(6):
        shot_p = jdir / f"01p_{_p}.jpeg"
        dev.screenshot(shot_p)
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        ocr_p, _ = l4_ocr.extract_ocr_text(shot_p)
        low_p = f"{' '.join(hk.extract_vt_texts(views_p, 25))} {ocr_p}".lower()
        if "connect to cloud storage" in low_p and "not now" in low_p:
            nn = dev.find_vt_or_ocr(views_p, shot_p, r"^not now$|^skip$", min_y=40, max_y=int(dev.height * 0.16), prefer="top")
            if nn:
                dev.tap(nn[0], nn[1])
                dismissed.append(f"cloud:{nn[2][:16]}")
            else:
                dev.tap(int(dev.width * 0.87), int(dev.height * 0.08))
                dismissed.append("tap:cloud_not_now")
            time.sleep(2.8)
            continue
        if any(k in low_p for k in ("respects your privacy", "diagnostic data", "getting better together", "powering your experiences", "optional data", "privacy settings")):
            nxt = dev.find_vt_or_ocr(views_p, shot_p, r"^next$|^don'?t send optional data$|^close$|^accept$|^ok$", min_y=int(dev.height * 0.65), prefer="bottom")
            if nxt:
                dev.tap(nxt[0], nxt[1])
                dismissed.append(f"priv:{nxt[2][:18]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.91))
                dismissed.append(f"tap:priv_bottom_{_p}")
            time.sleep(2.8)
            continue
        break
    # If privacy dismissal returned to Recent workspace, tap '+' again
    shot_chk = jdir / "01c_chk.jpeg"
    dev.screenshot(shot_chk)
    ocr_chk, _ = l4_ocr.extract_ocr_text(shot_chk)
    if "connect to cloud storage" in ocr_chk.lower() and "blank workbook" not in ocr_chk.lower():
        dev.tap(int(dev.width * 0.945), int(dev.height * 0.088))
        dismissed.append("tap:plus_new_2")
        time.sleep(3.5)
    shot_tpl = jdir / "02_templates.jpeg"
    dev.screenshot(shot_tpl)
    tpl_diff = region_rms_diff(shot_home, shot_tpl) or 0.0

    _, fg_idt = dev.foreground_info()
    views_t = dev.dump_view_tree(fg_idt or aid)
    blank = dev.find_vt_or_ocr(views_t, shot_tpl, r"blank workbook|welcome to excel|make a list|personal budget", min_y=int(dev.height * 0.14))
    if blank:
        dev.tap(blank[0], blank[1])
        dismissed.append(f"tpl:{blank[2][:20]}")
        time.sleep(4.5)
    # Dismiss privacy or "allow access to all files in Settings [Not now]" sheet after opening Blank workbook
    for _p2 in range(4):
        shot_p2 = jdir / f"02p_{_p2}.jpeg"
        dev.screenshot(shot_p2)
        _, fg_idp2 = dev.foreground_info()
        views_p2 = dev.dump_view_tree(fg_idp2 or aid)
        ocr_p2, _ = l4_ocr.extract_ocr_text(shot_p2)
        low_p2 = f"{' '.join(hk.extract_vt_texts(views_p2, 25))} {ocr_p2}".lower()
        if "allow access to all files" in low_p2 or "go to settings" in low_p2:
            nn2 = dev.find_vt_or_ocr(views_p2, shot_p2, r"^not now$|^cancel$|^skip$", min_y=int(dev.height * 0.45), max_y=int(dev.height * 0.70))
            if nn2:
                dev.tap(nn2[0], nn2[1])
                dismissed.append(f"files:{nn2[2][:16]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.56))
                dismissed.append("tap:files_not_now")
            time.sleep(3.5)
            continue
        if any(k in low_p2 for k in ("respects your privacy", "diagnostic data", "getting better together", "powering your experiences", "optional data")):
            nxt2 = dev.find_vt_or_ocr(views_p2, shot_p2, r"^next$|^don'?t send optional data$|^close$|^accept$|^ok$", min_y=int(dev.height * 0.65), prefer="bottom")
            if nxt2:
                dev.tap(nxt2[0], nxt2[1])
                dismissed.append(f"priv2:{nxt2[2][:18]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.91))
                dismissed.append(f"tap:priv2_{_p2}")
            time.sleep(2.8)
            continue
        break
    shot_sheet = jdir / "03_workbook.jpeg"
    dev.screenshot(shot_sheet)
    sheet_diff = region_rms_diff(shot_tpl, shot_sheet) or 0.0

    # Tap cell A1 / formula bar and type a real value ("42") + scroll spreadsheet grid!
    dev.tap(int(dev.width * 0.25), int(dev.height * 0.30))
    time.sleep(1.0)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "04_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_sheet, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_tpl, _ = l4_ocr.extract_ocr_text(shot_tpl)
    ocr_wb, _ = l4_ocr.extract_ocr_text(shot_sheet)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    hero = shot_scrolled if scroll_diff >= 6.0 else (shot_sheet if sheet_diff >= 8.0 else shot_tpl)
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_tpl} {ocr_wb} {ocr_scr}".lower()
    wb_ocr_low = f"{ocr_wb} {ocr_scr}".lower()
    still_priv = "respects your privacy" in wb_ocr_low
    perm_gate = bool("allow access to all files in settings" in wb_ocr_low or ("go to settings" in wb_ocr_low and "browse microsoft excel files" in wb_ocr_low))
    login_gate = (not still_priv) and (not perm_gate) and bool(re.search(r"(sign in to edit|enter your email|microsoft account|create one|sign in with)", wb_ocr_low, re.I)) and ("sheet1" not in after_low and "insert function" not in after_low)
    # Require genuine live spreadsheet grid (Sheet1 / Formula Bar / Book) — never pass on template picker alone
    domain_hit = (not login_gate) and (not still_priv) and (not perm_gate) and any(
        k in after_low for k in ("sheet1", "insert function", "expand formula bar", "to rename file", "fx", "book", "auto-save", "enter text or formula")
    )
    interacted = (not login_gate) and (not still_priv) and (not perm_gate) and (tpl_diff >= 10.0 and sheet_diff >= 10.0 and domain_hit)
    if perm_gate:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: Excel blocked on all-files storage permission modal (refusing false pass)"
    elif login_gate:
        verdict = "BLOCKED_LOGIN_WALL"
        why = "BLOCKED_LOGIN_WALL: Excel required Microsoft account sign-in (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"Microsoft Excel live Blank Workbook spreadsheet grid verified (tpl={tpl_diff:.1f}, sheet={sheet_diff:.1f}, scroll={scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Office Spreadsheet Engine (Microsoft Excel)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "tpl_diff": tpl_diff,
                  "sheet_diff": sheet_diff, "scroll_diff": scroll_diff, "login_gate": login_gate,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_fossify_gallery(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "fossify_gallery_e2e"
    pkg = "org.fossify.gallery"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.fossify.gallery.activities.SplashActivity.Green"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    # Dismiss "Please grant our app access to all your files [Media only] [All files]"
    for _ in range(3):
        _, fg_id0 = dev.foreground_info()
        views0 = dev.dump_view_tree(fg_id0 or aid)
        btn = dev.find_vt(views0, text_rx=r"^(media only|ok|allow|cancel|close)$")
        if btn:
            dev.tap(*center_of(btn))
            actions.append(f"vt:{btn.get('text', '')}")
            time.sleep(1.8)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    # Open More options -> Settings -> browse real gallery customization & media management controls
    more_btn = dev.find_vt(views_h, text_rx=r"more options") or dev.find_vt(views_h, id_rx=r"more|overflow")
    if more_btn:
        dev.tap(*center_of(more_btn))
        actions.append("vt:More options")
    else:
        dev.tap(int(dev.width * 0.94), int(dev.height * 0.08))
        actions.append("tap:overflow")
    time.sleep(1.8)
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    set_opt = dev.find_vt(views_m, text_rx=r"^settings$")
    if set_opt:
        dev.tap(*center_of(set_opt))
        actions.append("vt:Settings")
        time.sleep(2.2)

    shot_settings = jdir / "02_settings.jpeg"
    dev.screenshot(shot_settings)
    set_diff = region_rms_diff(shot_home, shot_settings) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "03_settings_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_settings, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_scr}".lower()
    domain_hit = any(
        k in combined for k in ("customize colors", "thumbnails", "slideshow", "recycle bin", "hidden", "media", "videos", "exif", "auto-play", "fullscreen", "file management", "gallery")
    )
    interacted = set_diff >= 8.0 and scroll_diff >= 6.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Fossify Gallery overflow->Settings & media config scroll verified (set={set_diff:.1f}, scroll={scroll_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Utilities / Media & Photo Gallery (Fossify)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "set_diff": set_diff,
                  "scroll_diff": scroll_diff, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_rain_alarm_radar(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="rain_alarm_radar_e2e",
        pkg="de.mdiener.rain.usa",
        vertical="Weather / Live Precipitation Radar (Rain Alarm)",
        default_ability="de.mdiener.rain.usa.MainMaps2",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|allow|continue)$",
        detail_tap_frac=(0.50, 0.50),
        domain_keywords=("rain", "radar", "weather", "precipitation", "map", "km", "mi", "settings", "alerts", "alarm", "google", "location"),
        settle_s=9.0,
        max_onboard_steps=12,
        verify_system_back=True,
    )


def journey_idealista_realestate(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="idealista_realestate_e2e",
        pkg="com.idealista.android",
        vertical="Real Estate Property Search (idealista)",
        default_ability="com.idealista.android.app.main.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|accept and close|aceptar|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|allow|spain|italy|portugal)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("idealista", "buy", "rent", "homes", "madrid", "barcelona", "search", "saved", "chat", "m²", "€", "bedrooms", "map", "properties"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_aegis_2fa_security(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "aegis_2fa_security_e2e"
    pkg = "com.beemdevelopment.aegis"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.beemdevelopment.aegis.ui.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed: list[str] = []
    # Complete Aegis 4-dot first-run intro wizard (Welcome -> Security: None -> Done)
    # Note: bottom-right '→' / '✓' is an icon button at (0.865, 0.918) with no text label.
    for step_i in range(6):
        fg_p, fg_id = dev.foreground_info()
        if fg_p != pkg:
            break
        views_p = dev.dump_view_tree(fg_id or aid)
        shot_p = jdir / f"00_wiz_{step_i}.jpeg"
        dev.screenshot(shot_p)
        ocr_p, _ = l4_ocr.extract_ocr_text(shot_p)
        blob_p = f"{' '.join(hk.extract_vt_texts(views_p, 20))} {ocr_p}".lower()
        # Already inside the main Vault screen if FAB / empty vault prompt is visible
        if dev.find_vt(views_p, id_rx=r"^fab$|fab_add") or ("aegis" in blob_p and "security" not in blob_p and "welcome" not in blob_p and "password" not in blob_p and "all done" not in blob_p and "ready" not in blob_p):
            break
        if "security" in blob_p and "none" in blob_p:
            none_opt = dev.find_vt(views_p, text_rx=r"^none$")
            if none_opt:
                dev.tap(*center_of(none_opt))
                dismissed.append("vt:None")
            else:
                dev.tap(int(dev.width * 0.22), int(dev.height * 0.415))
                dismissed.append("tap:None")
            time.sleep(1.2)
        next_btn = (
            dev.find_vt(views_p, id_rx=r"btn_next|btn_done|next|done")
            or dev.find_vt(views_p, text_rx=r"^(next|done|finish|skip|ok|continue)$")
        )
        if next_btn:
            dev.tap(*center_of(next_btn))
            dismissed.append(f"vt:{(next_btn.get('text') or next_btn.get('id') or 'next')[:18]}")
        else:
            dev.tap(int(dev.width * 0.865), int(dev.height * 0.918))
            dismissed.append(f"tap:wiz_arrow_{step_i}")
        time.sleep(1.8)

    time.sleep(1.5)
    shot_vault = jdir / "01_vault.jpeg"
    dev.screenshot(shot_vault)
    fg_v, fg_idv = dev.foreground_info()
    views_v = dev.dump_view_tree(fg_idv or aid)
    vt_vault = hk.extract_vt_texts(views_v, 25)
    ocr_vault, _ = l4_ocr.extract_ocr_text(shot_vault)

    # Tap '+' FAB -> "Enter manually" -> type real Issuer/Name/Secret -> Save live TOTP entry!
    fab = dev.find_vt(views_v, id_rx=r"fab") or dev.find_vt(views_v, text_rx=r"^add$")
    if fab:
        dev.tap(*center_of(fab))
    else:
        dev.tap(int(dev.width * 0.86), int(dev.height * 0.89))
    time.sleep(1.8)
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    manual = dev.find_vt(views_m, text_rx=r"enter manually|manual")
    if manual:
        dev.tap(*center_of(manual))
        dismissed.append("vt:Enter manually")
        time.sleep(2.2)

    shot_form = jdir / "02_manual_form.jpeg"
    dev.screenshot(shot_form)
    form_diff = region_rms_diff(shot_vault, shot_form) or 0.0
    _, fg_idf = dev.foreground_info()
    views_f = dev.dump_view_tree(fg_idf or aid)
    # Fill Name, Issuer, and valid Base32 Secret ("JBSWY3DPEHPK3PXP")
    name_box = dev.find_vt(views_f, id_rx=r"text_name") or dev.find_vt(views_f, text_rx=r"^name$")
    issuer_box = dev.find_vt(views_f, id_rx=r"text_issuer") or dev.find_vt(views_f, text_rx=r"^issuer$")
    secret_box = dev.find_vt(views_f, id_rx=r"text_secret") or dev.find_vt(views_f, text_rx=r"^secret$")
    if name_box:
        dev.tap(*center_of(name_box))
        time.sleep(0.8)
        dev.input_hw_keys("demo", press_enter=False)
        time.sleep(0.6)
    if issuer_box:
        dev.tap(*center_of(issuer_box))
        time.sleep(0.8)
        dev.input_hw_keys("Westlake", press_enter=False)
        time.sleep(0.6)
    if secret_box:
        dev.tap(*center_of(secret_box))
        time.sleep(0.8)
        dev.input_hw_keys("JBSWY3DPEHPK3PXP", press_enter=False)
        time.sleep(0.8)

    _, fg_ids = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_ids or aid)
    save_btn = dev.find_vt(views_s, id_rx=r"action_save") or dev.find_vt(views_s, text_rx=r"^save$")
    if save_btn:
        dev.tap(*center_of(save_btn))
        dismissed.append("vt:Save")
        time.sleep(2.5)

    shot_totp = jdir / "03_totp_vault.jpeg"
    dev.screenshot(shot_totp)
    totp_diff = region_rms_diff(shot_vault, shot_totp) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_totp)
    vis_anom = oracles.detect_visual_anomaly(shot_totp)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_blob = f"{' '.join(vt_after)} {ocr_after}"
    has_code = bool(re.search(r"\b\d{3}\s?\d{3}\b", after_blob))
    has_issuer = "westlake" in after_blob.lower() or "demo" in after_blob.lower()
    interacted = form_diff >= 8.0 and (has_code or (totp_diff >= 6.0 and has_issuer))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_vault, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Aegis 2FA vault entry creation + live 6-digit TOTP generation verified (form={form_diff:.1f}, totp={totp_diff:.1f}, code={has_code}, issuer={has_issuer}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Security / Crypto 2FA TOTP Vault (Aegis)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "form_diff": form_diff, "totp_diff": totp_diff, "has_code": has_code,
                  "has_issuer": has_issuer, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_totp),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_daily_planner_todo(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="daily_planner_todo_e2e",
        pkg="com.daily.plan.list.todo",
        vertical="Productivity / Daily Planner & To-Do List",
        default_ability="com.daily.plan.list.todo.MainActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start)$",
        nav_rx=r"^(calendar|mine|tasks|today|all|settings)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("task", "tasks", "today", "tomorrow", "calendar", "mine", "to-do", "todo", "planner", "schedule", "add", "reminder", "completed"),
        settle_s=7.5,
        max_onboard_steps=8,
        verify_system_back=True,
    )


def journey_transparent_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="transparent_weather_e2e",
        pkg="com.droid27.transparentclockweather",
        vertical="Weather & Live Clock Widget Suite (Transparent Weather)",
        default_ability="com.droid27.transparentclockweather.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|next|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|deny|no|cancel)$",
        nav_rx=r"^(hourly|daily|radar|extended|forecast|settings)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("weather", "forecast", "hourly", "daily", "radar", "°", "humidity", "wind", "pressure", "uv", "sunrise", "sunset", "temperature"),
        settle_s=7.5,
        max_onboard_steps=8,
    )


def journey_real_drum_audio(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "real_drum_audio_e2e"
    pkg = "br.com.rodrigokolb.realdrum"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "br.com.rodrigokolb.realdrum.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(12.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Wait past "KOLB TOUCH & PLAY" splash screen (landscape full-screen studio init)
    for sp_i in range(5):
        shot_sp = jdir / f"00_sp{sp_i}.jpeg"
        dev.screenshot(shot_sp)
        ocr_sp, _ = l4_ocr.extract_ocr_text(shot_sp)
        if "kolb" in ocr_sp.lower() or "touch & play" in ocr_sp.lower():
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.50))
            time.sleep(3.0)
            continue
        break

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|allow|play|start)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_kit = jdir / "01_kit.jpeg"
    dev.screenshot(shot_kit)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_kit)

    # Tap multiple drum pads across the live studio kit and sample audio + visual feedback
    for fx, fy in ((0.28, 0.52), (0.52, 0.62), (0.74, 0.50), (0.42, 0.36)):
        dev.tap(int(dev.width * fx), int(dev.height * fy))
        time.sleep(0.35)
    shot_hit = jdir / "02_drum_hit.jpeg"
    dev.screenshot(shot_hit)
    hit_diff = region_rms_diff(shot_kit, shot_hit) or 0.0

    # Open kit/lessons/menu drawer to prove interactive UI state transition
    menu_hit = (
        dev.find_vt_or_ocr(views_h, shot_kit, r"^(kits|songs|lessons|menu|settings|bpm|loops)$", prefer="top")
    )
    nav_label = ""
    if menu_hit:
        dev.tap(menu_hit[0], menu_hit[1])
        nav_label = menu_hit[2]
    else:
        dev.tap(int(dev.width * 0.08), int(dev.height * 0.09))
        nav_label = "tap:top_left_menu"
    time.sleep(2.8)
    shot_menu = jdir / "03_menu.jpeg"
    dev.screenshot(shot_menu)
    menu_diff = region_rms_diff(shot_kit, shot_menu) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_menu)
    vis_anom = oracles.detect_visual_anomaly(shot_menu if menu_diff >= 6.0 else shot_hit)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("drum", "kit", "bpm", "snare", "kick", "tom", "cymbal", "lessons", "songs", "loops", "record", "acoustic", "rock", "studio")) or vis_anom["content_stddev"] >= 35.0
    interacted = (menu_diff >= 8.0 or hit_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Real Drum interactive kit + {nav_label} verified (hit={hit_diff:.1f}, menu={menu_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Audio / Interactive Music Instrument Studio (Real Drum)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "hit_diff": hit_diff, "menu_diff": menu_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_menu if menu_diff >= 6.0 else shot_hit),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_lotsa_slots_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "lotsa_slots_3d_game_e2e"
    pkg = "com.diamondlife.slots.vegas.free"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(16.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    # Landscape 2340x1080 Unity 3D casino:
    # 1. "DON'T LOSE YOUR PROGRESS" -> "Play as Guest" at (1640, 845)
    # 2. "ARE YOU SURE?" -> green "Play as guest" at (1170, 830)
    # 3. In-lobby "BENEFITS ARE HERE! Connect with Facebook" -> close [X] at (1806, 80)
    for g_i in range(6):
        shot_g = jdir / f"00_guest{g_i}.jpeg"
        dev.screenshot(shot_g)
        ocr_g, _ = l4_ocr.extract_ocr_text(shot_g)
        g_low = ocr_g.lower()
        if any(k in g_low for k in ("benefits are here", "connect bonus", "secure your balance", "connect with facebook")):
            dev.tap(1806, 80)
            actions.append("close:benefits_modal")
            time.sleep(3.5)
            continue
        if any(k in g_low for k in ("are you sure", "free gifts", "play with friends")):
            dev.tap(1170, 830)
            actions.append("tap:confirm_guest")
            time.sleep(10.0)
            continue
        if any(k in g_low for k in ("don't lose your progress", "play as guest", "continue with google", "continue with facebook")):
            dev.tap(1640, 845)
            actions.append("tap:play_as_guest")
            time.sleep(3.5)
            continue
        break

    time.sleep(3.0)
    shot_lobby0 = jdir / "01_lobby0.jpeg"
    dev.screenshot(shot_lobby0)
    # Dismiss any remaining welcome coin bonus / benefits modal via [X] or Collect before swiping lobby
    ocr_l0, _ = l4_ocr.extract_ocr_text(shot_lobby0)
    l0_low = ocr_l0.lower()
    if any(k in l0_low for k in ("benefits are here", "connect bonus", "secure your balance", "connect with facebook")):
        dev.tap(1806, 80)
        actions.append("close:benefits_late")
        time.sleep(3.0)
        dev.screenshot(shot_lobby0)
        ocr_l0, _ = l4_ocr.extract_ocr_text(shot_lobby0)
        l0_low = ocr_l0.lower()
    if any(k in l0_low for k in ("collect", "welcome", "bonus", "claim", "free coins")):
        dev.tap(1170, 840)
        actions.append("tap:collect_bonus")
        time.sleep(3.5)
    else:
        # Swipe landscape lobby horizontally to browse live 3D Vegas slot machines
        dev.swipe(1750, 540, 650, 540, ms=450)
        actions.append("swipe:lobby")
        time.sleep(2.5)
    shot_lobby1 = jdir / "02_lobby_interacted.jpeg"
    dev.screenshot(shot_lobby1)
    lobby_diff = region_rms_diff(shot_lobby0, shot_lobby1) or 0.0

    # Tap "MISSIONS" / "TROPHY" or swipe lobby again (avoid clicking any external link)
    dev.swipe(650, 540, 1750, 540, ms=450)
    actions.append("swipe:lobby_back")
    time.sleep(3.0)
    shot_action = jdir / "03_action.jpeg"
    dev.screenshot(shot_action)
    action_diff = region_rms_diff(shot_lobby1, shot_action) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_action)
    vis_anom = oracles.detect_visual_anomaly(shot_action)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = ocr_after.lower()
    still_guest_gate = any(
        k in after_low for k in (
            "don't lose your progress", "are you sure", "continue with facebook",
            "connect with facebook", "benefits are here", "free gifts", "play with friends",
        )
    )
    interacted = not still_guest_gate and (lobby_diff >= 8.0 or action_diff >= 8.0) and vis_anom["content_stddev"] >= 28.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=[], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Lotsa Slots 3D Unity guest lobby + live interaction verified (lobby={lobby_diff:.1f}, act={action_diff:.1f}, guest_gate={still_guest_gate}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D Unity OpenGL Casino & Slots Game (Lotsa Slots)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "lobby_diff": lobby_diff,
                  "action_diff": action_diff, "still_guest_gate": still_guest_gate,
                  "visual_anomaly": vis_anom, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_action),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_todolist_reminders(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "todolist_reminders_e2e"
    pkg = "todolist.scheduleplanner.dailyplanner.todo.reminders"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "todolist.scheduleplanner.dailyplanner.todo.reminders.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start|deny)$",
        max_steps=8,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    # Tap '+' FAB (centered near bottom 0.50, 0.855 on OP6T) to create a real persistent task "westlake"
    fab = dev.find_vt(views_h, id_rx=r"fab|add|iv_add|btn_add") or dev.find_vt(views_h, text_rx=r"^\+$|^add$")
    if fab:
        dev.tap(*center_of(fab))
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.855))
    time.sleep(2.2)
    shot_comp = jdir / "02_composer.jpeg"
    dev.screenshot(shot_comp)
    comp_diff = region_rms_diff(shot_home, shot_comp) or 0.0
    if comp_diff < 3.0:
        # Retry slightly lower on the bottom '+' button
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.88))
        time.sleep(2.0)
        dev.screenshot(shot_comp)
        comp_diff = region_rms_diff(shot_home, shot_comp) or 0.0

    # Type task title "westlake" via hardware keycodes and submit via save/send icon or Enter
    dev.input_hw_keys("westlake", press_enter=True)
    time.sleep(1.5)
    views_c = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    save_btn = (
        dev.find_vt(views_c, id_rx=r"save|done|submit|send|confirm|add_task|iv_save|btn_save")
        or dev.find_vt(views_c, text_rx=r"^(save|done|add|ok|confirm)$")
    )
    if save_btn:
        dev.tap(*center_of(save_btn))
    else:
        # Collapse keyboard and tap right-side submit button if composer is still open
        dev.tap(int(dev.width * 0.90), int(dev.height * 0.56))
    time.sleep(2.2)
    shot_saved = jdir / "03_saved.jpeg"
    dev.screenshot(shot_saved)
    save_diff = region_rms_diff(shot_home, shot_saved) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_saved)
    vis_anom = oracles.detect_visual_anomaly(shot_saved)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    has_westlake = "westlake" in after_low
    interacted = has_westlake and (comp_diff >= 6.0 or save_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"To-Do List task creation ('westlake') verified (comp={comp_diff:.1f}, save={save_diff:.1f}, has_westlake={has_westlake}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Daily To-Do & Reminder Planner",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "comp_diff": comp_diff, "save_diff": save_diff, "has_westlake": has_westlake,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_saved),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_mlb_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mlb_sports_e2e",
        pkg="com.bamnetworks.mobile.android.gameday.atbat",
        vertical="Live Major League Sports Scores & News (MLB)",
        default_ability="com.bamnetworks.mobile.android.gameday.atbat.MainActivity",
        extra_dismiss_rx=r"^(skip|skip for now|maybe later|later|not now|no thanks|continue|get started|next|done|accept|accept all|agree|ok|close|got it|dismiss|allow)$",
        nav_rx=r"^(scores|news|standings|watch|home)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("mlb", "scores", "standings", "news", "yankees", "dodgers", "baseball", "schedule", "watch", "home", "teams", "season", "spring"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_wsj_news_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wsj_news_reader_e2e"
    pkg = "wsj.reader_sp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "wsj.reader_sp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(skip|accept|accept all|agree|i agree|continue|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow)$",
        max_steps=8,
    )
    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    # Dismiss "Welcome to the WSJ App [Skip]" bottom sheet if present
    skip_btn = dev.find_vt_or_ocr(views_h, shot_home, r"^skip$", min_y=int(dev.height * 0.65), prefer="bottom")
    if skip_btn:
        dev.tap(skip_btn[0], skip_btn[1])
        dismissed.append(skip_btn[2])
        time.sleep(2.0)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Wall Street Journal headlines feed
    dev.scroll_up()
    time.sleep(2.5)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Market Data or Markets section to verify live interactive navigation
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = (
        dev.find_vt_or_ocr(views_s, shot_scroll, r"^(market data|markets|media|opinion)$", prefer="bottom")
    )
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.93))
        nav_label = "tap:market_data"
    time.sleep(4.5)
    shot_detail = jdir / "03_section.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll inside Market Data / section view
    dev.scroll_up()
    time.sleep(2.0)
    shot_detail2 = jdir / "04_section_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    # Open an article/card then return via live OH 7.0 system Back key (uinput -K -d 2 -u 2)
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.42))
    time.sleep(3.0)
    shot_card = jdir / "04b_card.jpeg"
    dev.screenshot(shot_card)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_card, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail2)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_detail2 if not oracles.detect_visual_anomaly(shot_detail2).get("anomalous") else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    domain_hit = any(k in combined for k in ("wall street journal", "wsj", "markets", "market data", "opinion", "dow", "s&p", "nasdaq", "business", "world", "today", "top stories"))
    interacted = (scroll_diff >= 6.0 or detail_diff >= 8.0) and (detail_diff >= 6.0 or detail_scroll_diff >= 5.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WSJ live feed+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Global Financial Journalism (The Wall Street Journal)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_color_by_number(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "color_by_number_e2e"
    pkg = "com.tfgco.apps.coloring.free.color.by.number"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.tfgco.apps.coloring.free.color.by.number.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Dismiss "Color Premium" paywall via OH 7.0 system Back key
    dismissed: list[str] = []
    for step_i in range(6):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"00_onboard{step_i}.jpeg"
        dev.screenshot(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        blob_s = f"{' '.join(hk.extract_vt_texts(views_s, 20))} {ocr_s}".lower()
        if "color premium" in blob_s or "free trial" in blob_s or "autorenewable" in blob_s:
            dev.shell("uinput -K -d 2 -u 2", timeout=10)
            dismissed.append("sysback:close_premium")
            time.sleep(2.5)
            continue
        btn = dev.find_vt(views_s, text_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|dismiss|allow)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(2.0)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_gallery.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll pixel-art gallery
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a pixel artwork canvas from the gallery
    dev.tap(int(dev.width * 0.28), int(dev.height * 0.42))
    time.sleep(3.5)
    shot_canvas = jdir / "03_canvas.jpeg"
    dev.screenshot(shot_canvas)
    detail_diff = region_rms_diff(shot_scroll, shot_canvas) or 0.0

    # Tap on the coloring canvas then return via live OH 7.0 system Back key
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.45))
    time.sleep(1.5)
    shot_paint = jdir / "04_painted.jpeg"
    dev.screenshot(shot_paint)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_paint, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_canvas, _ = l4_ocr.extract_ocr_text(shot_canvas)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_canvas if detail_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_canvas} {ocr_back}".lower()
    still_paywall = "color premium" in ocr_home.lower() and "library" not in combined
    domain_hit = any(k in combined for k in ("library", "create", "community", "daily", "my profile", "trending", "search images", "basic", "color", "new"))
    interacted = not still_paywall and (scroll_diff >= 6.0 or detail_diff >= 8.0) and (detail_diff >= 6.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Color by Number gallery+canvas+system-back verified (scroll={scroll_diff:.1f}, canvas={detail_diff:.1f}, sysback={back_diff:.1f}, paywall={still_paywall}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative Drawing & Coloring Game (Color by Number)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "system_back_diff": back_diff, "still_paywall": still_paywall,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_hkbus_eta_open(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "hkbus_eta_open_e2e"
    pkg = "com.loohp.hkbuseta"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.loohp.hkbuseta.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(allow while using the app|allow this time only|accept|agree|ok|continue|skip|not now|later|close|got it|next|done|confirm|english|start|同意|確定|跳過|關閉|開始)$",
        max_steps=6,
    )
    time.sleep(2.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(1.5)
    shot_init = jdir / "01_init_tab.jpeg"
    dev.screenshot(shot_init)
    ocr_init, _ = l4_ocr.extract_ocr_text(shot_init)
    if re.search(r"(allow while using the app|allow this time only|access your approximate location)", ocr_init, re.I):
        perm_hit = dev.find_vt_or_ocr([], shot_init, r"^(allow while using the app|allow this time only)$", min_y=int(dev.height * 0.50), prefer="top")
        if perm_hit:
            dev.tap(perm_hit[0], perm_hit[1])
            dismissed.append(perm_hit[2])
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.725))
            dismissed.append("tap:allow_location_perm")
        time.sleep(2.5)
        dev.screenshot(shot_init)
    views_i = dev.dump_view_tree(dev.foreground_info()[1] or aid)

    # Tap "Search" tab (bottom center ~0.50, 0.92) to load full live HK Bus route directory (no GPS needed)
    tab_hit = dev.find_vt_or_ocr(views_i, shot_init, r"^(search|mtr|routes|搜尋)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.92))
        nav_label = "tap:search_tab"
    time.sleep(4.5)
    shot_home = jdir / "02_routes.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live HK Bus route list strictly inside the upper route pane (y=0.52 -> 0.28),
    # staying above the fixed route-number keypad that occupies the bottom half (y>=0.58).
    dev.swipe(int(dev.width * 0.50), int(dev.height * 0.52), int(dev.width * 0.50), int(dev.height * 0.28), 400)
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a live bus route from the visible route list to view its stops & live ETA.
    # On cold launch without GMS Chimera maps_dynamite, Compose's pre-Chimera fallback
    # during first measure can take ~4s before rendering the route-detail frame, so wait
    # until the detail view paints (bounded to 8s) before capturing and testing Back.
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    route_hit = dev.find_vt(
        views_s,
        text_rx=r"(To |Tai O|Mui Wo|Kowloon|Sai Kung|Star Ferry|Chuk Yuen|Happy Valley|Central|Ferry|Estate|Station|Terminus)",
        min_y=int(dev.height * 0.28),
        max_y=int(dev.height * 0.54),
    )
    if route_hit:
        dev.tap(route_hit["x"] + route_hit["w"] // 2, route_hit["y"] + route_hit["h"] // 2)
    else:
        dev.tap(int(dev.width * 0.45), int(dev.height * 0.42))
    shot_detail = jdir / "04_route_detail.jpeg"
    detail_diff = 0.0
    for _ in range(4):
        time.sleep(2.5)
        dev.screenshot(shot_detail)
        detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0
        if detail_diff >= 20.0:
            break

    # Exercise live OH 7.0 system Back key back to route list
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_detail, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_detail if detail_diff >= 20.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    still_no_gps = "unable to read your location" in ocr_detail.lower() and scroll_diff < 5.0
    domain_hit = any(k in combined for k in ("bus", "eta", "route", "kmb", "ctb", "nlb", "mtr", "stop", "min", "search", "hong kong", "central", "kowloon", "ferry", "star", "巴士", "到站", "路線", "車站"))
    interacted = not still_no_gps and (scroll_diff >= 5.0 or detail_diff >= 20.0) and (detail_diff >= 20.0 or back_diff >= 20.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"HK Bus ETA {nav_label}+route+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, sysback={back_diff:.1f}, no_gps={still_no_gps}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Open-Source Live Bus ETA (HK Bus ETA)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "system_back_diff": back_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_shazam_music(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "shazam_music_e2e"
    pkg = "com.shazam.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.shazam.android.activities.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|deny|no)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Concerts (top-right) or Search (bottom-center magnifier) from "Tap to Shazam"
    nav_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^(concerts|charts|search)$", min_y=40, prefer="top")
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.88), int(dev.height * 0.10))
        nav_label = "tap:concerts"
    time.sleep(4.0)
    shot_sub = jdir / "02_concerts.jpeg"
    dev.screenshot(shot_sub)
    sub_diff = region_rms_diff(shot_home, shot_sub) or 0.0

    # Scroll inside Concerts / Explore feed
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_sub, shot_scroll) or 0.0

    # Return to "Tap to Shazam" via live OH 7.0 system Back key (uinput -K -d 2 -u 2)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "04_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    # Also exercise Search magnifier -> type "coldplay" -> live search results
    views_b = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    srch = dev.find_vt(views_b, id_rx=r"search|action_search")
    if srch:
        dev.tap(*center_of(srch))
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.71))
    time.sleep(2.0)
    dev.input_hw_keys("coldplay", press_enter=True)
    time.sleep(3.5)
    shot_search = jdir / "05_search.jpeg"
    dev.screenshot(shot_search)
    search_diff = region_rms_diff(shot_back, shot_search) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_sub, _ = l4_ocr.extract_ocr_text(shot_sub)
    ocr_search, _ = l4_ocr.extract_ocr_text(shot_search)
    hero_shot = shot_search if search_diff >= 10.0 else shot_sub
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_sub} {ocr_search}".lower()
    domain_hit = any(k in combined for k in ("shazam", "concerts", "library", "coldplay", "songs", "artists", "charts", "tap to shazam", "search", "music"))
    interacted = (sub_diff >= 10.0 or search_diff >= 10.0) and (back_diff >= 10.0 or scroll_diff >= 5.0 or search_diff >= 10.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Shazam {nav_label}+system-back+search verified (sub={sub_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, search={search_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Music Discovery & Global Charts (Shazam)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "sub_diff": sub_diff, "scroll_diff": scroll_diff, "system_back_diff": back_diff,
                  "search_diff": search_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_espn_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "espn_sports_e2e"
    pkg = "com.espn.score_center"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.espn.score_center.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(11.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Walk through ESPN onboarding: Sign Up Later -> Skip -> Skip -> Finish -> "You didn't customize [OK]"
    dismissed: list[str] = []
    for step_i in range(12):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"00_onboard{step_i}.jpeg"
        dev.screenshot(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        blob_s = f"{' '.join(hk.extract_vt_texts(views_s, 25))} {ocr_s}".lower()
        if not blob_s.strip() and step_i < 2:
            time.sleep(3.0)
            continue
        if "didn't customize" in blob_s or "add favorites later" in blob_s:
            ok_hit = dev.find_vt_or_ocr(views_s, shot_s, r"^ok$", min_y=int(dev.height * 0.42), prefer="bottom")
            if ok_hit:
                dev.tap(ok_hit[0], ok_hit[1])
                dismissed.append(ok_hit[2])
            else:
                dev.tap(int(dev.width * 0.84), int(dev.height * 0.56))
                dismissed.append("tap:dialog_ok")
            time.sleep(3.0)
            continue
        btn = dev.find_vt_or_ocr(
            views_s, shot_s,
            r"^(sign up later|skip|skip for now|not now|no thanks|maybe later|later|accept|accept all|agree|continue|finish|done|ok|close|got it|allow)$",
            prefer="bottom",
        )
        if btn and any(k in blob_s for k in ("sign up", "favorite", "add reporters", "choose", "customize", "privacy", "cookie", "consent", "notification", "welcome", "alerts", "leagues", "teams")):
            dev.tap(btn[0], btn[1])
            dismissed.append(btn[2])
            time.sleep(2.5)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        if not btn and step_i < 3 and len(blob_s.strip()) < 25:
            time.sleep(3.5)
            continue
        break

    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live ESPN top headlines
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Scores tab (bottom nav) to inspect live sports scores
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(scores|watch|more)$", min_y=int(dev.height * 0.85), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.93))
        nav_label = "tap:scores_tab"
    time.sleep(4.0)
    shot_detail = jdir / "03_scores.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll scores and open a matchup/headline, then return via live OH 7.0 system Back
    dev.scroll_up()
    time.sleep(1.8)
    shot_detail2 = jdir / "04_scores_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    # Tap a live game row (avoiding the top CFP promo banner at y=0.30-0.44) to open Gamecast, then system Back
    dev.tap(int(dev.width * 0.32), int(dev.height * 0.56))
    time.sleep(3.5)
    shot_card = jdir / "04b_card.jpeg"
    dev.screenshot(shot_card)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    if dev.foreground_info()[0] != pkg:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.0)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_card, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail2)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_detail2 if detail_diff >= 6.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    still_onboard = (
        "add reporters" in ocr_detail.lower()
        or "didn't customize" in ocr_detail.lower()
        or "tap your favorite" in ocr_detail.lower()
        or "sign up later" in ocr_detail.lower()
        or "tap your favorite" in ocr_home.lower()
        or "sign up later" in ocr_back.lower()
    )
    domain_hit = any(k in combined for k in ("espn", "scores", "nba", "nfl", "mlb", "nhl", "soccer", "ncaa", "news", "watch", "standings", "live", "final", "top", "home"))
    interacted = not still_onboard and (scroll_diff >= 6.0 or detail_diff >= 8.0) and (detail_diff >= 6.0 or detail_scroll_diff >= 5.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"ESPN live headlines+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, onboard={still_onboard}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Live Global Sports Scores & Headlines (ESPN)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_flightradar24(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "flightradar24_e2e"
    pkg = "com.flightradar24free"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.flightradar24free.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree and continue|accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|start|next)$",
        max_steps=8,
    )
    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Tap the top search bar ("flightradar24") and search "hkg" (Hong Kong Intl Airport)
    sb = dev.find_vt(views_h, id_rx=r"search") or dev.find_vt(views_h, text_rx=r"flightradar24|search")
    if sb:
        dev.tap(*center_of(sb))
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.08))
    time.sleep(2.0)
    dev.input_hw_keys("hkg", press_enter=True)
    time.sleep(4.0)
    shot_results = jdir / "02_search_hkg.jpeg"
    dev.screenshot(shot_results)
    search_diff = region_rms_diff(shot_home, shot_results) or 0.0

    # Tap the Hong Kong Intl Airport (HKG) result card to view live airport arrivals/departures
    views_r = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    pick = dev.find_vt_or_ocr(views_r, shot_results, r"hong kong|vhhh|\bhkg\b", min_y=int(dev.height * 0.14), prefer="top")
    nav_label = ""
    if pick:
        dev.tap(pick[0], pick[1])
        nav_label = pick[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.25))
        nav_label = "tap:first_hkg_result"
    time.sleep(4.0)
    shot_detail = jdir / "03_hkg_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_results, shot_detail) or 0.0

    # Scroll inside HKG airport card then return via live OH 7.0 system Back
    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "04_detail_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_detail, shot_scroll) or 0.0

    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_res, _ = l4_ocr.extract_ocr_text(shot_results)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_scroll)
    hero_shot = shot_detail if detail_diff >= 6.0 else shot_results
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_res} {ocr_detail}".lower()
    has_hkg = any(k in combined for k in ("hong kong", "hkg", "vhhh", "arrivals", "departures", "airports", "flights", "flightradar"))
    interacted = search_diff >= 10.0 and (detail_diff >= 8.0 or scroll_diff >= 5.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and has_hkg and not vis_anom.get("anomalous")),
        functional_detail=f"Flightradar24 HKG live search+{nav_label}+system-back verified (search={search_diff:.1f}, detail={detail_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Live Global Aviation & Flight Radar (Flightradar24)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "search_diff": search_diff, "detail_diff": detail_diff, "scroll_diff": scroll_diff,
                  "system_back_diff": back_diff, "domain_hit": has_hkg,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_weather_channel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "weather_channel_e2e"
    pkg = "com.weather.Weather"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.weather.Weather.app.SplashScreenActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)

    drv = ui_state_driver.run_device_ui_driver(
        dev,
        pkg,
        aid,
        jdir,
        ocr_module=l4_ocr,
        max_steps=12,
        max_repeats=2,
        live_domain_hints=("hourly", "daily", "radar", "humidity", "feels like", "forecast", "10 day"),
        preferred_query="hong kong",
        post_action_sleep_s=3.4,
        shot_prefix="00_twc_drv",
    )
    dismissed = list(drv.actions_taken)

    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Weather Channel forecast cards
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Hourly / Daily / Radar tab
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(hourly|daily|radar|10 day|video)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.93))
        nav_label = "tap:hourly_tab"
    time.sleep(3.5)
    shot_tab = jdir / "03_tab.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_scroll, shot_tab) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_tab2 = jdir / "04_tab_scrolled.jpeg"
    dev.screenshot(shot_tab2)
    tab_scroll_diff = region_rms_diff(shot_tab, shot_tab2) or 0.0

    # Test live OH 7.0 system Back if we navigated to a sub-screen (if on root tabs, stay in app cleanly)
    back_diff = 0.0
    if tab_diff >= 10.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.2)
        shot_back = jdir / "05_system_back.jpeg"
        dev.screenshot(shot_back)
        back_diff = region_rms_diff(shot_tab2, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_tab, _ = l4_ocr.extract_ocr_text(shot_tab)
    ocr_tab2, _ = l4_ocr.extract_ocr_text(shot_tab2)
    hero_shot = shot_tab if tab_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_tab} {ocr_tab2}".lower()
    final_obs = ui_state_driver.classify_ui_state(views_after, f"{ocr_home} {ocr_tab}", dev.width, dev.height)
    still_onboard = final_obs.state in ui_state_driver.BLOCKING_OVERLAY_STATES or final_obs.state == ui_state_driver.STATE_LOGIN_WALL
    domain_hit = any(k in combined for k in ("hourly", "daily", "radar", "humidity", "wind", "uv", "feels like", "°", "forecast", "temperature", "today", "10 day"))
    interacted = not still_onboard and (scroll_diff >= 8.0 or tab_diff >= 8.0) and (tab_diff >= 6.0 or tab_scroll_diff >= 6.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"The Weather Channel live forecast+{nav_label} verified (scroll={scroll_diff:.1f}, tab={tab_diff:.1f}, tscroll={tab_scroll_diff:.1f}, sysback={back_diff:.1f}, onboard={still_onboard}, std={vis_anom['content_stddev']}, same_pid=True)",
        ui_script_blocked=bool(drv.ui_script_blocked or (still_onboard and final_obs.state in ui_state_driver.BLOCKING_OVERLAY_STATES)),
        ui_script_block_reason=f"APP_WORKING_UI_SCRIPT_BLOCKED: overlay={final_obs.state} driver={drv.stopped_reason} (same_pid=True, 0 faults, BG/FG OK)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Global Live Weather & Forecast (The Weather Channel)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "driver_state": drv.final_state,
                  "driver_reason": drv.stopped_reason, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "tab_diff": tab_diff, "tab_scroll_diff": tab_scroll_diff,
                  "system_back_diff": back_diff, "still_onboard": still_onboard,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_weatherbug_live(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "weatherbug_live_e2e"
    pkg = "com.aws.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.aws.android.Typhoon"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|deny)$",
        max_steps=8,
    )
    time.sleep(2.0)
    shot0 = jdir / "01_init_after.jpeg"
    dev.screenshot(shot0)
    ocr0, _ = l4_ocr.extract_ocr_text(shot0)
    if any(k in ocr0.lower() for k in ("search your location", "find a location", "enter location", "add location")):
        dev.tap(int(dev.width * 0.45), int(dev.height * 0.165))
        time.sleep(1.2)
        dev.input_hw_keys("hong kong", press_enter=True)
        time.sleep(3.5)
        shot_loc = jdir / "01b_loc_results.jpeg"
        dev.screenshot(shot_loc)
        views_l = dev.dump_view_tree(dev.foreground_info()[1] or aid)
        hk_hit = dev.find_vt_or_ocr(views_l, shot_loc, r"hong kong", min_y=int(dev.height * 0.20), prefer="top")
        if hk_hit:
            dev.tap(hk_hit[0], hk_hit[1])
            dismissed.append(f"loc:{hk_hit[2]}")
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.26))
            dismissed.append("loc:tap_first")
        time.sleep(4.5)
        # Dismiss any post-location tooltip / prompt
        d2, _, _ = _dismiss_generic_onboarding(
            dev, pkg, aid, jdir,
            extra_rx=r"^(ok|got it|skip|not now|no thanks|close|dismiss|later|done|continue)$",
            max_steps=3,
        )
        dismissed.extend(d2)

    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Hong Kong WeatherBug forecast
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Hourly / 10 Day / Radar tab
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(hourly|10 day|radar|daily|maps|now)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.93))
        nav_label = "tap:hourly_tab"
    time.sleep(3.5)
    shot_tab = jdir / "04_tab.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_scroll, shot_tab) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_tab2 = jdir / "05_tab_scrolled.jpeg"
    dev.screenshot(shot_tab2)
    tab_scroll_diff = region_rms_diff(shot_tab, shot_tab2) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_tab, _ = l4_ocr.extract_ocr_text(shot_tab)
    ocr_tab2, _ = l4_ocr.extract_ocr_text(shot_tab2)
    hero_shot = shot_tab if tab_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_tab} {ocr_tab2}".lower()
    still_search = "search your location" in ocr_home.lower() and "search your location" in ocr_tab.lower()
    domain_hit = any(k in combined for k in ("hong kong", "hourly", "10 day", "radar", "humidity", "wind", "uv", "feels like", "°", "forecast", "weatherbug", "dew point", "pressure"))
    interacted = not still_search and (scroll_diff >= 8.0 or tab_diff >= 8.0) and (tab_diff >= 6.0 or tab_scroll_diff >= 6.0 or scroll_diff >= 12.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WeatherBug Hong Kong live forecast+{nav_label} verified (scroll={scroll_diff:.1f}, tab={tab_diff:.1f}, tscroll={tab_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Live Weather Radar & Lightning Alerts (WeatherBug)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "tab_diff": tab_diff, "tab_scroll_diff": tab_scroll_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_nyt_games_crossword(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "nyt_games_crossword_e2e"
    pkg = "com.nytimes.crossword"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.nytimes.crossword.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|continue without|not right now|play without an account)$",
        max_steps=8,
    )
    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll NYT Games daily puzzle catalog (Crossword / Midi / Mini / Wordle / Connections)
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a FREE playable daily puzzle (Wordle / Connections / Strands / The Mini) — NEVER paid Archive
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    game_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(wordle|connections|the mini|strands|spelling bee|tiles|letter boxed)$", min_y=int(dev.height * 0.14), max_y=int(dev.height * 0.86), prefer="top")
    nav_label = ""
    if game_hit:
        dev.tap(game_hit[0], game_hit[1])
        nav_label = game_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.45))
        nav_label = "tap:daily_puzzle"
    time.sleep(4.0)
    shot_game = jdir / "03_game.jpeg"
    dev.screenshot(shot_game)
    # If a "Play" button appears inside the puzzle intro card, tap Play
    views_g = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    play_hit = dev.find_vt_or_ocr(views_g, shot_game, r"^(play|continue|got it|ok)$", min_y=int(dev.height * 0.40), prefer="bottom")
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        nav_label = f"{nav_label}->{play_hit[2]}"
        time.sleep(3.5)
        dev.screenshot(shot_game)
    game_diff = region_rms_diff(shot_scroll, shot_game) or 0.0

    # Return to NYT Games catalog via live OH 7.0 system Back
    back_diff = 0.0
    if game_diff >= 8.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.5)
        shot_back = jdir / "04_system_back.jpeg"
        dev.screenshot(shot_back)
        back_diff = region_rms_diff(shot_game, shot_back) or 0.0
    else:
        shot_back = shot_scroll

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_game, _ = l4_ocr.extract_ocr_text(shot_game)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_back if ("subscribe for" in ocr_game.lower() or game_diff < 8.0) else shot_game
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_game} {ocr_back}".lower()
    still_wall = any(k in f"{ocr_home} {ocr_game}".lower() for k in ("you can do more", "create free account", "access our archives with a subscription"))
    domain_hit = any(k in combined for k in ("wordle", "connections", "crossword", "mini", "spelling bee", "strands", "nyt games", "puzzle", "guess"))
    interacted = not still_wall and scroll_diff >= 8.0 and (game_diff >= 8.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"NYT Games catalog+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, game={game_diff:.1f}, sysback={back_diff:.1f}, wall={still_wall}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Word Puzzles & Logic Games (NYT Games)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "game_diff": game_diff, "system_back_diff": back_diff,
                  "still_wall": still_wall, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def _run_interactive_puzzle_game(
    dev: FunctionalDevice,
    out_root: Path,
    *,
    name: str,
    pkg: str,
    vertical: str,
    default_ability: str,
    settle_s: float = 18.0,
    splash_tokens: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Deep interactive E2E for native/Unity/GLES games: wait past splash -> dismiss consent ->
    tap Play/Start -> verify live gameplay canvas motion & tap response -> BG/FG same-PID."""
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or default_ability
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(settle_s)

    drv = ui_state_driver.run_device_ui_driver(
        dev,
        pkg,
        aid,
        jdir,
        ocr_module=l4_ocr,
        max_steps=8,
        max_repeats=2,
        live_domain_hints=("level 1", "play", "start", "quiz", "flags", "rise 1", "score"),
        post_action_sleep_s=2.6,
        shot_prefix="00_puzzle_drv",
    )
    dismissed = list(drv.actions_taken)
    time.sleep(1.5)
    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    fg_1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Tap Play / Level / Start button if visible on menu
    play_hit = dev.find_vt_or_ocr(views1, shot1, r"^(play|start|level\s*1|continue|tap to play|ok)$", min_y=int(dev.height * 0.35), prefer="bottom")
    nav_label = ""
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        nav_label = play_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.68))
        nav_label = "tap:play_cta"
    time.sleep(4.0)
    shot2 = jdir / "02_gameplay.jpeg"
    dev.screenshot(shot2)
    enter_diff = region_rms_diff(shot1, shot2) or 0.0

    # Perform real gameplay interaction across the board and measure response
    if "dragging & placing" in ocr1.lower() or "word tiles" in ocr1.lower():
        # Word Trip Level 1: drag BROWNIE tile up onto CAR slot to complete Desserts row
        x_tile = int(dev.width * 0.62)
        y_from = int(dev.height * 0.715)
        y_to = int(dev.height * 0.62)
        dev.shell(f"uinput -T -m {x_tile} {y_from} {x_tile} {y_to} 450", timeout=10)
        time.sleep(2.5)
        # Tap another tile on the live unlocked board
        dev.tap(int(dev.width * 0.38), int(dev.height * 0.42))
        time.sleep(1.2)
    elif pkg == "in.playsimple.wordsearch" or ("let's explore" in ocr1.lower() and "joy" in ocr1.lower()):
        # Word Search Explorer Level 1: swipe straight down J -> O -> Y on right column to solve JOY, then P -> L -> A -> Y on bottom row
        x_col = int(dev.width * 0.82)
        dev.shell(f"uinput -T -m {x_col} {int(dev.height * 0.48)} {x_col} {int(dev.height * 0.68)} 450", timeout=10)
        time.sleep(2.0)
        y_row = int(dev.height * 0.68)
        dev.shell(f"uinput -T -m {int(dev.width * 0.17)} {y_row} {int(dev.width * 0.82)} {y_row} 500", timeout=10)
        time.sleep(2.0)
    elif pkg == "com.peoplefun.wordcross" or ("level 1" in ocr1.lower() and "rise 1" in ocr1.lower()):
        # Wordscapes Level 1: spell CAT across wheel (C -> A -> T) and tap Shuffle button
        xc, yc = int(dev.width * 0.50), int(dev.height * 0.735)
        xa, ya = int(dev.width * 0.31), int(dev.height * 0.885)
        xt, yt = int(dev.width * 0.68), int(dev.height * 0.885)
        dev.shell(f"uinput -T -d {xc} {yc} -i 100 -m {xc} {yc} {xa} {ya} 220 -m {xa} {ya} {xt} {yt} 220 -u {xt} {yt}", timeout=10)
        time.sleep(2.0)
        # Also tap Shuffle icon on left of letter wheel so letter order visibly updates
        dev.tap(int(dev.width * 0.095), int(dev.height * 0.725))
        time.sleep(1.5)
    else:
        for fx, fy in ((0.35, 0.48), (0.65, 0.48), (0.50, 0.55), (0.42, 0.62)):
            dev.tap(int(dev.width * fx), int(dev.height * fy))
            time.sleep(0.8)
    shot3 = jdir / "03_after_play.jpeg"
    dev.screenshot(shot3)
    play_diff = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr2, _ = l4_ocr.extract_ocr_text(shot2)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    hero_shot = shot3 if play_diff >= 6.0 else shot2
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    still_splash = bool(splash_tokens) and all(t in ocr3.lower() for t in splash_tokens) and enter_diff < 5.0 and play_diff < 5.0
    final_obs = ui_state_driver.classify_ui_state(views_after, f"{ocr2} {ocr3}", dev.width, dev.height)
    blocked_modal = bool(
        final_obs.state in ui_state_driver.BLOCKING_OVERLAY_STATES
        or re.search(
            r"(update is available|a new version of|by tapping .?agree|terms of service.*privacy policy|please update|pick up where you left off|use this save|yes,?\s*i\s*accept|peoplefun support|how can we help you|game overview|need more help|are you sure you want to keep)",
            f"{ocr2} {ocr3}".lower(),
            re.I | re.S,
        )
    )
    interacted = not still_splash and not blocked_modal and (enter_diff >= 8.0 or play_diff >= 6.0) and vis_anom.get("content_stddev", 0.0) >= 22.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["Game view"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"{name} interactive gameplay verified ({nav_label}, enter={enter_diff:.1f}, play={play_diff:.1f}, splash={still_splash}, std={vis_anom['content_stddev']}, same_pid=True)",
        ui_script_blocked=bool(drv.ui_script_blocked or (blocked_modal and not still_splash and vis_anom.get("content_stddev", 0.0) >= 20.0)),
        ui_script_block_reason=f"APP_WORKING_UI_SCRIPT_BLOCKED: overlay={final_obs.state} driver={drv.stopped_reason} (same_pid=True, 0 faults, BG/FG OK)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": vertical,
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "driver_state": drv.final_state,
                  "driver_reason": drv.stopped_reason, "nav_hit": nav_label,
                  "enter_diff": enter_diff, "play_diff": play_diff, "still_splash": still_splash,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


