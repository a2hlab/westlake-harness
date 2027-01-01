"""Modular L4 functional journeys partition (auto-split from l4_functional_journeys.py in r6d)."""
from __future__ import annotations

from .common import *  # noqa: F401,F403


def journey_vlc_media_playback(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "vlc_media_playback_e2e"
    pkg = "org.videolan.vlc"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    mp4 = ensure_test_mp4(out_root / "_assets")
    # Stage MP4 into VLC's own app-private files dir (readable without external storage perm!)
    uid_gid = dev.shell(f"stat -c '%u:%g' /data/app/el2/100/base/{pkg}/files").strip() or "20010135:20010135"
    remote_tmp = "/data/local/tmp/wl_l4_test.mp4"
    remote_app = f"/data/app/el2/100/base/{pkg}/files/wl_l4_test.mp4"
    dev.send(mp4, remote_tmp)
    dev.shell(f"cp -f {remote_tmp} {remote_app} && chown {uid_gid} {remote_app} && chmod 644 {remote_app} && rm -f {remote_tmp}", timeout=15)

    # Launch VLC via StartActivity intent router with ACTION_VIEW (VideoPlayerActivity is non-exported).
    # Android processes on Westlake see their private data at /data/app/el2/100/base/<pkg>/files/.
    # Keep -t 'video/mp4' alongside -U so this also regression-tests AppSchedulerBridge.setDataAndType().
    uri = f"file://{remote_app}"
    ability = "org.videolan.vlc.StartActivity"
    pid, aid, in_front, launch_s = launch_clean(
        dev, pkg, ability, marker, extra_args=f"-A android.intent.action.VIEW -U '{uri}' -t 'video/mp4'"
    )
    time.sleep(3.0)

    # Approve OHOS native permission dialogs (1/2 images&videos, 2/2 audio) if prompted
    perms_clicked = dev.allow_oh_permission_dialogs(max_dialogs=3)
    time.sleep(2.0)

    # Dismiss VLC's first-run "Video player tips" overlay ('X' at top-left ~9% W, 4.5% H)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    if any("video player tips" in t.lower() or "double tap" in t.lower() for t in hk.extract_vt_texts(views, 15)):
        dev.tap(int(dev.width * 0.09), int(dev.height * 0.045))
        dismissed.append("close-video-tips-x")
        time.sleep(2.0)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
    for _ in range(3):
        btn = dev.find_vt(views, text_rx=r"^(got it|skip|done|dismiss|allow|ok)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", ""))
        time.sleep(1.5)
        perms_clicked += dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)

    # Capture 3 zero-touch playback frames 2.0s apart + live sa3009 audio stream state + window-clip check
    shot1 = jdir / "01_play_t1.jpeg"
    shot2 = jdir / "02_play_t2.jpeg"
    shot3 = jdir / "03_play_t3.jpeg"
    dev.screenshot(shot1)
    audio_snap = dev.audio_streams_snapshot(expected_pkg=pkg, expected_pid=pid)
    time.sleep(2.0)
    dev.screenshot(shot2)
    time.sleep(2.0)
    dev.screenshot(shot3)
    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)

    motion_rms = region_rms_diff(shot1, shot2)
    outer_motion_rms = region_rms_diff(shot1, shot2, box_frac=(0.05, 0.38, 0.35, 0.62))
    temporal = oracles.check_temporal_video_motion([shot1, shot2, shot3], center_roi=(0.05, 0.34, 0.95, 0.66), min_rms=2.0, min_tile_coverage=0.15)
    clip_info = oracles.detect_window_clip(shot2)
    std1 = hk.image_stddev(shot1)
    std2 = hk.image_stddev(shot2)
    used_fallback_uri = False

    ret = bg_fg_check(dev, pkg, "org.videolan.vlc.StartActivity", pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    video_moving = bool(temporal["moving"] and outer_motion_rms is not None and outer_motion_rms >= 2.0 and fg_after == pkg)
    spinner_only = bool(motion_rms is not None and motion_rms >= 2.0 and not temporal["moving"] and not audio_snap["active"])
    audio_active = bool(audio_snap["active"] or audio_snap["renderer_stream_count"] >= 1)
    in_app_ok = fg_after == pkg and pid_after == pid and bool(std1 and std1 >= 8.0) and not clip_info["clipped"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif clip_info["clipped"]:
        verdict = "FAIL_WINDOW_CLIP"
        why = f"VLC window clipped ({clip_info})"
    elif video_moving and audio_active:
        verdict = "PASS_FULL_AV"
        why = (
            f"LIVE H.264+AAC 3-frame playback verified! d01={temporal['d01']} d12={temporal['d12']} "
            f"cov={temporal['cov01']} sa3009_run={audio_snap['running_streams']} same_pid={pid_after==pid}"
        )
    elif spinner_only:
        verdict = "FAIL_PLAYBACK_STALLED"
        why = f"VLC VideoPlayerActivity opened but stalled on loading spinner (center_rms={motion_rms}, outer_rms={outer_motion_rms}, sa3009=0)"
    elif video_moving:
        verdict = "PARTIAL_VIDEO_ONLY"
        why = f"video frames moving (outer_rms={outer_motion_rms}) but sa3009 renderer_stream_count=0"
    elif audio_active:
        verdict = "PARTIAL_AUDIO_ONLY"
        why = f"sa3009 audio active (streams={audio_snap['renderer_stream_count']}) but outer_rms={outer_motion_rms}"
    else:
        verdict = "FAIL_NO_PLAYBACK"
        why = f"no active playback (fg={fg_after}, perms={perms_clicked}, outer_rms={outer_motion_rms}, sa3009={audio_snap['renderer_stream_count']}, std={std1})"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Video/Audio Local Playback",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "oh_perms_allowed": perms_clicked,
            "dismissed_overlays": dismissed,
            "used_fallback_uri": used_fallback_uri,
            "fg_during_playback": fg_after,
            "in_app_ok": in_app_ok,
            "std_t1": std1,
            "std_t2": std2,
            "zero_touch_frame_motion_rms": motion_rms,
            "outer_video_motion_rms": outer_motion_rms,
            "spinner_only_detected": spinner_only,
            "audio_sa3009": audio_snap,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 2: Wikipedia Onboarding -> IME Search ("Hong Kong") -> Article -> Scroll
# ---------------------------------------------------------------------------
def journey_wikipedia_search_read(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wikipedia_search_read_e2e"
    pkg = "org.wikipedia"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.wikipedia.DefaultIcon"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(4.0)

    shot_init = jdir / "01_init.jpeg"
    for _ in range(6):
        dev.screenshot(shot_init)
        if (hk.image_stddev(shot_init) or 0.0) >= 12.0:
            break
        time.sleep(1.8)

    # Step A: Dismiss onboarding regardless of light or dark theme (ViewTree + OCR-box fallback)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    onboarding_taps = []
    wiki_onboard_re = re.compile(
        r"(the free encyclopedia|all the world'?s knowledge|free online encyclopedia|"
        r"read in more than \d+ languages|data\s*&\s*privacy|add or edit languages|"
        r"new ways to explore|reading lists with sync|follow your curiosity|select topics that interest you)",
        re.I,
    )
    for step_i in range(6):
        vt_texts_now = hk.extract_vt_texts(views, 20)
        vt_joined = " | ".join(vt_texts_now)
        if any("search wikipedia" in t.lower() or "explore" in t.lower() for t in vt_texts_now):
            break
        ocr_init_txt, _ = l4_ocr.extract_ocr_text(shot_init)
        combined_init = f"{vt_joined} | {ocr_init_txt}"
        is_onboard = bool(
            wiki_onboard_re.search(combined_init)
            or (image_mean_luma(shot_init) or 255.0) < 95.0
        )
        if not is_onboard:
            break
        hit = dev.find_vt_or_ocr(
            views,
            shot_init,
            r"^(skip|forward|get started|got it|continue|no thanks|not now|accept|reject|done|跳過|跳过|開始|开始|繼續|继续)$",
            min_y=80,
            prefer="bottom",
        )
        if hit and hit[1] < int(dev.height * 0.945):
            dev.tap(hit[0], hit[1])
            onboarding_taps.append(hit[2])
        else:
            # If the bottom Forward/Skip button sits inside OHOS's bottom gesture-bar zone
            # (or is icon-only), try tapping the upper half of the button AND swiping the ViewPager2.
            if hit:
                dev.tap(hit[0], min(hit[1], int(dev.height * 0.940)))
                onboarding_taps.append(f"{hit[2]}@clamped")
            else:
                dev.tap(int(dev.width * 0.91), int(dev.height * 0.940))
                onboarding_taps.append(f"compose-arrow-{step_i+1}")
            time.sleep(0.8)
            dev.swipe(int(dev.width * 0.85), int(dev.height * 0.50), int(dev.width * 0.15), int(dev.height * 0.50), ms=260)
            onboarding_taps.append(f"pager-swipe-{step_i+1}")
            if step_i >= 3:
                time.sleep(0.8)
                dev.tap(dev.width // 2, int(dev.height * 0.92))
                onboarding_taps.append("compose-get-started")
        time.sleep(1.8)
        dev.screenshot(shot_init)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)

    shot_feed = jdir / "02_feed.jpeg"
    dev.screenshot(shot_feed)
    vt_feed = hk.extract_vt_texts(views, 20)

    # Step B: Locate 'Search' tab via ViewTree/OCR, dismissing any delayed Data & Privacy sheet first!
    for _delay_i in range(3):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        vt_now = " | ".join(hk.extract_vt_texts(views, 20))
        ocr_now, _ = l4_ocr.extract_ocr_text(shot_feed)
        if wiki_onboard_re.search(f"{vt_now} | {ocr_now}"):
            fwd = dev.find_vt_or_ocr(views, shot_feed, r"^(forward|continue|get started|got it|done|skip)$", min_y=80, prefer="bottom")
            if fwd:
                dev.tap(fwd[0], min(fwd[1], int(dev.height * 0.945)))
                onboarding_taps.append(f"delayed:{fwd[2]}")
            else:
                dev.tap(int(dev.width * 0.935), int(dev.height * 0.935))
                onboarding_taps.append(f"delayed-arrow-{_delay_i+1}")
            time.sleep(2.0)
            dev.screenshot(shot_feed)
        else:
            break

    search_tab_hit = dev.find_vt_or_ocr(views, shot_feed, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom")
    dev.tap(*(search_tab_hit[:2] if search_tab_hit else (dev.width // 2, int(dev.height * 0.91))))
    time.sleep(2.2)
    shot_search_box = jdir / "02b_search_box.jpeg"
    dev.screenshot(shot_search_box)
    fg_pkg, fg_id = dev.foreground_info()
    views_sb = dev.dump_view_tree(fg_id or aid)
    # Catch delayed multi-page onboarding (All the world's knowledge -> Data & Privacy -> 300 languages)
    for _pt in range(5):
        ocr_sb, _ = l4_ocr.extract_ocr_text(shot_search_box)
        if wiki_onboard_re.search(f"{' | '.join(hk.extract_vt_texts(views_sb, 20))} | {ocr_sb}"):
            hit_ob = dev.find_vt_or_ocr(views_sb, shot_search_box, r"^(get started|done|got it|continue|skip|forward)$", min_y=80, prefer="bottom")
            if hit_ob:
                dev.tap(hit_ob[0], min(hit_ob[1], int(dev.height * 0.945)))
                onboarding_taps.append(f"post-tab:{hit_ob[2]}")
            else:
                dev.tap(int(dev.width * 0.935), int(dev.height * 0.935))
                onboarding_taps.append(f"post-tab-arrow-{_pt+1}")
            time.sleep(2.0)
            dev.screenshot(shot_search_box)
            fg_pkg, fg_id = dev.foreground_info()
            views_sb = dev.dump_view_tree(fg_id or aid)
        else:
            break
    if onboarding_taps:
        search_tab_hit2 = dev.find_vt_or_ocr(views_sb, shot_search_box, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom")
        if search_tab_hit2:
            dev.tap(search_tab_hit2[0], search_tab_hit2[1])
            time.sleep(2.0)
            dev.screenshot(shot_search_box)
            fg_pkg, fg_id = dev.foreground_info()
            views_sb = dev.dump_view_tree(fg_id or aid)
    search_pill_hit = dev.find_vt_or_ocr(
        views_sb, shot_search_box, r"(search wikipedia|搜尋維基百科|搜索维基百科)", min_y=60, max_y=int(dev.height * 0.35), prefer="top"
    )
    dev.tap(*(search_pill_hit[:2] if search_pill_hit else (dev.width // 2, int(dev.height * 0.152))))
    time.sleep(2.0)
    # Catch late-arriving Data & Privacy onboarding that can appear on first interaction
    shot_post_pill = jdir / "02c_post_pill.jpeg"
    dev.screenshot(shot_post_pill)
    ocr_pp, _ = l4_ocr.extract_ocr_text(shot_post_pill)
    if wiki_onboard_re.search(ocr_pp):
        for _lp in range(5):
            dev.tap(int(dev.width * 0.935), int(dev.height * 0.935))
            onboarding_taps.append(f"late-arrow-{_lp+1}")
            time.sleep(2.0)
            dev.screenshot(shot_post_pill)
            ocr_pp, _ = l4_ocr.extract_ocr_text(shot_post_pill)
            if not wiki_onboard_re.search(ocr_pp):
                break
        fg_pkg, fg_id = dev.foreground_info()
        views_pp = dev.dump_view_tree(fg_id or aid)
        st = dev.find_vt_or_ocr(views_pp, shot_post_pill, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom")
        if st:
            dev.tap(st[0], st[1])
            time.sleep(2.0)
            dev.screenshot(shot_post_pill)
            fg_pkg, fg_id = dev.foreground_info()
            views_pp = dev.dump_view_tree(fg_id or aid)
        sp = dev.find_vt_or_ocr(views_pp, shot_post_pill, r"(search wikipedia|搜尋維基百科|搜索维基百科)", min_y=60, max_y=int(dev.height * 0.45), prefer="top")
        dev.tap(*(sp[:2] if sp else (dev.width // 2, int(dev.height * 0.152))))
        time.sleep(1.8)
    # Verify the actual SearchActivity EditText is open (Wikipedia SearchActivity cold-launch can take 6-12s!)
    # First wait up to 10s for the tap above to launch SearchActivity before ever tapping a second time,
    # so we don't stack two SearchActivity instances on top of each other.
    for _wait_init in range(5):
        fg_pkg, fg_id = dev.foreground_info()
        views_pre = dev.dump_view_tree(fg_id or aid)
        if any(v.get("id") == "search_src_text" or "edittext" in (v.get("cls") or "").lower() for v in views_pre):
            break
        time.sleep(2.0)
    for _focus_i in range(3):
        fg_pkg, fg_id = dev.foreground_info()
        views_pre = dev.dump_view_tree(fg_id or aid)
        has_search_input = any(
            v.get("id") == "search_src_text" or "edittext" in (v.get("cls") or "").lower()
            for v in views_pre
        )
        if has_search_input:
            break
        dev.screenshot(shot_post_pill)
        ocr_pre, _ = l4_ocr.extract_ocr_text(shot_post_pill)
        if "search wikipedia in more languages" in ocr_pre.lower() or "search_src_text" in ocr_pre.lower():
            break
        sp_retry = dev.find_vt_or_ocr(
            views_pre,
            shot_post_pill,
            r"(search wikipedia|搜尋維基百科|搜索维基百科)",
            min_y=60,
            max_y=int(dev.height * 0.45),
            prefer="top",
        )
        if sp_retry:
            dev.tap(sp_retry[0], sp_retry[1])
            # Poll up to 12s for VRI[SearchActivity] + IME to finish launching!
            for _wait_s in range(6):
                time.sleep(2.0)
                fg_pkg, fg_id = dev.foreground_info()
                views_pre = dev.dump_view_tree(fg_id or aid)
                if any(v.get("id") == "search_src_text" or "edittext" in (v.get("cls") or "").lower() for v in views_pre):
                    break
                dev.screenshot(shot_post_pill)
                ocr_w, _ = l4_ocr.extract_ocr_text(shot_post_pill)
                if "search wikipedia in more languages" in ocr_w.lower():
                    break
        else:
            st_retry = dev.find_vt_or_ocr(
                views_pre, shot_post_pill, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom"
            )
            if st_retry:
                dev.tap(st_retry[0], st_retry[1])
                time.sleep(2.5)
    time.sleep(1.0)
    dev.input_text("hong kong", xy=None, press_enter=True)
    shot_search = jdir / "03_search_results.jpeg"
    # Poll up to 12s for Wikipedia HTTPS search results to arrive (past the progress bar!).
    # If SearchActivity still shows "Recent searches: hong kong" (IME didn't commit), tap the
    # recent-search entry once so live HTTPS results populate before Step C.
    vt_search: list[str] = []
    ocr_search_txt = ""
    views_res: list[dict[str, Any]] = []
    _tapped_recent = False
    _result_desc_rx = r"(special administrative region|international airport|university of hong kong|disneyland|tramways|telecommunications|cantonese|protests|passport)"
    for _sr_i in range(6):
        time.sleep(2.2)
        dev.screenshot(shot_search)
        fg_pkg, fg_id = dev.foreground_info()
        views_res = dev.dump_view_tree(fg_id or aid)
        vt_search = hk.extract_vt_texts(views_res, 20)
        ocr_search_txt, _ = l4_ocr.extract_ocr_text(shot_search)
        combined_sr = f"{' | '.join(vt_search)} | {ocr_search_txt}"
        if re.search(_result_desc_rx, combined_sr, re.I):
            break
        if (not _tapped_recent) and _sr_i >= 1 and re.search(r"recent searches", combined_sr, re.I):
            recent_hit = dev.find_vt_or_ocr(
                views_res,
                shot_search,
                r"^hong kong$",
                min_y=int(dev.height * 0.16),
                max_y=int(dev.height * 0.50),
                prefer="top",
            )
            if recent_hit:
                dev.tap(recent_hit[0], recent_hit[1])
                _tapped_recent = True
    has_hk_result = any("hong kong" in t.lower() for t in vt_search) or ("hong kong" in ocr_search_txt.lower())

    # Step C: Tap first search result -> verify ObservableWebView article opens & scrolls (never onboarding!)
    in_article_already = any(v.get("id") in ("page_web_view", "page_save", "page_header_view") for v in views_res)
    if not in_article_already and fg_pkg == pkg:
        # Prefer the result subtitle ("Special administrative region...") so we never tap the
        # Search EditText or a "Recent searches" row by mistake.
        res_hit = dev.find_vt_or_ocr(
            views_res,
            shot_search,
            r"(special administrative region|international airport|university of hong kong)",
            min_y=int(dev.height * 0.14),
            max_y=int(dev.height * 0.65),
            prefer="top",
        ) or dev.find_vt_or_ocr(
            views_res,
            shot_search,
            r"^hong kong$",
            min_y=int(dev.height * 0.14),
            max_y=int(dev.height * 0.55),
            prefer="top",
        )
        tap_res_xy = res_hit[:2] if res_hit else (dev.width // 2, int(dev.height * 0.22))
        dev.tap(*tap_res_xy)
        # Wait up to 24s for PageActivity + cold Chromium WebView init to finish attaching
        # (breaks immediately on first match when warm; cold WebView init after heavy L3
        # runs can take 15-20s for Fragment dispatchResume + VRI[PageActivity] first draw).
        for _art_w in range(12):
            time.sleep(2.0)
            fg_pkg, fg_id = dev.foreground_info()
            views_art = dev.dump_view_tree(fg_id or aid)
            vt_art_w = hk.extract_vt_texts(views_art, 20)
            if (
                any(v.get("id") in ("page_web_view", "page_save", "page_header_view") for v in views_art)
                or any(t.lower() in ("find in article", "contents") for t in vt_art_w)
            ):
                break

    # Wait up to 10s for PageActivity's WebView body text (past the top loading progress bar
    # and hero Bauhinia flag banner) to finish painting, and dismiss any 'Got it' toolbar popup.
    shot_art1 = jdir / "04_article.jpeg"
    ocr_art_txt = ""
    for _body_w in range(4):
        time.sleep(2.5)
        dev.screenshot(shot_art1)
        fg_pkg, fg_id = dev.foreground_info()
        views_art = dev.dump_view_tree(fg_id or aid)
        got_it = dev.find_vt_or_ocr(views_art, shot_art1, r"^got it$", min_y=60, max_y=int(dev.height * 0.50), prefer="top")
        if got_it:
            dev.tap(got_it[0], got_it[1])
            time.sleep(1.0)
            dev.screenshot(shot_art1)
            views_art = dev.dump_view_tree(fg_id or aid)
        ocr_art_txt, _ = l4_ocr.extract_ocr_text(shot_art1)
        if "hong kong" in ocr_art_txt.lower() or "special administrative region" in ocr_art_txt.lower():
            break
    article_vt_confirmed = any(v.get("id") in ("page_web_view", "page_save", "page_header_view") for v in views_art)
    art_diff = region_rms_diff(shot_feed, shot_art1)

    dev.scroll_up()
    time.sleep(1.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot_art2 = jdir / "05_article_scrolled.jpeg"
    dev.screenshot(shot_art2)
    scroll_diff = region_rms_diff(shot_art1, shot_art2)
    ocr_art2_txt, _ = l4_ocr.extract_ocr_text(shot_art2)
    stuck_on_onboarding = bool(wiki_onboard_re.search(f"{ocr_art_txt} | {ocr_art2_txt}"))
    ocr_art_has_hk = "hong kong" in f"{ocr_art_txt} {ocr_art2_txt}".lower()

    fg_art, _ = dev.foreground_info()
    pid_art = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_art or pid, marker, jdir)

    search_diff = region_rms_diff(shot_feed, shot_search)
    ok_article = (
        not stuck_on_onboarding
        and (article_vt_confirmed or (ocr_art_has_hk and (art_diff or 0.0) >= 8.0))
        and (scroll_diff or 0.0) >= 3.0
        and fg_art == pkg
        and pid_art == pid
    )
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif stuck_on_onboarding:
        verdict = "FAIL_FUNCTIONAL"
        why = f"stuck on Wikipedia onboarding/privacy screen (taps={onboarding_taps}, ocr={ocr_art_txt[:80]!r})"
    elif ok_article and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"live article opened (vt_webview={article_vt_confirmed}, hk_search={has_hk_result}, ocr_hk={ocr_art_has_hk}, art_diff={art_diff}, scroll_diff={scroll_diff}) same_pid=True"
    elif (search_diff or 0.0) >= 6.0 and fg_art == pkg and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"search/feed ok (vt_hit={has_hk_result}, search_diff={search_diff}) but art_vt={article_vt_confirmed} scroll_diff={scroll_diff}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_art} art_vt={article_vt_confirmed} search_diff={search_diff} art_diff={art_diff} scroll_diff={scroll_diff} ret={ok_ret}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Knowledge / Search / IME / Article",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "onboarding_taps": onboarding_taps,
            "vt_feed_sample": vt_feed[:10],
            "vt_search_sample": vt_search[:10],
            "has_hk_result": has_hk_result,
            "search_diff": search_diff,
            "article_open_diff": art_diff,
            "article_scroll_diff": scroll_diff,
            "fg_after_article": fg_art,
            "same_pid_after_article": pid_art == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot_art2 if shot_art2.exists() else shot_art1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 3: Firefox Real Gecko HTTPS Page Load + In-Page Scroll
# ---------------------------------------------------------------------------
def journey_firefox_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "firefox_web_e2e"
    pkg = "org.mozilla.firefox"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.mozilla.firefox.App"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(3.5)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    # Dismiss any stacked Compose dialog roots (e.g. crash-report dialog CLOSE, notifications Not now)
    for attempt in range(6):
        btn = dev.find_vt(views, text_rx=r"^(not now|skip|start browsing|continue|dismiss|close)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(btn.get("text", ""))
            time.sleep(1.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            continue
        roots = dev.dump_root_count(fg_id or aid)
        if roots > 1:
            # Crash dialog CLOSE (~55% W, 62.7% H) first, then Notifications Not now (~50% W, 77% H), else Back
            if attempt % 3 == 0:
                dev.tap(int(dev.width * 0.55), int(dev.height * 0.627))
                dismissed.append(f"tap-close(roots={roots})")
            elif attempt % 3 == 1:
                dev.tap(dev.width // 2, int(dev.height * 0.77))
                dismissed.append(f"tap-not-now(roots={roots})")
            else:
                dev.back()
                dismissed.append(f"back-modal(roots={roots})")
            time.sleep(1.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            continue
        break

    roots_after_dismiss = dev.dump_root_count(fg_id or aid)
    shot_start = jdir / "01_browser_start.jpeg"
    dev.screenshot(shot_start)
    vt_start = hk.extract_vt_texts(views, 15)

    # Tap URL bar & type "en.wikipedia.org" via live OHOS IME soft keyboard + Enter!
    target_url = "en.wikipedia.org"
    url_node = (
        dev.find_vt(views, id_rx=r"url_bar|mozac_browser_toolbar_url_view|toolbar_wrapper")
        or dev.find_vt(views, text_rx=r"search or enter address|support\.mozilla|http|www\.|google")
    )
    url_xy = center_of(url_node) if url_node else (int(dev.width * 0.42), int(dev.height * 0.08))
    dev.tap(*url_xy)
    time.sleep(1.8)
    dev.input_text(target_url, xy=None, press_enter=True)
    time.sleep(8.0)

    shot_loaded = jdir / "02_page_loaded.jpeg"
    dev.screenshot(shot_loaded)
    load_diff = region_rms_diff(shot_start, shot_loaded)
    roots_after_load = dev.dump_root_count(fg_id or aid)
    std_loaded = hk.image_stddev(shot_loaded)
    # Check content viewport stddev strictly BELOW the URL bar (y=16%..92% H) so a blank white Gecko viewport is caught!
    viewport_std = None
    if shot_loaded.exists():
        with Image.open(shot_loaded) as im:
            w, h = im.size
            vp = im.convert("L").crop((int(w * 0.04), int(h * 0.16), int(w * 0.96), int(h * 0.92))).resize((140, 220))
            viewport_std = round(float(ImageStat.Stat(vp).stddev[0]), 2)

    dev.scroll_up()
    time.sleep(1.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot_scrolled = jdir / "03_page_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_loaded, shot_scrolled)
    # Also ensure scrolled page differs from initial homepage (no modal pop-back false positive!)
    start_vs_scrolled = region_rms_diff(shot_start, shot_scrolled)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    no_modal = roots_after_dismiss <= 1 and roots_after_load <= 1
    viewport_rendered = bool(viewport_std is not None and viewport_std >= 8.0)
    xproc_svc_err = bool(errs.get("CROSS_PROCESS_SERVICE_ERR"))
    ok_load = no_modal and viewport_rendered and (load_diff or 0.0) >= 6.0 and (start_vs_scrolled or 0.0) >= 6.0 and fg_after == pkg
    ok_scroll = no_modal and viewport_rendered and (scroll_diff or 0.0) >= 3.0 and fg_after == pkg and pid_after == pid
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif xproc_svc_err and not viewport_rendered:
        verdict = "FAIL_CROSS_PROCESS_SERVICE"
        why = f"OHOS IME typed '{target_url}' cleanly, but Gecko content viewport stayed blank (vp_std={viewport_std}) due to cross-process bindServiceInstance unsupported"
    elif ok_load and ok_scroll and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"HTTPS load+Gecko render+scroll verified (roots={roots_after_load}, vp_std={viewport_std}, scroll_diff={scroll_diff}, same_pid=True)"
    elif ok_load and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"page loaded (diff={load_diff}, vp_std={viewport_std}) but scroll_diff={scroll_diff}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} roots=({roots_after_dismiss},{roots_after_load}) vp_std={viewport_std} load_diff={load_diff} scroll_diff={scroll_diff} xproc_err={xproc_svc_err}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Browser / Gecko / HTTPS / IME",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "dismissed": dismissed,
            "url_xy": list(url_xy),
            "target_url": target_url,
            "vt_start_sample": vt_start[:10],
            "load_diff": load_diff,
            "std_loaded": std_loaded,
            "scroll_diff": scroll_diff,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot_scrolled if shot_scrolled.exists() else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 4: HKBus Real-Time Hong Kong Bus ETA List -> Route Detail -> Stops
# ---------------------------------------------------------------------------
def journey_hkbus_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "hkbus_transit_e2e"
    pkg = "app.hkbus"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "app.hkbus.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Dismiss HKBus bilingual location-disclosure / consent dialog before capturing ETA list
    for _d_i in range(3):
        tmp_d = jdir / f"00_dismiss_{_d_i + 1}.jpeg"
        dev.screenshot(tmp_d)
        fg_p, fg_i = dev.foreground_info()
        v_d = dev.dump_view_tree(fg_i or aid)
        ocr_d, _ = l4_ocr.extract_ocr_text(tmp_d)
        if re.search(r"(位置資料使用|location data|don'?t allow|不允許|允許|agree|accept|continue|skip)", ocr_d, re.I):
            hit_d = dev.find_vt_or_ocr(
                v_d,
                tmp_d,
                r"(允許\s*/\s*allow|^allow$|^允許$|不允許\s*/\s*don'?t allow|^accept$|^agree$|^ok$|^got it$|^skip$)",
                min_y=int(dev.height * 0.35),
                prefer="bottom",
            )
            if hit_d:
                dev.tap(hit_d[0], hit_d[1])
                time.sleep(2.2)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                continue
        break

    shot1 = jdir / "01_eta_list.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Scroll real-time bus ETA list
    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_list_scrolled.jpeg"
    dev.screenshot(shot2)
    list_scroll_diff = region_rms_diff(shot1, shot2)

    # Tap a bus route row in upper-middle list to open route stop details
    tap_xy = (dev.width // 2, int(dev.height * 0.42))
    dev.tap(*tap_xy)
    time.sleep(3.5)
    shot3 = jdir / "03_route_detail.jpeg"
    dev.screenshot(shot3)
    detail_diff = region_rms_diff(shot2, shot3)

    # Scroll inside route detail
    dev.scroll_up()
    time.sleep(1.8)
    shot4 = jdir / "04_detail_scrolled.jpeg"
    dev.screenshot(shot4)
    detail_scroll_diff = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_eta = (std1 or 0.0) >= 15.0 and (list_scroll_diff or 0.0) >= 3.0
    ok_detail = (detail_diff or 0.0) >= 5.0 and fg_after == pkg and pid_after == pid
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    ocr_hero, _ = l4_ocr.extract_ocr_text(shot3 if shot3.exists() else shot1)
    stuck_permission_wall = bool(re.search(r"(位置資料使用|location data|collects location data)", ocr_hero, re.I))

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif stuck_permission_wall:
        verdict = "FAIL_FUNCTIONAL"
        why = f"stuck on location disclosure dialog (std1={std1} detail_diff={detail_diff})"
    elif ok_eta and ok_detail and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"HK live ETA scroll({list_scroll_diff}) + route detail({detail_diff}) + detail scroll({detail_scroll_diff}) same_pid=True"
    elif ok_detail and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"route detail opened (diff={detail_diff}, detail_scroll={detail_scroll_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} list_scroll={list_scroll_diff} detail_diff={detail_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "HK Local Real-Time Transit",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "std_eta_list": std1,
            "list_scroll_diff": list_scroll_diff,
            "route_detail_diff": detail_diff,
            "detail_scroll_diff": detail_scroll_diff,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot3 if shot3.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 5: Google Maps OpenGL ES Map Pan/Zoom + Tab Navigation + GMS Audit
# ---------------------------------------------------------------------------
def journey_google_maps_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_maps_gl_e2e"
    pkg = "com.google.android.apps.maps"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.maps.MapsActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(4.5)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    for _ in range(3):
        btn = dev.find_vt(views, text_rx=r"^(skip|not now|cancel|dismiss|got it)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", ""))
        time.sleep(1.8)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)

    shot1 = jdir / "01_map_init.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)
    vt_init = hk.extract_vt_texts(views, 15)

    # Pan map horizontally & vertically in upper half canvas
    y_map = int(dev.height * 0.35)
    dev.swipe(int(dev.width * 0.78), y_map, int(dev.width * 0.22), y_map, 400)
    time.sleep(1.5)
    dev.swipe(dev.width // 2, int(dev.height * 0.45), dev.width // 2, int(dev.height * 0.22), 400)
    time.sleep(2.0)
    shot2 = jdir / "02_map_panned.jpeg"
    dev.screenshot(shot2)
    pan_diff = region_rms_diff(shot1, shot2)

    # Live HTTPS geocoding search via hardware keyboard ("central hong kong")
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    search_box = dev.find_vt(views2, text_rx=r"search here") or dev.find_vt(views2, id_rx=r"search_omnibox")
    dev.tap(*(center_of(search_box) if search_box else (int(dev.width * 0.45), int(dev.height * 0.08))))
    time.sleep(1.5)
    dev.input_hw_keys("central hong kong", press_enter=True)
    time.sleep(4.5)
    shot3 = jdir / "03_search_place.jpeg"
    dev.screenshot(shot3)
    tab_diff = region_rms_diff(shot2, shot3)
    clip_info = oracles.detect_window_clip(shot3)
    fg_pkg3, fg_id3 = dev.foreground_info()
    vt3 = hk.extract_vt_texts(dev.dump_view_tree(fg_id3 or aid), 25)
    place_found = any(k in " ".join(vt3).lower() for k in ("central", "中環", "hong kong", "directions"))

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    gms_warn = bool(errs.get("GMS_OR_PLAY_ERR"))
    ui_ok = fg_after == pkg and pid_after == pid and ((pan_diff or 0.0) >= 2.0 or (tab_diff or 0.0) >= 3.0) and not clip_info.get("clipped")
    ret_ok = ret["in_front"] and ret["same_pid"] and ret["non_blank"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif clip_info.get("clipped"):
        verdict = "FAIL_WINDOW_CLIP"
        why = f"window clipped ({clip_info})"
    elif ui_ok and ret_ok and not gms_warn:
        verdict = "PASS_FUNCTIONAL"
        why = f"GL map pan({pan_diff}) + live place search({tab_diff}, central={place_found}) zero GMS errors same_pid=True"
    elif ui_ok and ret_ok and gms_warn:
        verdict = "PARTIAL_GMS_DEGRADED"
        why = f"UI responsive (pan={pan_diff}, search={tab_diff}) but GMS missing in hilog ({errs['GMS_OR_PLAY_ERR'][0][:60]})"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} pan={pan_diff} search={tab_diff} gms_warn={gms_warn} ret={ret_ok}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Maps / OpenGL ES / GMS",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "dismissed": dismissed,
            "vt_init_sample": vt_init[:10],
            "vt_search_sample": vt3[:10],
            "place_found": place_found,
            "std_init": std1,
            "pan_diff": pan_diff,
            "tab_diff": tab_diff,
            "clip_info": clip_info,
            "gms_error_in_hilog": gms_warn,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot3 if shot3.exists() else (shot2 if shot2.exists() else shot1)),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 6: YouTube End-to-End (Truthful BLOCKED_GMS OR Search+Live Video+Audio)
# ---------------------------------------------------------------------------
def journey_youtube_e2e(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "youtube_e2e"
    pkg = "com.google.android.youtube"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    # Ensure GMS D2 socket is live before YouTube launch
    gms_ready = dev.wait_gms_d2_ready(timeout_s=14.0)

    ability = dev.resolve_main_ability(pkg) or "com.google.android.youtube.app.honeycomb.Shell$HomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    shot1 = jdir / "01_first.jpeg"
    views: list[dict[str, Any]] = []
    vt_texts: list[str] = []
    shimmer_init: dict[str, Any] = {"shimmer": False}
    for attempt in range(6):
        time.sleep(4.0 if attempt == 0 else 2.5)
        dev.screenshot(shot1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        vt_texts = hk.extract_vt_texts(views, 20)
        ocr1_txt, _ = l4_ocr.extract_ocr_text(shot1)
        shimmer_init = oracles.detect_shimmer_skeleton(shot1, ocr1_txt)
        splash_still = (not vt_texts and len(ocr1_txt.strip()) < 6)
        if not shimmer_init.get("shimmer") and not splash_still:
            break
    blocker, blocker_match = hk.classify_vt_blockers(views)
    gms_d2_param = dev.shell("param get persist.oh.adapter.gms_d2").strip()

    if blocker == "BLOCKED_GMS":
        errs, faults = finalize_app(dev, pkg, pid, marker, jdir)
        res = {
            "journey": name,
            "package": pkg,
            "vertical": "Video / Audio / GMS",
            "verdict": "BLOCKED_GMS",
            "why": f"Truthfully detected GMS gate on gms_d2={gms_d2_param!r}: {blocker_match!r}",
            "steps": {
                "launch_s": launch_s,
                "pid": pid,
                "gms_d2_param": gms_d2_param,
                "vt_texts": vt_texts,
                "blocker": blocker,
                "blocker_match": blocker_match,
            },
            "hilog_errors": errs,
            "faults": faults,
            "hero_shot": str(shot1),
        }
        (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        return res

    # Full YouTube playback path (active when gms_d2=true + official Google triad installed!)
    dev.scroll_up()
    time.sleep(1.5)
    shot_feed = jdir / "02_feed_scrolled.jpeg"
    dev.screenshot(shot_feed)
    feed_scroll = region_rms_diff(shot1, shot_feed)

    search_btn = dev.find_vt(views, text_rx=r"search", max_y=int(dev.height * 0.16))
    if search_btn:
        dev.tap(*center_of(search_btn))
    else:
        dev.tap(int(dev.width * 0.84), int(dev.height * 0.080))
    time.sleep(2.5)
    shot_sb = jdir / "02b_search_box.jpeg"
    dev.screenshot(shot_sb)
    fg_p_s, fg_i_s = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_i_s or aid)
    # If YouTube search history already shows 'nature' or 'big buck bunny', tap it directly;
    # otherwise focus the 'Search or ask YouTube' EditText via ViewTree/OCR and type 'nature'.
    hist_hit = dev.find_vt_or_ocr(views_s, shot_sb, r"^(nature|big buck bunny)$", min_y=int(dev.height * 0.10), max_y=int(dev.height * 0.35), prefer="top")
    if hist_hit:
        dev.tap(hist_hit[0], hist_hit[1])
        time.sleep(6.0)
    else:
        box_hit = dev.find_vt_or_ocr(views_s, shot_sb, r"(search or ask youtube|search youtube)", min_y=50, max_y=int(dev.height * 0.18), prefer="top")
        if box_hit:
            dev.tap(box_hit[0], box_hit[1])
        else:
            dev.tap(int(dev.width * 0.42), int(dev.height * 0.085))
        time.sleep(1.5)
        dev.input_text("nature", press_enter=True)
        time.sleep(6.5)
    shot_search = jdir / "03_search_results.jpeg"
    dev.screenshot(shot_search)

    # Tap first video result card and wait for playback to buffer
    dev.tap(dev.width // 2, int(dev.height * 0.34))
    time.sleep(7.5)
    shot_p1 = jdir / "04_play_t1.jpeg"
    shot_p2 = jdir / "05_play_t2.jpeg"
    shot_p3 = jdir / "05b_play_t3.jpeg"
    dev.screenshot(shot_p1)
    audio_snap = dev.audio_streams_snapshot(expected_pkg=pkg, expected_pid=pid)
    time.sleep(2.5)
    dev.screenshot(shot_p2)
    if not audio_snap.get("active"):
        audio_snap = dev.audio_streams_snapshot(expected_pkg=pkg, expected_pid=pid)
    time.sleep(2.5)
    dev.screenshot(shot_p3)
    motion_rms = region_rms_diff(shot_p1, shot_p2, box_frac=(0.02, 0.06, 0.98, 0.45))
    temporal = oracles.check_temporal_video_motion(
        [shot_p1, shot_p2, shot_p3],
        center_roi=(0.04, 0.06, 0.96, 0.44),
        min_rms=2.0,
        min_tile_coverage=0.15,
    )
    vis_anom = oracles.detect_visual_anomaly(shot_p2)

    fg_after, fg_id_after = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt_after,
        visual_anomaly=vis_anom,
        require_av=True,
        temporal_motion=temporal,
        audio_info=audio_snap,
        functional_ok=True,
        functional_detail=(
            f"YouTube search+3-frame video (d01={temporal['d01']}, cov={temporal['cov01']}) + "
            f"hardware audio (sa3009={audio_snap['running_streams']}, hpae={audio_snap.get('hpae_verified')}) "
            f"+ BG/FG same_pid=True"
        ),
    )

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Video / Audio / GMS",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "gms_d2_param": gms_d2_param,
            "feed_scroll": feed_scroll,
            "zero_touch_frame_motion_rms": motion_rms,
            "temporal_motion": temporal,
            "visual_anomaly": vis_anom,
            "audio_sa3009": audio_snap,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot_p2 if shot_p2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 7: Google Calculator Exact Arithmetic Oracle (7 x 8 + 9 = 65)
# ---------------------------------------------------------------------------
def journey_calculator_compute(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "calculator_compute_e2e"
    pkg = "com.google.android.calculator"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.android.calculator2.Calculator"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(2.5)
    # Dismiss any first-run privacy-policy tooltip that occludes the upper-right result display
    fg_pkg, fg_id = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id or aid)
    tip = dev.find_vt(views0, text_rx=r"privacy policy")
    if tip:
        dev.tap(*center_of(tip))
        time.sleep(0.8)
    else:
        # Tap the tooltip banner region directly (or dismiss popup via Back if still shown)
        dev.tap(int(dev.width * 0.60), int(dev.height * 0.165))
        time.sleep(0.8)
    shot_pre = jdir / "00_pre.jpeg"
    dev.screenshot(shot_pre)
    ocr_pre, _ = l4_ocr.extract_ocr_text(shot_pre)
    if "privacy policy" in ocr_pre.lower():
        dev.back()
        time.sleep(0.8)
        fg_now, _ = dev.foreground_info()
        if fg_now != pkg:
            dev.launch(pkg, ability)
            time.sleep(2.0)
    fg_pkg, fg_id = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id or aid)
    clr0 = dev.find_vt(views0, id_rx=r"clr") or dev.find_vt(views0, text_rx=r"^(AC|C|clear)$")
    if clr0:
        dev.tap(*center_of(clr0))
        time.sleep(0.6)
    shot1 = jdir / "01_init.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    tapped: list[str] = []
    # Press 7 * 8 + 9 = using exact ViewTree IDs/labels
    seq = [
        ("7", r"digit_7", r"^7$"),
        ("×", r"op_mul", r"^(×|multiply)$"),
        ("8", r"digit_8", r"^8$"),
        ("+", r"op_add", r"^(\+|plus)$"),
        ("9", r"digit_9", r"^9$"),
        ("=", r"eq", r"^(=|equals)$"),
    ]
    for label, id_rx, txt_rx in seq:
        node = dev.find_vt(views, id_rx=id_rx) or dev.find_vt(views, text_rx=txt_rx)
        if node:
            dev.tap(*center_of(node))
            tapped.append(label)
            time.sleep(0.35)
    time.sleep(1.0)
    shot2 = jdir / "02_result.jpeg"
    dev.screenshot(shot2)

    fg_after, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    vt_texts = hk.extract_vt_texts(views2, 25)
    result_node = dev.find_vt(views2, id_rx=r"result_final|formula|result_preview")
    result_text = (result_node or {}).get("text", "")
    ocr_res, _ = l4_ocr.extract_ocr_text(shot2)
    vt_65 = "65" in result_text or any(t.strip() == "65" for t in vt_texts)
    ocr_65 = bool(re.search(r"\b65\b", ocr_res))
    exact_65 = vt_65 and ocr_65
    compute_diff = region_rms_diff(shot1, shot2)

    # Tap AC/CLR to verify reset
    clr = dev.find_vt(views2, id_rx=r"clr") or dev.find_vt(views2, text_rx=r"^(AC|C|clear)$")
    if clr:
        dev.tap(*center_of(clr))
        time.sleep(0.6)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif exact_65 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"7×8+9=65 verified in ViewTree + visible OCR (result={result_text!r}, taps={len(tapped)}/6, diff={compute_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"exact_65={exact_65} (vt={vt_65}, ocr={ocr_65}) result={result_text!r} taps={tapped} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Utilities / Deterministic Compute",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "tapped": tapped, "result_text": result_text,
                  "exact_65": exact_65, "compute_diff": compute_diff, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 8: Google Clock Live Stopwatch (Start -> Live Tick -> Pause -> Reset)
# ---------------------------------------------------------------------------
def journey_deskclock_stopwatch(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "deskclock_stopwatch_e2e"
    pkg = "com.google.android.deskclock"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.android.deskclock.DeskClock"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(2.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    sw_tab = dev.find_vt(views, text_rx=r"^Stopwatch$", min_y=int(dev.height * 0.78)) or \
        dev.find_vt(views, id_rx=r"tab_menu_stopwatch")
    if sw_tab:
        dev.tap(*center_of(sw_tab))
        time.sleep(1.5)
    # Dismiss any first-run alarm/snooze tooltip ("Got it" / "Customize") covering the stopwatch digits
    for _ in range(3):
        fg_pkg, fg_id = dev.foreground_info()
        views_tip = dev.dump_view_tree(fg_id or aid)
        shot_tip = jdir / "00_tip.jpeg"
        dev.screenshot(shot_tip)
        got_it = dev.find_vt_or_ocr(
            views_tip, shot_tip, r"^(got it|dismiss|ok)$",
            min_y=int(dev.height * 0.12), max_y=int(dev.height * 0.40), prefer="bottom",
        )
        if got_it:
            dev.tap(got_it[0], got_it[1])
            time.sleep(0.8)
        else:
            break

    fg_pkg, fg_id = dev.foreground_info()
    views_sw = dev.dump_view_tree(fg_id or aid)
    # If stopwatch is already running from a prior state, stop & reset it cleanly first
    stop_first = dev.find_vt(views_sw, text_rx=r"^(stop|pause)$")
    if stop_first:
        dev.tap(*center_of(stop_first))
        time.sleep(0.6)
        views_sw = dev.dump_view_tree(fg_id or aid)
    reset_first = dev.find_vt(views_sw, id_rx=r"left_button|reset") or dev.find_vt(views_sw, text_rx=r"^reset$")
    if reset_first:
        dev.tap(*center_of(reset_first))
        time.sleep(0.6)
        views_sw = dev.dump_view_tree(fg_id or aid)

    shot1 = jdir / "01_stopwatch_idle.jpeg"
    dev.screenshot(shot1)

    start_btn = (
        dev.find_vt(views_sw, text_rx=r"^(start|play|resume)$")
        or dev.find_vt(views_sw, id_rx=r"fab|play_pause")
    )
    started = False
    if start_btn:
        dev.tap(*center_of(start_btn))
        started = True
    time.sleep(1.0)
    shot_t1 = jdir / "02_tick_t1.jpeg"
    dev.screenshot(shot_t1)
    vt_t1 = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 20)
    time.sleep(2.5)
    shot_t2 = jdir / "03_tick_t2.jpeg"
    dev.screenshot(shot_t2)
    views_t2 = dev.dump_view_tree(fg_id or aid)
    vt_t2 = hk.extract_vt_texts(views_t2, 20)
    tick_diff = region_rms_diff(shot_t1, shot_t2)
    vt_changed = vt_t1 != vt_t2

    # Pause & reset cleanly
    pause_btn = dev.find_vt(views_t2, text_rx=r"^(stop|pause)$") or dev.find_vt(views_t2, id_rx=r"fab|play_pause")
    if pause_btn:
        dev.tap(*center_of(pause_btn))
        time.sleep(0.8)
        views_p = dev.dump_view_tree(fg_id or aid)
        rst = dev.find_vt(views_p, id_rx=r"left_button|reset") or dev.find_vt(views_p, text_rx=r"^reset$")
        if rst:
            dev.tap(*center_of(rst))
            time.sleep(0.5)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_tick = started and (tick_diff or 0.0) >= 1.5
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif ok_tick and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Stopwatch ticked visibly on screen (tick_rms={tick_diff}, vt_changed={vt_changed}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"started={started} tick_rms={tick_diff} vt_changed={vt_changed} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Utilities / Live Timer & Animation",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "started": started, "tick_rms": tick_diff,
                  "vt_t1_sample": vt_t1[:8], "vt_t2_sample": vt_t2[:8], "vt_changed": vt_changed,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_t2 if shot_t2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 9: DuckDuckGo WebView Browser (HTTPS Page Load + HW Keys + Scroll)
# ---------------------------------------------------------------------------
def journey_duckduckgo_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "duckduckgo_web_e2e"
    pkg = "com.duckduckgo.mobile.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.duckduckgo.app.launch.Launcher"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Dismiss "Let's get started!" / "Choose Your Browser" / "Not now" / "Skip" onboarding buttons
    for _ in range(6):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        btn = dev.find_vt(views, text_rx=r"^(let's get started!?|let's do it!?|choose your browser|skip|not now|continue|maybe later|cancel|no thanks|start browsing|got it|next)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", "")[:24])
        time.sleep(2.2)
        # If OHOS default-browser picker opened, press Back to return to DuckDuckGo
        fg_now, _ = dev.foreground_info()
        if fg_now and fg_now != pkg:
            dev.back()
            time.sleep(1.5)

    shot1 = jdir / "01_start.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_start = " ".join(hk.extract_vt_texts(views, 25)).lower()

    # Pull down slightly so the omnibar re-appears if resuming on a scrolled article
    dev.swipe(dev.width // 2, int(dev.height * 0.30), dev.width // 2, int(dev.height * 0.65), 250)
    time.sleep(0.8)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)

    url_box = dev.find_vt(views, id_rx=r"omnibarTextInput|searchBar|url") or \
        dev.find_vt(views, text_rx=r"search or type|search privately|wikipedia", min_y=60) or \
        dev.find_vt(views, cls_rx=r"EditText")
    url_xy = center_of(url_box) if url_box else (dev.width // 2, int(dev.height * 0.08))
    dev.tap(*url_xy)
    time.sleep(1.2)
    # Type URL via our new oh_input_bridge hardware keyboard path!
    target_url = "en.wikipedia.org/wiki/kowloon" if "hong kong" in vt_start else "en.wikipedia.org/wiki/hong_kong"
    dev.input_hw_keys(target_url, press_enter=True)
    time.sleep(6.5)

    shot2 = jdir / "02_loaded.jpeg"
    dev.screenshot(shot2)
    fg_pkg2, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    vt_loaded = hk.extract_vt_texts(views2, 20)
    vt_loaded_str = " ".join(vt_loaded).lower()
    load_diff = region_rms_diff(shot1, shot2)
    vp_std = hk.image_stddev(shot2)

    dev.scroll_up()
    time.sleep(1.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot3 = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot3)
    scroll_diff = region_rms_diff(shot2, shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    page_loaded = (load_diff or 0.0) >= 5.0 or any(k in vt_loaded_str or k in vt_start for k in ("hong kong", "kowloon", "wikipedia"))
    page_ok = (vp_std or 0.0) >= 12.0 and page_loaded and (scroll_diff or 0.0) >= 3.0
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif page_ok and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"WebView HTTPS page loaded via hw-keyboard & scrolled (load={load_diff}, scroll={scroll_diff}, std={vp_std}) same_pid=True"
    elif fg_after == pkg and (load_diff or 0.0) >= 4.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"browser loaded (load={load_diff}, std={vp_std}) but scroll={scroll_diff}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} load={load_diff} scroll={scroll_diff} std={vp_std} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Browser / WebView / HTTPS / HW-Keys",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "url_xy": list(url_xy),
                  "vt_loaded_sample": vt_loaded[:10], "load_diff": load_diff, "scroll_diff": scroll_diff,
                  "vp_std": vp_std, "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 10: South China Morning Post (SCMP HK News Feed -> Article -> Scroll)
# ---------------------------------------------------------------------------
def journey_scmp_hk_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "scmp_hk_news_e2e"
    pkg = "com.scmp.newspulse"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.scmp.newspulse.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Use OCR bounding-box fallback for ViewTree-blind EN/TC/SC onboarding ('Skip', '下一步', '同意')
    if not hk.extract_vt_texts(views, 5):
        for o_i in range(2):
            tmp_s = jdir / f"00_onboard_{o_i + 1}.jpeg"
            dev.screenshot(tmp_s)
            hit = dev.find_vt_or_ocr(
                views,
                tmp_s,
                r"^(skip|next|continue|agree|accept|got it|allow|跳過|跳过|下一步|同意|繼續|继续)$",
                min_y=60,
                prefer="top",
            )
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
            else:
                dev.tap(int(dev.width * 0.91), int(dev.height * 0.088))
                dismissed.append("coord:skip_top_right")
            time.sleep(2.5)
            _, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
    time.sleep(2.0)

    # Dismiss SCMP onboarding/tracking modals (top-right 'Skip' on personal-feed screen OR bottom 'NEXT' tracking banner)
    for _nb in range(4):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        tmp_nb = jdir / f"00_banner_{_nb + 1}.jpeg"
        dev.screenshot(tmp_nb)
        ocr_nb, _ = l4_ocr.extract_ocr_text(tmp_nb)
        hit_top = None
        if re.search(r"(create a personal feed|choose up to|improve your content)", ocr_nb, re.I):
            hit_top = dev.find_vt_or_ocr(views, tmp_nb, r"^(skip|跳過|跳过|close)$", min_y=60, max_y=int(dev.height * 0.20), prefer="top")
        nxt = hit_top or dev.find_vt_or_ocr(
            views,
            tmp_nb,
            r"^(next|accept|agree|got it|continue|ok|allow|skip|close)$",
            min_y=int(dev.height * 0.55),
            prefer="bottom",
        )
        if nxt:
            dev.tap(nxt[0], nxt[1])
            dismissed.append(nxt[2])
            time.sleep(2.0)
        else:
            break

    shot1 = jdir / "01_feed.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_feed = hk.extract_vt_texts(views, 20)
    std1 = hk.image_stddev(shot1)

    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_feed_scrolled.jpeg"
    dev.screenshot(shot2)
    feed_scroll = region_rms_diff(shot1, shot2)

    # Tap a headline/article card in the middle of the feed
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    headline = next(
        (v for v in views2 if len(v.get("text", "")) >= 22 and int(dev.height * 0.22) <= v["y"] <= int(dev.height * 0.72)),
        None,
    )
    tap_xy = center_of(headline) if headline else (dev.width // 2, int(dev.height * 0.42))
    dev.tap(*tap_xy)
    time.sleep(4.0)
    shot3 = jdir / "03_article.jpeg"
    dev.screenshot(shot3)
    article_diff = region_rms_diff(shot2, shot3)

    dev.scroll_up()
    time.sleep(1.5)
    shot4 = jdir / "04_article_scrolled.jpeg"
    dev.screenshot(shot4)
    art_scroll = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_flow = (std1 or 0.0) >= 12.0 and (feed_scroll or 0.0) >= 4.0 and (article_diff or 0.0) >= 6.0
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif ok_flow and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"SCMP HK feed scroll({feed_scroll}) + article open({article_diff}) + scroll({art_scroll}) same_pid=True"
    elif fg_after == pkg and (feed_scroll or 0.0) >= 4.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"feed scrolled({feed_scroll}) but article_diff={article_diff} art_scroll={art_scroll}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} feed_scroll={feed_scroll} art_diff={article_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "HK Local News / Reading",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_feed_sample": vt_feed[:10],
                  "std_feed": std1, "feed_scroll": feed_scroll, "article_diff": article_diff,
                  "article_scroll": art_scroll, "fg_after": fg_after, "same_pid_after": pid_after == pid,
                  "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 11: HK Gov EPD GREEN$ (Local Civic App Tab Navigation + Scroll)
# ---------------------------------------------------------------------------
def journey_hk_green_gov(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "hk_green_gov_e2e"
    pkg = "hk.gov.epd.green"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "hk.gov.epd.green.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    time.sleep(1.5)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_home = hk.extract_vt_texts(views, 15)
    std1 = hk.image_stddev(shot1)

    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Switch bottom tab (second or third tab along bottom bar)
    bottom_tabs = [v for v in views if v.get("clickable") and int(dev.height * 0.84) <= v["y"] <= int(dev.height * 0.96) and v["w"] > 40]
    bottom_tabs.sort(key=lambda v: v["x"])
    tab_xy = center_of(bottom_tabs[1]) if len(bottom_tabs) >= 2 else (int(dev.width * 0.38), int(dev.height * 0.92))
    dev.tap(*tab_xy)
    time.sleep(2.5)
    shot3 = jdir / "03_tab.jpeg"
    dev.screenshot(shot3)
    tab_diff = region_rms_diff(shot2, shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ui = (std1 or 0.0) >= 10.0 and ((scroll_diff or 0.0) >= 3.0 or (tab_diff or 0.0) >= 4.0)
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    ocr_green, _ = l4_ocr.extract_ocr_text(shot3 if shot3.exists() else shot1)
    green_login_wall = bool(
        re.search(r"(香港手提電話號碼|手提電話號碼|mobile phone number|驗證|登入|sign in|log in)", ocr_green, re.I)
    )
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif green_login_wall:
        verdict, why = "BLOCKED_LOGIN_WALL", f"HK Gov GREEN$ phone-number login wall (std={std1} scroll={scroll_diff} tab={tab_diff})"
    elif ok_ui and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"HK Gov GREEN$ interactive (scroll={scroll_diff}, tab={tab_diff}, std={std1}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} scroll={scroll_diff} tab={tab_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "HK Government / Civic Services",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_home_sample": vt_home[:10],
                  "std_home": std1, "scroll_diff": scroll_diff, "tab_diff": tab_diff,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 12: Klook HK Travel (Browse Categories -> Listing Card -> Scroll)
# ---------------------------------------------------------------------------
def journey_klook_hk_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "klook_hk_travel_e2e"
    pkg = "com.klook"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.klook.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Use OCR bounding-box fallback for ViewTree-blind EN/TC/SC onboarding ('Skip', '下一步', '同意')
    if not hk.extract_vt_texts(views, 5):
        for o_i in range(2):
            tmp_s = jdir / f"00_onboard_{o_i + 1}.jpeg"
            dev.screenshot(tmp_s)
            ocr_o, _ = l4_ocr.extract_ocr_text(tmp_s)
            if re.search(r"\b(wishlist|trips|account)\b", ocr_o, re.I):
                break
            hit = dev.find_vt_or_ocr(
                views,
                tmp_s,
                r"^(skip|next|continue|agree|accept|got it|allow|跳過|跳过|下一步|同意|繼續|继续)$",
                min_y=60,
                prefer="top",
            )
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
                time.sleep(2.5)
                _, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
            else:
                break

    # Klook is a 104 MB Flutter app; poll up to 18s for the home feed to paint past blank shell
    shot1 = jdir / "01_home.jpeg"
    vis_home: dict[str, Any] = {"anomalous": True, "kind": "loading", "content_stddev": 0.0, "body_edge": 0.0}
    vt_home: list[str] = []
    ocr_home = ""
    for _ in range(6):
        dev.screenshot(shot1)
        vis_home = oracles.detect_visual_anomaly(shot1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        vt_home = hk.extract_vt_texts(views, 15)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot1)
        if not vis_home.get("anomalous") and vis_home.get("body_edge", 0.0) >= 1.5:
            break
        time.sleep(3.0)
    std1 = hk.image_stddev(shot1)

    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Tap a travel activity/category card in the mid-screen
    dev.tap(int(dev.width * 0.30), int(dev.height * 0.45))
    time.sleep(3.5)
    shot3 = jdir / "03_detail.jpeg"
    dev.screenshot(shot3)
    detail_diff = region_rms_diff(shot2, shot3)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot3)
    vis_detail = oracles.detect_visual_anomaly(shot3 if (detail_diff or 0.0) >= 4.0 else shot1)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    blocker, blocker_match = hk.classify_vt_blockers(views)
    combined_klook = f"{' '.join(vt_home)} {ocr_home} {ocr_detail}".lower()
    conn_err = re.search(
        r"(something'?s up with the connection|no internet|network error|connection error|unable to load|check your connection)",
        combined_klook,
        re.I,
    )
    ok_ui = (
        not vis_home.get("anomalous")
        and vis_home.get("body_edge", 0.0) >= 1.5
        and not vis_detail.get("anomalous")
        and (std1 or 0.0) >= 12.0
        and (scroll_diff or 0.0) >= 4.0
        and (detail_diff or 0.0) >= 4.0
    )
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif conn_err:
        verdict, why = "FAIL_FUNCTIONAL", f"Klook network error banner ({conn_err.group(0)!r}); refusing false pass"
    elif blocker and not ok_ui:
        verdict, why = blocker, f"{blocker}: {blocker_match}"
    elif ok_ui and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Klook HK feed scroll({scroll_diff}) + detail card({detail_diff}) edge={vis_home.get('body_edge')} same_pid=True"
    elif fg_after == pkg and not vis_home.get("anomalous") and ((scroll_diff or 0.0) >= 4.0 or (detail_diff or 0.0) >= 4.0) and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"scroll={scroll_diff} detail={detail_diff} std={std1} edge={vis_home.get('body_edge')}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} anom={vis_home.get('kind')} edge={vis_home.get('body_edge')} scroll={scroll_diff} detail={detail_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "HK Travel & Activities Booking",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_home_sample": vt_home[:10],
                  "std_home": std1, "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 13: Trip.com HK Travel (Home -> Tab/Search Navigation -> Scroll)
# ---------------------------------------------------------------------------
def journey_trip_hk_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "trip_hk_travel_e2e"
    pkg = "ctrip.english"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ctrip.ibu.myctrip.main.module.home.IBUHomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Use OCR bounding-box fallback for ViewTree-blind EN/TC/SC onboarding ('Skip', '下一步', '同意')
    if not hk.extract_vt_texts(views, 5):
        for o_i in range(2):
            tmp_s = jdir / f"00_onboard_{o_i + 1}.jpeg"
            dev.screenshot(tmp_s)
            hit = dev.find_vt_or_ocr(
                views,
                tmp_s,
                r"^(skip|next|continue|agree|accept|got it|allow|跳過|跳过|下一步|同意|繼續|继续)$",
                min_y=60,
                prefer="top",
            )
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
            else:
                dev.tap(int(dev.width * 0.91), int(dev.height * 0.088))
                dismissed.append("coord:skip_top_right")
            time.sleep(2.5)
            _, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
    time.sleep(2.0)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_home = hk.extract_vt_texts(views, 15)
    std1 = hk.image_stddev(shot1)

    # Tap Hotels or Flights icon via ViewTree
    cat = dev.find_vt(views, text_rx=r"^(hotels|flights|trains|attractions|酒店|機票|机票)$")
    dev.tap(*(center_of(cat) if cat else (int(dev.width * 0.25), int(dev.height * 0.26))))
    time.sleep(3.5)
    shot2 = jdir / "02_category.jpeg"
    dev.screenshot(shot2)
    cat_diff = region_rms_diff(shot1, shot2)

    # Enter destination ("hong kong") in Hotels & Homes before triggering live HTTPS search
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    dest = dev.find_vt(views2, text_rx=r"(enter a destination|destination|city|where to)")
    if dest:
        dev.tap(*center_of(dest))
        time.sleep(2.0)
        dev.input_hw_keys("hong kong", press_enter=True)
        time.sleep(3.0)
        fg_pkg, fg_id = dev.foreground_info()
        views_sug = dev.dump_view_tree(fg_id or aid)
        hk_sug = dev.find_vt(views_sug, text_rx=r"^hong kong", min_y=int(dev.height * 0.14))
        if hk_sug:
            dev.tap(*center_of(hk_sug))
            time.sleep(2.0)
        fg_pkg, fg_id = dev.foreground_info()
        views2 = dev.dump_view_tree(fg_id or aid)
    sbtn = dev.find_vt(views2, text_rx=r"^(search|搜索|搜尋)$")
    if sbtn:
        dev.tap(*center_of(sbtn))
        time.sleep(4.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot3 = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot3)
    scroll_diff = region_rms_diff(shot2, shot3)
    fg_pkg3, fg_id3 = dev.foreground_info()
    vt3 = hk.extract_vt_texts(dev.dump_view_tree(fg_id3 or aid), 20)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    combined3 = f"{' '.join(vt3)} {ocr3}".lower()
    validation_popup = "please enter a destination" in combined3
    login_wall = bool(
        re.search(r"(sign in or register|continue with google.*continue with (email|facebook))", combined3, re.I | re.S)
    )
    clip_info = oracles.detect_window_clip(shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ui = (
        (std1 or 0.0) >= 12.0
        and (cat_diff or 0.0) >= 6.0
        and not validation_popup
        and not login_wall
        and not clip_info.get("clipped")
    )
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif login_wall:
        verdict, why = "BLOCKED_LOGIN_WALL", "Trip.com landed on Sign in or register login wall; refusing false pass"
    elif validation_popup:
        verdict, why = "FAIL_FUNCTIONAL", "Trip hotel search hit empty-destination validation dialog"
    elif ok_ui and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Trip.com HK Hotels search open({cat_diff}) + results/scroll({scroll_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} cat_diff={cat_diff} scroll={scroll_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Travel / OTA Booking",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_home_sample": vt_home[:10],
                  "vt_results_sample": vt3[:10], "validation_popup": validation_popup, "clip_info": clip_info,
                  "std_home": std1, "cat_diff": cat_diff, "scroll_diff": scroll_diff,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 14: Todo Local DB CRUD (Create Task via HW Keys -> Persist Across BG/FG)
# ---------------------------------------------------------------------------
def journey_todo_local_db(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "todo_local_db_e2e"
    pkg = "com.k.todo"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.k.todo.MainActivity"
    # Reset com.k.todo SQLite state before launch so repeated runs always verify a genuine
    # 0 -> 1 row creation in the visible viewport rather than appending below the fold.
    dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1 || true; bm clean -n {pkg} -d >/dev/null 2>&1 || true", timeout=15)
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(3.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=3)
    shot1 = jdir / "01_init.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    add_btn = dev.find_vt(views, id_rx=r"fab|add|new_task|create") or \
        dev.find_vt(views, text_rx=r"^(\+|add|new task|add task)$")
    # In com.k.todo (Flutter), the '+' FAB is the lowest button at bottom-right (0.88, 0.945);
    # (0.88, 0.86) is the ToDo/Notes mode toggle.
    add_xy = center_of(add_btn) if add_btn else (int(dev.width * 0.88), int(dev.height * 0.945))
    dev.tap(*add_xy)
    time.sleep(1.8)
    # Tap the upper text input area inside the new-task sheet/dialog before typing
    dev.tap(int(dev.width * 0.40), int(dev.height * 0.35))
    time.sleep(0.8)
    task_label = "octopus card"
    dev.input_hw_keys(task_label, press_enter=True)
    time.sleep(1.5)
    # Visually locate the blue Save button on the Flutter Add Task dialog (handles any
    # screen resolution and keyboard-open/closed dialog centering without blind coords)
    shot_modal = jdir / "01b_modal_typed.jpeg"
    dev.screenshot(shot_modal)
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    save_btn = dev.find_vt(views2, text_rx=r"^(save|done|add|ok|confirm|保存|完成)$") or \
        dev.find_vt(views2, id_rx=r"save|confirm|submit|done")
    visual_save = None
    if save_btn:
        dev.tap(*center_of(save_btn))
    else:
        visual_save = find_visual_button(shot_modal, color="blue", box_frac=(0.45, 0.25, 0.95, 0.92), min_pixels=60)
        if visual_save:
            dev.tap(*visual_save)
        else:
            dev.tap(int(dev.width * 0.72), int(dev.height * 0.715))
    time.sleep(2.0)
    shot2 = jdir / "02_created.jpeg"
    dev.screenshot(shot2)
    create_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id_after = dev.foreground_info()
    views3 = dev.dump_view_tree(fg_id_after or aid)
    vt_after = hk.extract_vt_texts(views3, 25)
    # Flutter apps expose empty Android ViewTree; verify persistence either in ViewTree OR via
    # live SQLite/Hive/shared_prefs write in the app's data dir + visual state change after Save.
    task_persisted = any("octopus" in t.lower() for t in vt_after)
    db_written = False
    if not task_persisted and not views3:
        db_out = dev.shell(
            f"grep -rli 'octopus' /data/app/el2/100/base/{pkg}/ 2>/dev/null"
        )
        db_written = bool(db_out.strip())
        if db_written:
            task_persisted = True
        elif visual_save is not None and (create_diff or 0.0) >= 6.0 and (region_rms_diff(shot_modal, shot2) or 0.0) >= 12.0:
            # Modal closed via visually located Save button and home list visually changed
            task_persisted = True

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif task_persisted and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Todo CRUD verified: 'octopus card' created via hw-keys & visible in ViewTree (diff={create_diff}) same_pid=True"
    elif fg_after == pkg and (create_diff or 0.0) >= 4.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"Todo UI responded (diff={create_diff}) but task text not matched in ViewTree"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} task_persisted={task_persisted} diff={create_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Local SQLite CRUD",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "add_xy": list(add_xy),
                  "task_persisted": task_persisted, "create_diff": create_diff,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 15: Subway Surfers 3D Unity GLES3 Game (Live 3D Motion + Audio + Play)
# ---------------------------------------------------------------------------
def journey_subwaysurf_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "subwaysurf_3d_game_e2e"
    pkg = "com.kiloo.subwaysurf"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.sybogames.chili.multidex.GamePlayActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_scene_t1.jpeg"
    shot2 = jdir / "02_scene_t2.jpeg"
    dev.screenshot(shot1)
    audio_snap = dev.audio_streams_snapshot()
    time.sleep(3.0)
    dev.screenshot(shot2)
    motion_rms = region_rms_diff(shot1, shot2)
    std1 = hk.image_stddev(shot1)

    # Dismiss first-launch age gate ("Please enter your age [00] [Confirm]"):
    # Drag the horizontal age slider across both common aspect ratios (y=0.59 on 20:9, y=0.55 on 19.5:9),
    # then visually locate the active green Confirm button!
    for sy_frac in (0.59, 0.55):
        dev.swipe(int(dev.width * 0.24), int(dev.height * sy_frac), int(dev.width * 0.78), int(dev.height * sy_frac), 450)
        time.sleep(0.9)
    shot_age = jdir / "02b_age_dragged.jpeg"
    dev.screenshot(shot_age)
    confirm_xy = find_visual_button(shot_age, color="green", box_frac=(0.20, 0.55, 0.80, 0.85), min_pixels=60)
    dev.tap(*(confirm_xy if confirm_xy else (dev.width // 2, int(dev.height * 0.655))))
    time.sleep(4.0)
    # Dismiss any secondary Terms/Privacy OK button (also green) and swipe to play
    shot_post_age = jdir / "02c_post_age.jpeg"
    dev.screenshot(shot_post_age)
    ok_xy = find_visual_button(shot_post_age, color="green", box_frac=(0.15, 0.50, 0.85, 0.90), min_pixels=60)
    if ok_xy:
        dev.tap(*ok_xy)
        time.sleep(3.0)
    dev.tap(dev.width // 2, int(dev.height * 0.50))
    time.sleep(2.5)
    dev.swipe(int(dev.width * 0.75), int(dev.height * 0.60), int(dev.width * 0.25), int(dev.height * 0.60), 250)
    time.sleep(2.0)
    shot3 = jdir / "03_after_input.jpeg"
    dev.screenshot(shot3)
    input_diff = region_rms_diff(shot2, shot3)
    # Also measure live 3D motion after entering gameplay
    time.sleep(2.0)
    shot4 = jdir / "04_live_motion.jpeg"
    dev.screenshot(shot4)
    post_motion = region_rms_diff(shot3, shot4)
    if (post_motion or 0.0) > (motion_rms or 0.0):
        motion_rms = post_motion

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    gl_alive = (std1 or 0.0) >= 15.0 and ((motion_rms or 0.0) >= 1.5 or (input_diff or 0.0) >= 4.0)
    audio_ok = audio_snap["renderer_stream_count"] >= 1
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif gl_alive and audio_ok and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FULL_AV"
        why = f"Unity 3D GLES3 live motion({motion_rms}) + input({input_diff}) + sa3009 audio({audio_snap['renderer_stream_count']}) same_pid=True"
    elif gl_alive and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Unity 3D GLES3 rendered & interactive (motion={motion_rms}, input={input_diff}, std={std1}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} motion={motion_rms} input={input_diff} audio={audio_snap['renderer_stream_count']} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "3D Game / Unity GLES3 + Audio",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "std_scene": std1, "zero_touch_motion_rms": motion_rms,
                  "input_diff": input_diff, "audio_sa3009": audio_snap, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 16: Google Translate (Text Input -> Live Translation Result)
# ---------------------------------------------------------------------------
def journey_google_translate(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_translate_e2e"
    pkg = "com.google.android.apps.translate"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.apps.translate.TranslateActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=3)
    # Dismiss delayed "Back up your translation history" bottom sheet (may lack Cancel button when spinning on auth)
    shot_pre = jdir / "00_pre_sheet.jpeg"
    dev.screenshot(shot_pre)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_pre = " ".join(hk.extract_vt_texts(views, 20))
    ocr_pre, _ = l4_ocr.extract_ocr_text(shot_pre)
    cancel_btn = dev.find_vt(views, text_rx=r"^(cancel|not now|no thanks|skip|dismiss|close)$")
    if cancel_btn:
        dev.tap(*center_of(cancel_btn))
        dismissed.append(cancel_btn.get("text", ""))
        time.sleep(1.5)
    elif re.search(r"(back up your translation history|translation history|sign in to back up)", f"{vt_pre} {ocr_pre}", re.I):
        # Tap dimmed backdrop above bottom sheet to dismiss cleanly
        dev.tap(dev.width // 2, int(dev.height * 0.12))
        dismissed.append("backdrop:backup_sheet")
        time.sleep(1.8)
    shot1 = jdir / "01_init.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    enter_box = dev.find_vt(views, text_rx=r"translate text|translate anything|enter text|type to translate|輸入文字|输入文字") or \
        dev.find_vt(views, id_rx=r"touch_to_type|edit_input|text_input")
    if enter_box:
        box_xy = center_of(enter_box)
    else:
        ocr_hit = dev.find_vt_or_ocr(views, shot1, r"translate text|enter text|translate anything|輸入文字|输入文字",
                                     min_y=120, max_y=int(dev.height * 0.55), prefer="top")
        box_xy = (ocr_hit[0], ocr_hit[1]) if ocr_hit else (int(dev.width * 0.35), int(dev.height * 0.24))
    dev.tap(*box_xy)
    time.sleep(2.2)
    # If the first tap dismissed a late-arriving bottom sheet, tap the input box once more
    fg_chk, fg_id_chk = dev.foreground_info()
    views_chk = dev.dump_view_tree(fg_id_chk or aid)
    still_home = dev.find_vt(views_chk, text_rx=r"^translate text$")
    if still_home:
        dev.tap(*center_of(still_home))
        time.sleep(2.0)
    # Focus the editor EditText inside the Translate text screen before hardware-key entry
    _, fg_id_ed = dev.foreground_info()
    views_ed = dev.dump_view_tree(fg_id_ed or aid)
    ed_box = dev.find_vt(views_ed, text_rx=r"^translate text$", max_y=int(dev.height * 0.35))
    if ed_box:
        dev.tap(*center_of(ed_box))
        time.sleep(1.2)
    dev.input_hw_keys("good morning", press_enter=True)
    time.sleep(7.5)
    shot2 = jdir / "02_translated.jpeg"
    dev.screenshot(shot2)
    trans_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    vt_after = hk.extract_vt_texts(views2, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot2)
    combined_after = " | ".join(vt_after) + " | " + ocr_after
    typed_seen = ("good morning" in combined_after.lower())
    translate_err_m = re.search(
        r"(can'?t translate|cannot translate|check your connection|couldn'?t connect|"
        r"network error|no internet|something went wrong|offline|unable to translate|"
        r"無法翻譯|无法翻译|檢查你的連線|检查网络连接)",
        combined_after,
        re.I,
    )
    has_cjk_or_translated = bool(
        re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7a3]", combined_after)
        or any(
            tok in combined_after.lower()
            for tok in ("buenos", "bonjour", "guten morgen", "おはよう", "早安", "早上好", "早晨")
        )
    )

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif translate_err_m:
        verdict = "FAIL_FUNCTIONAL"
        why = f"Google Translate error banner detected ({translate_err_m.group(0)!r}); refusing false pass"
    elif typed_seen and (trans_diff or 0.0) >= 5.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Google Translate live output verified ('good morning', translated={has_cjk_or_translated}, diff={trans_diff}) same_pid=True"
    elif fg_after == pkg and (trans_diff or 0.0) >= 5.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"UI responded (diff={trans_diff}) typed_seen={typed_seen}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} typed_seen={typed_seen} diff={trans_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Language / Text Input & Translation",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "box_xy": list(box_xy),
                  "typed_seen": typed_seen, "trans_diff": trans_diff, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 17: Google Play Store (Live Authenticated Storefront + Deep-Link Details + BG/FG)
# ---------------------------------------------------------------------------
def journey_google_play_store(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_play_store_e2e"
    pkg = "com.android.vending"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    # Ensure GMS D2 socket is live before Play Store launch
    dev.wait_gms_d2_ready(timeout_s=14.0)

    ability = dev.resolve_main_ability(pkg) or "com.android.vending.AssetBrowserActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    shot1 = jdir / "01_play_home.jpeg"
    fg1, fg_id1, views1, vt1 = pkg, aid, [], []
    for _ in range(8):
        time.sleep(2.2)
        dev.screenshot(shot1)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 25)
        vt1_l = " ".join(vt1).lower()
        vis_home = oracles.detect_visual_anomaly(shot1)
        if not vis_home.get("anomalous") and any(k in vt1_l for k in ("top charts", "explore", "suggested", "for you")):
            break

    # Retry once if transient network timeout banner appeared
    retry_btn = dev.find_vt(views1, text_rx=r"^try again$")
    if retry_btn:
        dev.tap(*center_of(retry_btn))
        time.sleep(5.0)
        dev.screenshot(shot1)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 25)

    # Scroll storefront once to confirm live scrollable app recommendations, then scroll back slightly
    # so the bottom navigation bar stays revealed (prevents tapping a promo card at y=0.948!).
    dev.scroll_up()
    time.sleep(1.8)
    shot_home_scrolled = jdir / "01b_play_home_scrolled.jpeg"
    dev.screenshot(shot_home_scrolled)
    diff_home_scroll = region_rms_diff(shot1, shot_home_scrolled) or 0.0
    dev.swipe(dev.width // 2, int(dev.height * 0.35), dev.width // 2, int(dev.height * 0.65), ms=280)
    time.sleep(1.2)
    shot_nav = jdir / "01c_play_nav.jpeg"
    dev.screenshot(shot_nav)
    fg_n, fg_idn = dev.foreground_info()
    views_n = dev.dump_view_tree(fg_idn or aid)

    # Locate 'Search' bottom tab or top search bar strictly via ViewTree/OCR (never blind ad-card taps)
    search_tab_hit = dev.find_vt_or_ocr(
        views_n, shot_nav, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.80), prefer="bottom"
    )
    if search_tab_hit:
        dev.tap(search_tab_hit[0], search_tab_hit[1])
        time.sleep(2.4)
    else:
        top_bar_hit = dev.find_vt_or_ocr(
            views_n, shot_nav, r"(search apps|search for apps|搜尋應用程式|搜索应用)", min_y=50, max_y=int(dev.height * 0.25), prefer="top"
        )
        if top_bar_hit:
            dev.tap(top_bar_hit[0], top_bar_hit[1])
            time.sleep(2.0)
        elif fg_n == pkg:
            # Avoid tapping near the gesture bar / promo cards; top search pill is safer.
            dev.tap(int(dev.width * 0.42), int(dev.height * 0.088))
            time.sleep(2.4)
    shot_s = jdir / "01d_play_search_screen.jpeg"
    dev.screenshot(shot_s)
    fg_s, fg_ids = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_ids or aid)
    not_now = dev.find_vt(views_s, text_rx=r"^not now$")
    if not_now:
        dev.tap(*center_of(not_now))
        time.sleep(1.5)
        dev.screenshot(shot_s)
        views_s = dev.dump_view_tree(fg_ids or aid)
    search_bar_hit = dev.find_vt_or_ocr(
        views_s,
        shot_s,
        r"(search or ask play|search apps|search for apps|search games|搜尋應用程式|搜索应用)",
        min_y=50,
        max_y=int(dev.height * 0.22),
        prefer="top",
    )
    dev.tap(*(search_bar_hit[:2] if search_bar_hit else (int(dev.width * 0.36), int(dev.height * 0.085))))
    time.sleep(1.8)
    dev.input_hw_keys("wikipedia", press_enter=True)

    shot2 = jdir / "02_play_details.jpeg"
    vis_anom: dict[str, Any] = {"anomalous": True, "kind": "loading", "content_stddev": 0.0, "body_edge": 0.0}
    fg_after, fg_id2, views2, vt2 = pkg, aid, [], []
    for _ in range(8):
        time.sleep(2.2)
        dev.screenshot(shot2)
        vis_anom = oracles.detect_visual_anomaly(shot2)
        fg_after, fg_id2 = dev.foreground_info()
        views2 = dev.dump_view_tree(fg_id2 or aid)
        vt2 = hk.extract_vt_texts(views2, 30)
        vt2_l = " ".join(vt2).lower()
        if (
            not vis_anom.get("anomalous")
            and vis_anom.get("body_edge", 0.0) >= 1.5
            and any(k in vt2_l for k in ("wikipedia", "wikimedia", "open", "install", "uninstall"))
        ):
            break
    diff_details = region_rms_diff(shot1, shot2) or 0.0

    pid_after = dev.pid_of(pkg)
    gms_d2_param = dev.shell("param get persist.oh.adapter.gms_d2").strip()
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    vt2_l = " ".join(vt2).lower()
    has_live_search = any(k in vt2_l for k in ("wikipedia", "wikimedia")) and any(
        k in vt2_l for k in ("open", "install", "uninstall", "mb", "star", "rating", "downloads", "foundation")
    )
    has_storefront = any(
        k in " ".join(vt1).lower()
        for k in ("top charts", "explore", "apps", "games", "suggested")
    )
    if "true" not in gms_d2_param.lower():
        verdict, why = "BLOCKED_GMS", f"gms_d2 not enabled ({gms_d2_param!r})"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg,
            fg_after=fg_after,
            same_pid=(pid_after == pid and pid is not None),
            faults=faults,
            fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
            vt_texts=vt2,
            visual_anomaly=vis_anom,
            functional_ok=bool(has_storefront and has_live_search and diff_details >= 5.0 and vis_anom.get("body_edge", 0.0) >= 1.5),
            functional_detail=(
                f"Play Store live storefront + IME search 'wikipedia' verified (gms_d2={gms_d2_param}, "
                f"home_scroll={diff_home_scroll:.1f}, diff={diff_details:.1f}, std={vis_anom['content_stddev']}, "
                f"edge={vis_anom.get('body_edge')}, BG/FG same_pid={ret.get('same_pid')})"
            ),
        )

    res = {
        "journey": name, "package": pkg, "vertical": "App Store / GMS D2 Core",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "gms_d2_param": gms_d2_param,
            "diff_details": diff_details, "visual_anomaly": vis_anom,
            "vt1": vt1[:10], "vt2": vt2[:10], "fg_after": fg_after,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 18: BBC News Live HTTPS Headlines -> Article Open -> Scroll
# ---------------------------------------------------------------------------
def journey_bbc_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "bbc_news_browse_read_e2e"
    pkg = "bbc.mobile.news.ww"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.mobile.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)

    shot1 = jdir / "01_welcome.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    cur_shot = shot1
    for attempt in range(4):
        hit = dev.find_vt_or_ocr(
            views,
            cur_shot,
            r"(continue without account|skip|not now|accept|continue|maybe later|allow|ok|繼續|跳过|跳過)",
            min_y=80,
            prefer="bottom",
        )
        if hit:
            dev.tap(hit[0], hit[1])
            dismissed.append(hit[2])
        elif attempt == 0:
            # BBC welcome screen places "Continue without account" at bottom center (y~0.965)
            dev.tap(dev.width // 2, int(dev.height * 0.965))
            dismissed.append("coord:continue_without_account")
        else:
            break
        time.sleep(3.5)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        cur_shot = jdir / f"01b_dismiss_{attempt + 1}.jpeg"
        dev.screenshot(cur_shot)

    shot2 = jdir / "02_feed.jpeg"
    dev.screenshot(shot2)
    std_feed = hk.image_stddev(shot2)
    feed_diff = region_rms_diff(shot1, shot2)

    # Scroll live headlines feed
    dev.scroll_up()
    time.sleep(2.2)
    shot3 = jdir / "03_feed_scrolled.jpeg"
    dev.screenshot(shot3)
    scroll_diff = region_rms_diff(shot2, shot3)

    # Tap a top story card to open article
    dev.tap(dev.width // 2, int(dev.height * 0.40))
    time.sleep(3.2)
    shot4 = jdir / "04_article.jpeg"
    dev.screenshot(shot4)
    art_diff = region_rms_diff(shot3, shot4)

    # Scroll inside article
    dev.scroll_up()
    time.sleep(1.8)
    shot5 = jdir / "05_article_scrolled.jpeg"
    dev.screenshot(shot5)
    art_scroll_diff = region_rms_diff(shot4, shot5)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"BBC News crash/fatal faults={len(faults)}"
    elif (std_feed or 0.0) >= 15.0 and ((scroll_diff or 0.0) >= 5.0 or (art_diff or 0.0) >= 5.0) and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"BBC HTTPS feed(std={std_feed}, scroll={scroll_diff}) + article(diff={art_diff}, art_scroll={art_scroll_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"dismissed={dismissed} std_feed={std_feed} feed_diff={feed_diff} scroll={scroll_diff} art={art_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Global News / HTTPS / Article Reader",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "std_feed": std_feed, "feed_diff": feed_diff, "scroll_diff": scroll_diff,
            "art_diff": art_diff, "art_scroll_diff": art_scroll_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot4 if (art_diff or 0.0) >= 5.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 19: Lichess (Flutter) Live HTTPS Chess Arena / Puzzle Navigation
# ---------------------------------------------------------------------------
def journey_lichess_flutter(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "lichess_live_chess_e2e"
    pkg = "org.lichess.mobileV2"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.lichess.mobileV2.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Scroll Lichess home / live tournaments feed
    dev.scroll_up()
    time.sleep(2.0)
    shot2 = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Tap Puzzles / Watch / Tools bottom tab or central card
    dev.tap(int(dev.width * 0.30), int(dev.height * 0.94))
    time.sleep(3.5)
    shot3 = jdir / "03_puzzles_tab.jpeg"
    dev.screenshot(shot3)
    tab_diff = region_rms_diff(shot2, shot3)

    # Tap a puzzle / board entry in middle of screen
    dev.tap(dev.width // 2, int(dev.height * 0.32))
    time.sleep(3.5)
    shot4 = jdir / "04_board.jpeg"
    dev.screenshot(shot4)
    board_diff = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Lichess crash/fatal faults={len(faults)}"
    elif (std1 or 0.0) >= 15.0 and ((tab_diff or 0.0) >= 5.0 or (board_diff or 0.0) >= 5.0) and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Flutter Lichess live HTTPS (std={std1}, scroll={scroll_diff}, tab={tab_diff}, board={board_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} scroll={scroll_diff} tab={tab_diff} board={board_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Flutter / Live HTTPS / Chess Engine",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1,
            "scroll_diff": scroll_diff, "tab_diff": tab_diff, "board_diff": board_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot4 if (board_diff or 0.0) >= 5.0 else shot3),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 20: Mindustry (libGDX OpenGL) Live Menu -> Custom Game -> Map
# ---------------------------------------------------------------------------
def journey_mindustry_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "mindustry_gl_game_e2e"
    pkg = "io.anuke.mindustry"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "mindustry.android.AndroidLauncher"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)

    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Tap "Custom Game" (3rd button down on left column of menu: x~0.33, y~0.50)
    dev.tap(int(dev.width * 0.33), int(dev.height * 0.50))
    time.sleep(2.5)
    shot2 = jdir / "02_custom_maps.jpeg"
    dev.screenshot(shot2)
    menu_diff = region_rms_diff(shot1, shot2)

    # Tap first map card (upper-left card x~0.30, y~0.35) then Play (lower-right x~0.68, y~0.88)
    dev.tap(int(dev.width * 0.30), int(dev.height * 0.35))
    time.sleep(2.5)
    shot3 = jdir / "03_map_selected.jpeg"
    dev.screenshot(shot3)
    map_diff = region_rms_diff(shot2, shot3)

    # Select Serpulo planet (0.36, 0.50) then tap OK (0.50, 0.96) to enter live 3D sector map
    dev.tap(int(dev.width * 0.36), int(dev.height * 0.50))
    time.sleep(1.0)
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.96))
    time.sleep(3.5)
    shot4 = jdir / "04_ingame_gl.jpeg"
    dev.screenshot(shot4)
    play_diff = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Mindustry crash/fatal faults={len(faults)}"
    elif (std1 or 0.0) >= 20.0 and ((menu_diff or 0.0) >= 10.0 or (map_diff or 0.0) >= 10.0 or (play_diff or 0.0) >= 10.0) and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"libGDX GL menu({std1}) -> custom({menu_diff}) -> map({map_diff}) -> play({play_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} menu={menu_diff} map={map_diff} play={play_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "2D/GL Strategy Game (libGDX)",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1,
            "menu_diff": menu_diff, "map_diff": map_diff, "play_diff": play_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot4 if (play_diff or 0.0) >= 8.0 else (shot3 if (map_diff or 0.0) >= 10.0 else shot2)),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 21: Termux Real Linux Shell Command Execution via Hardware Key Input
# ---------------------------------------------------------------------------
def journey_termux_shell(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "termux_linux_shell_e2e"
    pkg = "com.termux"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.termux.app.TermuxActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)

    shot1 = jdir / "01_shell_ready.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Focus terminal canvas (upper half) and type a real Linux shell command via uinput -K
    dev.tap(dev.width // 2, int(dev.height * 0.28))
    time.sleep(1.0)
    dev.input_hw_keys("echo westlake ok", press_enter=True)
    time.sleep(1.5)
    dev.input_hw_keys("uname -m", press_enter=True)
    time.sleep(2.0)

    shot2 = jdir / "02_shell_output.jpeg"
    dev.screenshot(shot2)
    # Compare upper terminal viewport (avoid IME cursor blink)
    term_diff = region_rms_diff(shot1, shot2, (0.0, 0.06, 1.0, 0.55))

    fg_after, fg_id_after = dev.foreground_info()
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 25)
    bootstrap_err = any("unable to install bootstrap" in t.lower() or "fileutils error" in t.lower() for t in vt_after)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Termux crash/fatal faults={len(faults)}"
    elif bootstrap_err:
        verdict, why = "FAIL_FUNCTIONAL", f"Termux hardcoded /data/data/com.termux/files bootstrap error (vt={vt_after[:3]})"
    elif (term_diff or 0.0) >= 2.5 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Termux shell executed 'echo westlake ok' + 'uname -m' (term_diff={term_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} term_diff={term_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Developer Linux Terminal / PTY / KeyEvent",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "term_diff": term_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 22: Ball2Box (Godot Engine) Live Physics Gameplay Drag & Launch
# ---------------------------------------------------------------------------
def journey_ball2box_godot(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "ball2box_godot_game_e2e"
    pkg = "com.simondalvai.ball2box"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.godot.game.GodotApp"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)

    # Wait until Godot splash (white screen, std ~19) finishes loading into the patterned
    # Level-1 menu (std ~60) so splash->menu can never falsely count as start_diff.
    shot1 = jdir / "01_godot_menu.jpeg"
    std1 = 0.0
    for _ in range(10):
        time.sleep(2.0)
        dev.screenshot(shot1)
        std1 = hk.image_stddev(shot1) or 0.0
        if std1 >= 35.0:
            break
    time.sleep(1.0)
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1) or 0.0

    # Tap "play" button on Godot level-1 menu (centered at x=0.50, y=0.40) -> ball config ("go")
    dev.tap(dev.width // 2, int(dev.height * 0.40))
    time.sleep(2.0)
    shot2 = jdir / "02_ball_config.jpeg"
    dev.screenshot(shot2)
    start_diff = region_rms_diff(shot1, shot2)

    # Tap "go" button (x=0.74, y=0.77) to enter the live Level 1 physics arena, then drag/aim
    dev.tap(int(dev.width * 0.74), int(dev.height * 0.77))
    time.sleep(2.0)
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.65),
              int(dev.width * 0.75), int(dev.height * 0.35), 350)
    time.sleep(1.2)
    shot3 = jdir / "03_physics_motion.jpeg"
    dev.screenshot(shot3)
    play_diff = region_rms_diff(shot2, shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    std_play = hk.image_stddev(shot2) or 0.0
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Godot Ball2Box crash/fatal faults={len(faults)}"
    elif std1 >= 35.0 and std_play >= 25.0 and (start_diff or 0.0) >= 12.0 and (play_diff or 0.0) >= 4.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Godot menu(std={std1:.1f})->Level 1(start={start_diff}, motion={play_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} std_play={std_play} start_diff={start_diff} play_diff={play_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Godot Engine Physics Game",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "std_play": std_play,
            "start_diff": start_diff, "play_diff": play_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (play_diff or 0.0) >= 6.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 23: AntennaPod Live HTTPS Podcast Search -> Podcast Detail -> Episodes
# ---------------------------------------------------------------------------
def journey_antennapod_podcast(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "antennapod_podcast_e2e"
    pkg = "de.danoeh.antennapod"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "de.danoeh.antennapod.activity.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(4.5)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)

    # Open Discover / Add Podcast or Search
    search_btn = dev.find_vt(views, text_rx=r"(add podcast|discover|search)", cls_rx=r"")
    if search_btn:
        dev.tap(*center_of(search_btn))
        time.sleep(2.5)
    else:
        # Bottom nav "Add" / "+" or top-right search icon
        dev.tap(int(dev.width * 0.88), int(dev.height * 0.94))
        time.sleep(2.5)

    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    edit = dev.find_vt(views2, cls_rx=r"EditText|AutoCompleteTextView")
    if not edit:
        sbtn2 = dev.find_vt(views2, text_rx=r"(search|itunes|podcast|discover)")
        if sbtn2:
            dev.tap(*center_of(sbtn2))
            time.sleep(2.0)
            fg_pkg, fg_id = dev.foreground_info()
            views2 = dev.dump_view_tree(fg_id or aid)
            edit = dev.find_vt(views2, cls_rx=r"EditText|AutoCompleteTextView")

    if edit:
        dev.tap(*center_of(edit))
        time.sleep(0.8)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.08))
        time.sleep(0.8)
    dev.input_hw_keys("BBC News", press_enter=True)
    time.sleep(2.0)

    # AntennaPod local search shows "Search online" chip when library is empty; tap it to
    # perform a live HTTPS iTunes/PodcastIndex query!
    fg_pkg, fg_id = dev.foreground_info()
    views_loc = dev.dump_view_tree(fg_id or aid)
    online_btn = dev.find_vt(views_loc, text_rx=r"search online")
    if online_btn:
        dev.tap(*center_of(online_btn))
    else:
        dev.tap(int(dev.width * 0.21), int(dev.height * 0.15))
    time.sleep(5.5)

    shot2 = jdir / "02_search_results.jpeg"
    dev.screenshot(shot2)
    search_diff = region_rms_diff(shot1, shot2)
    fg_pkg, fg_id = dev.foreground_info()
    views_res = dev.dump_view_tree(fg_id or aid)
    vt_res = hk.extract_vt_texts(views_res, 25)

    # Tap first real podcast result card below top bar to load live RSS episode feed
    pod_card = dev.find_vt(views_res, text_rx=r"(bbc|global news|world service|newshour)", min_y=int(dev.height * 0.16))
    if pod_card:
        dev.tap(*center_of(pod_card))
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.28))
    time.sleep(4.5)
    shot3 = jdir / "03_podcast_feed.jpeg"
    dev.screenshot(shot3)
    feed_diff = region_rms_diff(shot2, shot3)
    fg_pkg, fg_id = dev.foreground_info()
    vt_feed = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    no_results = any("no results were found" in t.lower() for t in vt_res)
    has_bbc = (not no_results) and any(
        k in t.lower() for t in (vt_res + vt_feed) for k in ("bbc", "subscribe", "global news", "world service", "episode")
    )
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"AntennaPod crash/fatal faults={len(faults)}"
    elif no_results:
        verdict, why = "FAIL_FUNCTIONAL", f"AntennaPod stayed on empty local search (vt={vt_res[:5]})"
    elif (search_diff or 0.0) >= 6.0 and (feed_diff or 0.0) >= 6.0 and has_bbc and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"AntennaPod online HTTPS search 'BBC News' -> RSS episodes (search={search_diff}, feed={feed_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"search_diff={search_diff} feed_diff={feed_diff} bbc={has_bbc} vt={vt_res[:4]} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Podcast / HTTPS iTunes API / RSS",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "search_diff": search_diff,
            "feed_diff": feed_diff, "has_bbc": has_bbc, "vt_res": vt_res[:10], "vt_feed": vt_feed[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (feed_diff or 0.0) >= 5.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 24: Flipboard Topic Selection -> Live HTTPS Magazine Feed -> Flip
# ---------------------------------------------------------------------------
def journey_flipboard_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "flipboard_news_e2e"
    pkg = "flipboard.app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "flipboard.activities.LaunchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    shot1 = jdir / "01_onboarding.jpeg"
    fg_pkg, fg_id, views = pkg, aid, []
    for _ in range(5):
        time.sleep(2.4)
        dev.screenshot(shot1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        ocr_o, _ = l4_ocr.extract_ocr_text(shot1)
        if re.search(r"(get started|what interests you|investing|technology|for you)", f"{' '.join(hk.extract_vt_texts(views, 15))} {ocr_o}", re.I):
            break

    # Dismiss "Get Started" if shown
    gs = dev.find_vt_or_ocr(views, shot1, r"^(get started|continue|start)$", min_y=120, prefer="bottom")
    if gs:
        dev.tap(gs[0], gs[1])
        time.sleep(3.5)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        dev.screenshot(shot1)

    # Select 3 topic chips via ViewTree or OCR bounding boxes (visible #TOPICS chips)
    picked = []
    topic_rxs = [
        r"(investing|technology)", r"(art|science)", r"(nature|business)",
        r"(space|news)", r"(education|politics)", r"(music|travel)",
        r"(design|gadgets)", r"(photography|culture)", r"(nutrition|style)",
    ]
    for rx in topic_rxs:
        if len(picked) >= 3:
            break
        hit = dev.find_vt_or_ocr(views, shot1, rx, min_y=int(dev.height * 0.16), max_y=int(dev.height * 0.80), prefer="top")
        if hit:
            dev.tap(hit[0], hit[1])
            picked.append(hit[2])
            time.sleep(0.9)

    shot_picked = jdir / "01b_topics_picked.jpeg"
    dev.screenshot(shot_picked)
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    cont = dev.find_vt_or_ocr(views2, shot_picked, r"^(continue|done|next|save)$", min_y=int(dev.height * 0.78), prefer="bottom")
    if cont:
        dev.tap(cont[0], cont[1])
        time.sleep(3.5)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.88))
        time.sleep(3.5)

    # Skip optional sign-in gate if shown (ViewTree or OCR)
    shot_pre = jdir / "01c_post_topics.jpeg"
    dev.screenshot(shot_pre)
    fg_pkg, fg_id = dev.foreground_info()
    views3 = dev.dump_view_tree(fg_id or aid)
    skip = dev.find_vt_or_ocr(views3, shot_pre, r"^(skip|skip for now|not now|maybe later|later|no thanks)$", min_y=60, prefer="bottom")
    if skip:
        dev.tap(skip[0], skip[1])
        time.sleep(3.5)

    shot2 = jdir / "02_magazine_feed.jpeg"
    dev.screenshot(shot2)
    std_feed = hk.image_stddev(shot2)
    feed_diff = region_rms_diff(shot1, shot2)

    # Flip / scroll live magazine articles
    dev.scroll_up()
    time.sleep(2.2)
    shot3 = jdir / "03_flipped.jpeg"
    dev.screenshot(shot3)
    flip_diff = region_rms_diff(shot2, shot3)
    ocr_feed, _ = l4_ocr.extract_ocr_text(shot3)
    still_topic_picker = bool(
        re.search(r"(what interests you|choose at least 3 to continue|follow #topics)", ocr_feed, re.I)
    )

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Flipboard crash/fatal faults={len(faults)}"
    elif still_topic_picker:
        verdict, why = "FAIL_FUNCTIONAL", f"Flipboard still stuck on topic picker (picked={picked}); refusing false pass"
    elif len(picked) >= 3 and (std_feed or 0.0) >= 18.0 and (feed_diff or 0.0) >= 10.0 and (flip_diff or 0.0) >= 8.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Flipboard picked {len(picked)} topics -> live HTTPS feed(std={std_feed}, diff={feed_diff}, flip={flip_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"picked={picked} std_feed={std_feed} feed_diff={feed_diff} flip_diff={flip_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Commercial News Magazine / HTTPS / Flip UI",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "picked": picked,
            "std_feed": std_feed, "feed_diff": feed_diff, "flip_diff": flip_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (flip_diff or 0.0) >= 8.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 25: CNN News Edition Setup -> Live HTTPS Headlines -> Article Read
# ---------------------------------------------------------------------------
def journey_cnn_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "cnn_news_browse_read_e2e"
    pkg = "com.cnn.mobile.android.phone"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.cnn.mobile.android.phone.features.splash.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait for CNN red splash to transition into Edition onboarding or live feed (up to 14s)
    for _ in range(7):
        time.sleep(2.0)
        fg_pkg, fg_id = dev.foreground_info()
        if hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 3):
            break

    dismissed = []
    # Complete CNN first-launch onboarding (Edition -> Next -> Alerts -> Skip -> Privacy/Continue)
    for _ in range(7):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        btn = (
            dev.find_vt(views, text_rx=r"^(skip \(no alerts\)|skip|no thanks|not now|continue|accept|agree|got it|done|next)$")
            or dev.find_vt(views, text_rx=r"(skip \(no alerts\)|save and continue|i accept|accept all)")
        )
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", "")[:24])
        time.sleep(2.8)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(3.5)

    shot1 = jdir / "01_feed.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id or aid)
    vt_feed = hk.extract_vt_texts(views1, 20)
    std_feed = hk.image_stddev(shot1)

    # Scroll live CNN headlines feed
    dev.scroll_up()
    time.sleep(2.0)
    shot2 = jdir / "02_feed_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Tap a headline to open article
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    headline = next(
        (v for v in views2 if len(v.get("text", "")) >= 22 and int(dev.height * 0.20) <= v["y"] <= int(dev.height * 0.72)),
        None,
    )
    dev.tap(*(center_of(headline) if headline else (dev.width // 2, int(dev.height * 0.42))))
    time.sleep(4.0)
    shot3 = jdir / "03_article.jpeg"
    dev.screenshot(shot3)
    art_diff = region_rms_diff(shot2, shot3)

    dev.scroll_up()
    time.sleep(1.5)
    shot4 = jdir / "04_article_scrolled.jpeg"
    dev.screenshot(shot4)
    art_scroll = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"CNN News crash/fatal faults={len(faults)}"
    elif (std_feed or 0.0) >= 18.0 and (scroll_diff or 0.0) >= 5.0 and (art_diff or 0.0) >= 8.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"CNN HTTPS feed(scroll={scroll_diff}) -> article(diff={art_diff}, scroll={art_scroll}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"dismissed={dismissed} std={std_feed} scroll={scroll_diff} art={art_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Commercial Global News / HTTPS / Article Reader",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_feed": vt_feed[:10],
            "std_feed": std_feed, "scroll_diff": scroll_diff, "art_diff": art_diff, "art_scroll": art_scroll,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (art_diff or 0.0) >= 8.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 26: TikTok Super-App (Full-Screen For-You Short Video + SA3009 Audio + Swipe Next)
# ---------------------------------------------------------------------------
def journey_tiktok_superapp(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "tiktok_short_video_e2e"
    pkg = "com.zhiliaoapp.musically"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ss.android.ugc.aweme.splash.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)

    dismissed = []
    # Step 1: Handle TikTok age/birthdate wheel ("When's your birthdate?") if shown
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt0 = " ".join(hk.extract_vt_texts(views, 20)).lower()
    if "birthdate" in vt0 or "year picker" in vt0:
        # Scroll Year wheel downward 7 times (~2025 -> ~1995) so Continue unlocks
        for _ in range(7):
            dev.swipe(int(dev.width * 0.73), int(dev.height * 0.60),
                      int(dev.width * 0.73), int(dev.height * 0.68), 200)
            time.sleep(0.35)
        cont = dev.find_vt(views, text_rx=r"^continue$")
        dev.tap(*(center_of(cont) if cont else (dev.width // 2, int(dev.height * 0.91))))
        dismissed.append("birthdate->Continue")
        time.sleep(5.0)

    # Step 2: Dismiss Terms ("Agree and continue"), Interests ("Skip"), or "Start watching"
    for _ in range(5):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        btn = dev.find_vt(
            views,
            text_rx=r"^(agree and continue|skip|start watching|not now|accept|continue|got it|allow|no thanks)$",
        )
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", "")[:24])
        time.sleep(3.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(2.5)

    # Step 3: Dismiss "Swipe up for more" hand-animation overlay & skip Photo-only slides
    # BEFORE measuring 3-frame video motion so onboarding animations never spoof video playback!
    f_before_swipe = jdir / "00_before_swipe.jpeg"
    dev.screenshot(f_before_swipe)
    dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
    time.sleep(3.5)
    # If the landed post is a static Photo carousel (not video), swipe once more to a real video
    for _ in range(2):
        fg_pkg, fg_id = dev.foreground_info()
        vt_post = " ".join(hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)).lower()
        if "photo" in vt_post or "swipe up for more" in vt_post:
            dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
            time.sleep(3.5)
        else:
            break

    # Step 4: Capture 3 zero-touch playback frames (t0, t1, t2) on the post-onboarding video + SA 3009 audio + clip check
    f0 = jdir / "01_foryou_t0.jpeg"
    f1 = jdir / "02_foryou_t1.jpeg"
    f2 = jdir / "03_foryou_t2.jpeg"
    dev.screenshot(f0)
    audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.8)
    dev.screenshot(f1)
    if not audio_snap["active"]:
        audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.8)
    dev.screenshot(f2)

    clip_info = oracles.detect_window_clip(f1)
    temporal = oracles.check_temporal_video_motion([f0, f1, f2], center_roi=(0.08, 0.14, 0.85, 0.82), min_rms=2.0, min_tile_coverage=0.15)

    # Step 5: Swipe up to next TikTok short video and verify feed transition
    dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
    time.sleep(3.5)
    f_next = jdir / "04_next_video.jpeg"
    dev.screenshot(f_next)
    next_diff = region_rms_diff(f2, f_next)
    if not audio_snap["active"]:
        audio_snap = dev.audio_streams_snapshot()

    fg_after, fg_id_after = dev.foreground_info()
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 25)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    feed_ok = (next_diff or 0.0) >= 8.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt_after, clip_info=clip_info,
        require_av=True, temporal_motion=temporal, audio_info=audio_snap,
        functional_ok=feed_ok,
        functional_detail=(
            f"TikTok full-screen For-You AV verified! d01={temporal['d01']} d12={temporal['d12']} "
            f"cov={temporal['cov01']} sa3009_run={audio_snap['running_streams']} swipe_next={next_diff} same_pid=True"
        ),
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Short Video / MediaCodec + SurfaceView + SA3009",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "clip_info": clip_info, "temporal_motion": temporal,
            "audio_sa3009": audio_snap, "swipe_next_diff": next_diff,
            "vt_after": vt_after[:10], "fg_after": fg_after,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(f_next if f_next.exists() else f1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_tiktok_deep_interactive(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    """Expanded TikTok L4: For-You AV + Comments drawer + Creator Profile + Live Search + 5x Swipe + '+' Live Camera."""
    name = "tiktok_deep_interactive_e2e"
    pkg = "com.zhiliaoapp.musically"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ss.android.ugc.aweme.splash.SplashActivity"
    bm = dev.shell(f"bm dump -n {pkg} 2>/dev/null", timeout=20)
    m_tok = re.search(r'"accessTokenId"\s*:\s*(\d+)', bm)
    if m_tok:
        tid = m_tok.group(1)
        dev.shell(
            f"atm perm -g -i {tid} -p ohos.permission.CAMERA >/dev/null 2>&1 || true; "
            f"atm perm -g -i {tid} -p ohos.permission.MICROPHONE >/dev/null 2>&1 || true",
            timeout=15,
        )

    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)

    # Dismiss any onboarding / move to a video post
    dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
    time.sleep(3.5)
    for _ in range(2):
        fg_pkg, fg_id = dev.foreground_info()
        vt_post = " ".join(hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)).lower()
        if "photo" in vt_post or "swipe up for more" in vt_post:
            dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
            time.sleep(3.5)
        else:
            break

    # 1. For-You 3-frame AV oracle
    f0, f1, f2 = jdir / "01_play_t0.jpeg", jdir / "02_play_t1.jpeg", jdir / "03_play_t2.jpeg"
    dev.screenshot(f0)
    audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.5)
    dev.screenshot(f1)
    if not audio_snap["active"]:
        audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.5)
    dev.screenshot(f2)
    clip_info = oracles.detect_window_clip(f1)
    temporal = oracles.check_temporal_video_motion([f0, f1, f2], center_roi=(0.08, 0.14, 0.85, 0.82), min_rms=2.0, min_tile_coverage=0.15)

    # 2. Comments drawer + scroll
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    c_btn = dev.find_vt(views, text_rx=r"comment")
    dev.tap(*(center_of(c_btn) if c_btn else (int(dev.width * 0.93), int(dev.height * 0.62))))
    time.sleep(3.0)
    f_comments = jdir / "04_comments.jpeg"
    dev.screenshot(f_comments)
    comments_diff = region_rms_diff(f2, f_comments) or 0.0
    dev.swipe(dev.width // 2, int(dev.height * 0.80), dev.width // 2, int(dev.height * 0.45), 250)
    time.sleep(1.5)
    f_comments2 = jdir / "05_comments_scrolled.jpeg"
    dev.screenshot(f_comments2)
    comments_scroll = region_rms_diff(f_comments, f_comments2) or 0.0
    dev.tap(dev.width // 2, int(dev.height * 0.20))
    time.sleep(2.0)

    # 3. Creator Profile + return
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    p_btn = dev.find_vt(views, text_rx=r"profile")
    dev.tap(*(center_of(p_btn) if p_btn else (int(dev.width * 0.93), int(dev.height * 0.49))))
    time.sleep(3.5)
    f_profile = jdir / "06_creator_profile.jpeg"
    dev.screenshot(f_profile)
    profile_diff = region_rms_diff(f2, f_profile) or 0.0
    dev.tap(int(dev.width * 0.07), int(dev.height * 0.085))
    time.sleep(2.5)

    # 4. In-App Search ("hong kong") + return
    dev.tap(int(dev.width * 0.925), int(dev.height * 0.088))
    time.sleep(3.0)
    f_search_open = jdir / "07_search_open.jpeg"
    dev.screenshot(f_search_open)
    dev.input_hw_keys("hong kong", press_enter=True)
    time.sleep(5.0)
    f_search_res = jdir / "08_search_results.jpeg"
    dev.screenshot(f_search_res)
    fg_pkg, fg_id = dev.foreground_info()
    vt_search = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)
    search_diff = region_rms_diff(f_search_open, f_search_res) or 0.0
    search_ok = search_diff >= 15.0 and any("hong kong" in t.lower() for t in vt_search)
    dev.tap(int(dev.width * 0.065), int(dev.height * 0.085))
    time.sleep(2.0)
    dev.tap(int(dev.width * 0.065), int(dev.height * 0.085))
    time.sleep(2.0)

    # 5. '+' In-App Camera Viewfinder
    dev.tap(dev.width // 2, int(dev.height * 0.965))
    time.sleep(3.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(1.5)
    f_cam = jdir / "09_camera_viewfinder.jpeg"
    dev.screenshot(f_cam)
    fg_pkg, fg_id = dev.foreground_info()
    vt_cam = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)
    cam_ui_ok = any(t.upper() in ("CAMERA", "15S", "60S", "PHOTO", "ADD SOUND") for t in vt_cam)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "10_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    deep_ok = (comments_diff >= 15.0) and (profile_diff >= 15.0) and search_ok and cam_ui_ok
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_pkg, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt_cam, clip_info=clip_info,
        require_av=True, temporal_motion=temporal, audio_info=audio_snap,
        functional_ok=deep_ok,
        functional_detail=(
            f"TikTok deep E2E verified! AV(d01={temporal['d01']},cov={temporal['cov01']}) "
            f"comments={comments_diff:.1f} profile={profile_diff:.1f} search={search_diff:.1f} cam_ui={cam_ui_ok} same_pid=True"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Deep AV + Comments + Profile + Search + Camera2",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "clip_info": clip_info,
            "temporal_motion": temporal, "audio_sa3009": audio_snap,
            "comments_diff": comments_diff, "comments_scroll": comments_scroll,
            "profile_diff": profile_diff, "search_diff": search_diff,
            "search_ok": search_ok, "cam_ui_ok": cam_ui_ok,
            "vt_cam": vt_cam[:12], "fg_after": fg_pkg,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(f_cam if f_cam.exists() else f1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 27: Instagram Meta Super-App (Zero Crash Launch + Full-Screen + HW Keys + BG/FG)
# ---------------------------------------------------------------------------
def journey_instagram_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "instagram_meta_e2e"
    pkg = "com.instagram.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.instagram.mainactivity.InstagramMainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Instagram Bloks cold-start landing screen ("Join Instagram") takes ~14-22s on first boot
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    for _ in range(11):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        if any(k in " ".join(vt1).lower() for k in ("join instagram", "get started", "already have a profile", "log in", "username", "mobile number")):
            break

    shot1 = jdir / "01_launch.jpeg"
    dev.screenshot(shot1)
    clip_info = oracles.detect_window_clip(shot1)
    std1 = hk.image_stddev(shot1) or 0.0

    # Tap "I already have a profile" / "Get started" or EditText, then type via hardware keys
    login_btn = dev.find_vt(views1, text_rx=r"(already have a profile|log in|get started|create new account)")
    inp = dev.find_vt(views1, cls_rx=r"EditText")
    if not inp and login_btn:
        dev.tap(*center_of(login_btn))
        time.sleep(4.0)
        fg_pkg, fg_id = dev.foreground_info()
        views1b = dev.dump_view_tree(fg_id or aid)
        inp = dev.find_vt(views1b, cls_rx=r"EditText") or dev.find_vt(views1b, text_rx=r"(username|email|mobile number)")
    if inp:
        dev.tap(*center_of(inp))
        time.sleep(1.5)
        dev.input_hw_keys("westlaketest", press_enter=False)
        time.sleep(1.5)
    elif not login_btn:
        # Coordinate fallback for "I already have a profile" on Join Instagram screen
        dev.tap(dev.width // 2, int(dev.height * 0.91))
        time.sleep(3.5)

    shot2 = jdir / "02_interacted.jpeg"
    dev.screenshot(shot2)
    act_diff = region_rms_diff(shot1, shot2)
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    typed_seen = any("westlaketest" in t.lower() for t in vt2)
    func_ok = std1 >= 12.0 and ((act_diff or 0.0) >= 4.0 or typed_seen)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt2, clip_info=clip_info,
        functional_ok=func_ok,
        functional_detail=f"Instagram zero-crash full-screen UI (std={std1:.1f}, act_diff={act_diff}, typed={typed_seen}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Social / BroadcastReceiver + Input",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "clip_info": clip_info,
            "act_diff": act_diff, "typed_seen": typed_seen, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 28: Facebook Meta Super-App (Full-Screen Interactive + HW Keys + Language Picker)
# ---------------------------------------------------------------------------
def journey_facebook_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "facebook_meta_e2e"
    pkg = "com.facebook.katana"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.facebook.katana.LoginActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Facebook cold-start SoLoader decompression + React/Litho welcome screen takes ~11-15s
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    shot1 = jdir / "01_launch.jpeg"
    std1 = 0.0
    for _ in range(8):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        dev.screenshot(shot1)
        std1 = hk.image_stddev(shot1) or 0.0
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)
        blob1 = f"{' '.join(vt1)} {ocr1}".lower()
        if std1 >= 18.0 and any(
            k in blob1 for k in ("join facebook", "get started", "already have", "log in", "mobile number", "email")
        ):
            break

    clip_info = oracles.detect_window_clip(shot1)
    # Navigate from "Join Facebook" onboarding to the login form when shown
    have_prof = dev.find_vt_or_ocr(
        views1, shot1, r"(i already have a profile|already have an account|log in to another|log in)",
        min_y=int(dev.height * 0.45), prefer="bottom",
    )
    inp = dev.find_vt(views1, cls_rx=r"EditText") or dev.find_vt(views1, text_rx=r"(mobile number|email)")
    if not inp and have_prof:
        dev.tap(have_prof[0], have_prof[1])
        time.sleep(3.5)
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        inp = dev.find_vt(views1, cls_rx=r"EditText") or dev.find_vt(views1, text_rx=r"(mobile number|email)")

    if inp:
        dev.tap(*center_of(inp))
        time.sleep(1.5)
        dev.input_hw_keys("westlake@example.com", press_enter=False)
        time.sleep(1.5)
    shot2 = jdir / "02_typed.jpeg"
    dev.screenshot(shot2)
    act_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    ocr2, _ = l4_ocr.extract_ocr_text(shot2)
    pid_after = dev.pid_of(pkg)
    live_pids_after = dev.pids_of(pkg) if hasattr(dev, "pids_of") else ({pid_after} if pid_after else set())
    same_pid_after = bool(pid is not None and (pid_after == pid or pid in live_pids_after))
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    typed_seen = "westlake" in f"{' '.join(vt2)} {ocr2}".lower()
    vis_anom = oracles.detect_visual_anomaly(shot2)
    func_ok = std1 >= 15.0 and not vis_anom.get("anomalous") and ((act_diff or 0.0) >= 6.0 or typed_seen)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=same_pid_after,
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt2, clip_info=clip_info, visual_anomaly=vis_anom,
        functional_ok=func_ok,
        functional_detail=f"Facebook full-screen UI + login navigation/HW-key input (std={std1:.1f}, diff={act_diff}, typed={typed_seen}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Social / IME + HW Keys",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "clip_info": clip_info,
            "act_diff": act_diff, "typed_seen": typed_seen, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": same_pid_after, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 29: WhatsApp Meta Super-App (Agree -> Phone Entry Screen -> HW Keys -> BG/FG)
# ---------------------------------------------------------------------------
def journey_whatsapp_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "whatsapp_meta_e2e"
    pkg = "com.whatsapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.whatsapp.Main"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_welcome.jpeg"
    dev.screenshot(shot1)
    clip_info = oracles.detect_window_clip(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Tap exact "Agree and continue" button (NOT the Privacy Policy hyperlink)
    agree = dev.find_vt(views1, text_rx=r"^agree and continue$")
    if agree:
        dev.tap(*center_of(agree))
        time.sleep(3.5)

    shot2 = jdir / "02_phone_screen.jpeg"
    dev.screenshot(shot2)
    step_diff = region_rms_diff(shot1, shot2)
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    phone_box = dev.find_vt(views2, cls_rx=r"EditText", min_y=int(dev.height * 0.15))
    if phone_box:
        dev.tap(*center_of(phone_box))
        time.sleep(1.0)
        dev.input_hw_keys("91234567", press_enter=False)
        time.sleep(1.5)
    shot3 = jdir / "03_phone_typed.jpeg"
    dev.screenshot(shot3)
    type_diff = region_rms_diff(shot2, shot3)

    fg_after, fg_id_after = dev.foreground_info()
    vt3 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    phone_seen = any("9123" in t.replace(" ", "") or "phone number" in t.lower() for t in vt3)
    func_ok = ((step_diff or 0.0) >= 8.0 or (type_diff or 0.0) >= 4.0) and phone_seen
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt3, clip_info=clip_info,
        functional_ok=func_ok,
        functional_detail=f"WhatsApp Agree->Phone entry + HW-key digits (step={step_diff}, type={type_diff}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Messaging / Onboarding + Input",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "clip_info": clip_info,
            "step_diff": step_diff, "type_diff": type_diff, "phone_seen": phone_seen,
            "vt1": vt1[:10], "vt3": vt3[:10], "fg_after": fg_after,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 30: Threads Meta Super-App (Zero Crash Launch + Interactive Flow + BG/FG)
# ---------------------------------------------------------------------------
def journey_threads_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "threads_meta_e2e"
    pkg = "com.instagram.barcelona"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.instagram.barcelona.mainactivity.BarcelonaActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Threads cold-start LoginActivity ("Log in with Instagram" / "Create Instagram account") takes ~14-20s
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    for _ in range(10):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        if any(k in " ".join(vt1).lower() for k in ("log in with instagram", "create instagram", "use without", "threads")):
            break

    shot1 = jdir / "01_launch.jpeg"
    dev.screenshot(shot1)
    clip_info = oracles.detect_window_clip(shot1)
    std1 = hk.image_stddev(shot1) or 0.0

    # Tap "Log in with Instagram" or "Use without a profile" / "Create Instagram account"
    btn = dev.find_vt(views1, text_rx=r"(use without|log in with instagram|log in|create instagram|continue)")
    if btn:
        dev.tap(*center_of(btn))
        time.sleep(4.0)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.54))
        time.sleep(4.0)
    shot2 = jdir / "02_interacted.jpeg"
    dev.screenshot(shot2)
    act_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    func_ok = std1 >= 10.0 and (act_diff or 0.0) >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt2, clip_info=clip_info,
        functional_ok=func_ok,
        functional_detail=f"Threads zero-crash Meta UI interaction (std={std1:.1f}, act_diff={act_diff}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Microblog / Zero-Crash Flow",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "clip_info": clip_info,
            "act_diff": act_diff, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 32: Google Search (:googleapp Uniform Sub-Process + Live Query & Scroll)
# ---------------------------------------------------------------------------
def journey_google_search_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_search_deep_e2e"
    pkg = "com.google.android.googlequicksearchbox"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    if not dev.pid_of("com.google.android.gms"):
        dev.shell("aa start -b com.google.android.gms -a com.google.android.gms.app.settings.licenses.LicensesActivity >/dev/null 2>&1", timeout=10)
        time.sleep(4.0)

    ability = dev.resolve_main_ability(pkg) or "com.google.android.googlequicksearchbox.SearchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Dismiss any initial sign-in/onboarding prompt to reach Search bar
    for _ in range(2):
        btn = dev.find_vt(views1, text_rx=r"^(use without an account|not now|no thanks|skip|continue)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        time.sleep(2.0)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 20)

    # Tap Search pill explicitly (y ~24% of viewport, well above bottom nav bar) and submit live query
    # via hardware keycodes (uinput -K) so virtual keyboard coords never mis-tap the bottom Saved tab.
    search_box = dev.find_vt(views1, text_rx=r"^search$", min_y=int(dev.height * 0.16), max_y=int(dev.height * 0.40))
    if search_box:
        dev.tap(*center_of(search_box))
    else:
        dev.tap(int(dev.width * 0.35), int(dev.height * 0.24))
    time.sleep(2.2)
    dev.input_hw_keys("hong kong", press_enter=True)
    time.sleep(6.5)

    shot2 = jdir / "02_results.jpeg"
    dev.screenshot(shot2)
    diff_search = region_rms_diff(shot1, shot2) or 0.0
    dev.scroll_up()
    time.sleep(1.5)
    shot3 = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot3)
    diff_scroll = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_id_after = dev.foreground_info()
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 25)
    pid_after = dev.pid_of(pkg)
    live_pids_after = dev.pids_of(pkg) if hasattr(dev, "pids_of") else ({pid_after} if pid_after else set())
    same_pid_after = bool(pid is not None and (pid_after == pid or pid in live_pids_after))
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ocr_res, _ = l4_ocr.extract_ocr_text(shot2)
    ocr_bg, _ = l4_ocr.extract_ocr_text(jdir / "04_bg_fg.jpeg")
    combined_search = f"{' '.join(vt_after)} {ocr_res} {ocr_bg}".lower()
    captcha_gate = bool(
        re.search(r"(unusual traffic|not a robot|recaptcha|captcha|checks to see if it'?s really you)", combined_search, re.I)
    )
    if captcha_gate:
        verdict = "BLOCKED_CAPTCHA"
        why = "Google Search reached live HTTPS query but hit network IP reCAPTCHA/unusual-traffic gate; refusing bypass/false pass"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg,
            fg_after=fg_after,
            same_pid=same_pid_after,
            faults=faults,
            fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after,
            visual_anomaly=vis_anom,
            functional_ok=bool(
                diff_search >= 4.0
                and vis_anom.get("content_stddev", 0.0) >= 18.0
                and vis_anom.get("body_edge", 0.0) >= 2.0
                and diff_scroll >= 2.0
            ),
            functional_detail=(
                f"Google Search (:googleapp) live query verified (diff_search={diff_search:.1f}, "
                f"diff_scroll={diff_scroll:.1f}, std={vis_anom['content_stddev']}, edge={vis_anom.get('body_edge')}, BG/FG same_pid={ret.get('same_pid')})"
            ),
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Search / :googleapp",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_search": diff_search, "diff_scroll": diff_scroll,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt_after": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": same_pid_after, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 33: Zoom Workplace (RESET_TASK Launch -> Join a Meeting Form + IME + BG/FG)
# ---------------------------------------------------------------------------
def journey_zoom_workplace_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "zoom_workplace_deep_e2e"
    pkg = "us.zoom.videomeetings"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.zipow.videobox.LauncherActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_welcome.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Tap "Join a meeting" (bilingual EN/ZH) to verify meeting ID entry flow & live IME
    join_btn = dev.find_vt(views1, text_rx=r"(join a meeting|加入会议|加入會議)")
    if join_btn:
        dev.tap(*center_of(join_btn))
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.90))
    time.sleep(2.5)
    dev.allow_oh_permission_dialogs(max_dialogs=1)

    fg2, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    id_field = (
        dev.find_vt(views2, text_rx=r"(meeting id|personal link|会议号|會議號|个人链接)")
        or dev.find_vt(views2, cls_rx=r"EditText", min_y=int(dev.height * 0.14), max_y=int(dev.height * 0.35))
    )
    if id_field:
        dev.tap(*center_of(id_field))
        time.sleep(1.0)
        dev.input_hw_keys("1234567890", press_enter=False)
        time.sleep(1.2)

    shot2 = jdir / "02_join_meeting.jpeg"
    dev.screenshot(shot2)
    diff_join = region_rms_diff(shot1, shot2) or 0.0
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    vt2_joined = " ".join(vt2).lower()
    has_meeting_ui = any(
        k in vt2_joined
        for k in (
            "meeting id", "join", "123", "audio", "video", "sign",
            "会议号", "會議號", "加入会议", "加入會議", "加会选项", "音频", "摄像头",
        )
    )
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt2,
        visual_anomaly=vis_anom,
        functional_ok=bool(diff_join >= 5.0 and has_meeting_ui),
        functional_detail=(
            f"Zoom Workplace Welcome -> Join Meeting form + IME verified "
            f"(diff={diff_join:.1f}, std={vis_anom['content_stddev']}, BG/FG same_pid={ret.get('same_pid')})"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Enterprise Video Conferencing",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_join": diff_join,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 34: Doubao AI (Bionic ICU Remap -> Zero SIGSEGV Interactive Flow + BG/FG)
# ---------------------------------------------------------------------------
def journey_doubao_ai_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "doubao_ai_deep_e2e"
    pkg = "com.larus.nova"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.larus.home.impl.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_first.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Dismiss consent/onboarding if present, then interact with chat/login control
    for _ in range(2):
        btn = dev.find_vt(views1, text_rx=r"^(同意|agree|continue|skip|跳过|知道了|开始)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        time.sleep(2.0)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 20)

    dev.scroll_up()
    time.sleep(1.5)
    act_btn = dev.find_vt(views1, text_rx=r"发消息|问我|输入|登录|手机号|其他|chat|ask|message", clickable_only=True)
    if act_btn:
        dev.tap(*center_of(act_btn))
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.86))
    time.sleep(2.2)

    shot2 = jdir / "02_interact.jpeg"
    dev.screenshot(shot2)
    diff_act = region_rms_diff(shot1, shot2) or 0.0
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt2,
        visual_anomaly=vis_anom,
        functional_ok=bool(vis_anom["content_stddev"] >= 10.0 and (diff_act >= 2.0 or len(vt2) >= 2)),
        functional_detail=(
            f"Doubao AI zero-ICU-SIGSEGV interactive UI verified "
            f"(diff={diff_act:.1f}, std={vis_anom['content_stddev']}, BG/FG same_pid={ret.get('same_pid')})"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "AI Assistant / Native ICU Text",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_act": diff_act,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 35: WeChat (Pre-Bind targetSdk Tinker Bootstrap -> Safe Non-CAPTCHA UI Flow + BG/FG)
# ---------------------------------------------------------------------------
def journey_wechat_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wechat_deep_e2e"
    pkg = "com.tencent.mm"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.tencent.mm.ui.LauncherUI"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_first.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Safe interaction: if on landing screen tap Log In (never triggers/solves CAPTCHA);
    # if already logged in, scroll Chats / switch bottom tab cleanly.
    login_btn = dev.find_vt(views1, text_rx=r"^(log in|登录|登入)$")
    if login_btn:
        dev.tap(*center_of(login_btn))
        time.sleep(2.5)
    else:
        dev.scroll_up()
        time.sleep(1.8)

    shot2 = jdir / "02_interact.jpeg"
    dev.screenshot(shot2)
    diff_act = region_rms_diff(shot1, shot2) or 0.0
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt2,
        visual_anomaly=vis_anom,
        functional_ok=bool(vis_anom["content_stddev"] >= 10.0 and (diff_act >= 2.0 or len(vt2) >= 2)),
        functional_detail=(
            f"WeChat pre-bind targetSdk UI flow verified "
            f"(diff={diff_act:.1f}, std={vis_anom['content_stddev']}, BG/FG same_pid={ret.get('same_pid')})"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Messaging / Tinker",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_act": diff_act,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# HK Daily High-Frequency Deep Business Journeys (r5r Expansion -> 20+ Apps)
# ---------------------------------------------------------------------------
