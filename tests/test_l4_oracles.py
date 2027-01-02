#!/usr/bin/env python3
"""test_l4_oracles.py -- Adversarial self-test suite proving L4 harness oracles cannot lie.

Feeds 18 poisoned/adversarial scenarios (blank screens, frozen video with blinking spinner,
paused SA3009 audio, partial-screen compositor window clip, error/bootstrap/empty-search
dialogs, process death, launcher exit, rotation failure, and genuine multi-frame AV playback)
into `device/l4_oracles.py` and asserts 100% rejection of false positives and 100% acceptance
of genuine passes.

Run:
    python3 tests/test_l4_oracles.py
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "device"))
import l4_oracles as o  # noqa: E402


def _save_arr(path: Path, arr: np.ndarray) -> Path:
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB").save(path, quality=92)
    return path


def _make_fullscreen_ui(path: Path, seed: int = 1) -> Path:
    rng = np.random.default_rng(seed)
    im = Image.new("RGB", (360, 800), (245, 247, 250))
    d = ImageDraw.Draw(im)
    for y in range(60, 740, 80):
        c = tuple(int(v) for v in rng.integers(40, 210, size=3))
        d.rectangle([20, y, 340, y + 58], fill=c, outline=(20, 20, 20), width=2)
        d.text((34, y + 20), f"Headline Item {y} Live Content", fill=(255, 255, 255))
    im.save(path, quality=92)
    return path


def _make_clipped_window(path: Path) -> Path:
    """Synthesize a 53% x 42% top-left clipped window over smooth blurred blue wallpaper."""
    h, w = 800, 360
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    # Smooth blurred blue-grey OH SceneBoard wallpaper (stddev ~35, edge energy < 1.0)
    r = 65.0 + 35.0 * np.sin(yy / 140.0) + 20.0 * np.cos(xx / 110.0)
    g = 115.0 + 35.0 * np.sin(yy / 130.0) + 25.0 * np.cos(xx / 100.0)
    b = 175.0 + 40.0 * np.sin(yy / 120.0) + 20.0 * np.cos(xx / 90.0)
    arr = np.stack([r, g, b], axis=-1)
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")
    d = ImageDraw.Draw(im)
    # Sharp white top-left clipped activity rect (53.3% W x 42.7% H)
    cw, ch = int(w * 0.533), int(h * 0.427)
    d.rectangle([0, 0, cw, ch], fill=(252, 252, 252))
    for y in range(70, ch - 30, 28):
        d.rectangle([16, y, cw - 12, y + 12], fill=(20, 20, 20))
    im.save(path, quality=92)
    return path


def _make_video_frame(path: Path, shift_px: int, spinner_only: bool = False) -> Path:
    h, w = 800, 360
    arr = np.zeros((h, w, 3), dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    if spinner_only:
        # Static video everywhere except a tiny 20x20 blinking spinner in top-right of ROI
        arr[:, :, 0] = (xx * 0.5) % 200
        arr[:, :, 1] = (yy * 0.3) % 200
        arr[:, :, 2] = 90
        val = 255 if (shift_px % 2 == 0) else 10
        arr[150:170, 280:300, :] = val
    else:
        # Genuine moving checkerboard/wave video across whole viewport
        arr[:, :, 0] = 128 + 110 * np.sin((xx + shift_px * 25) / 22.0)
        arr[:, :, 1] = 128 + 110 * np.cos((yy + shift_px * 19) / 26.0)
        arr[:, :, 2] = 128 + 100 * np.sin((xx + yy + shift_px * 31) / 30.0)
    return _save_arr(path, arr)


def run_all() -> int:
    passed = 0

    def check(cond: bool, label: str) -> None:
        nonlocal passed
        assert cond, f"FAIL: {label}"
        passed += 1
        print(f"  [{passed:02d}] PASS: {label}")

    with tempfile.TemporaryDirectory(prefix="l4-oracle-test-") as td:
        tmp = Path(td)

        # 1-6: Poisoned ViewTree dialogs MUST all fail closed
        for idx, (txt, want_cat) in enumerate([
            ("App keeps stopping", "app_stopped"),
            ("Unable to install bootstrap: /data/data/com.termux/files not found", "bootstrap_error"),
            ("This device does not meet minimum requirements and is not supported by Flipboard", "device_unsupported"),
            ("App won't run without Google Play services", "gms_missing"),
            ('No results were found for "bbc news"', "empty_search"),
            ("Something went wrong. Please check your network error.", "fatal_load_error"),
        ], 1):
            p, cat, _ = o.detect_poison_viewtree(["Home", txt, "OK"])
            check(p and cat == want_cat, f"poison dialog rejected ({want_cat})")
            v, _ = o.evaluate_journey_verdict(
                pkg="com.example.app", fg_after="com.example.app", same_pid=True,
                faults=[], fatal_exception=False, bg_fg_ok=True,
                vt_texts=["Home", txt], functional_ok=True,
            )
            check(v == "FAIL_POISON_DIALOG", f"verdict fails closed on {want_cat} -> {v}")

        # 7: Clean ViewTree passes poison check
        p, _, _ = o.detect_poison_viewtree(["Global News Podcast", "BBC World Service", "Subscribe", "00:27:12"])
        check(not p, "clean ViewTree passes poison filter")

        # 8-9: Window clip detector rejects clipped window and accepts full-screen UI
        clipped_img = _make_clipped_window(tmp / "clipped.jpeg")
        full_img = _make_fullscreen_ui(tmp / "fullscreen.jpeg")
        c_bad = o.detect_window_clip(clipped_img)
        c_ok = o.detect_window_clip(full_img)
        check(c_bad["clipped"] is True, f"clipped 53%x42% window detected ({c_bad})")
        check(c_ok["clipped"] is False, f"full-screen UI not falsely flagged as clipped ({c_ok})")
        v_clip, _ = o.evaluate_journey_verdict(
            pkg="com.zhiliaoapp.musically", fg_after="com.zhiliaoapp.musically", same_pid=True,
            faults=[], fatal_exception=False, bg_fg_ok=True, clip_info=c_bad, functional_ok=True,
        )
        check(v_clip == "FAIL_WINDOW_CLIP", f"verdict fails closed on clipped window -> {v_clip}")

        # 10-12: Temporal 3-frame video motion oracle rejects frozen & tiny blinking spinner, accepts real video
        s0 = _make_video_frame(tmp / "spin0.jpeg", 0, spinner_only=True)
        s1 = _make_video_frame(tmp / "spin1.jpeg", 1, spinner_only=True)
        s2 = _make_video_frame(tmp / "spin2.jpeg", 2, spinner_only=True)
        m_spin = o.check_temporal_video_motion([s0, s1, s2])
        check(m_spin["moving"] is False, f"tiny blinking spinner rejected as non-video ({m_spin})")

        m_frozen = o.check_temporal_video_motion([s0, s0, s0])
        check(m_frozen["moving"] is False, f"frozen video rejected ({m_frozen})")

        v0 = _make_video_frame(tmp / "vid0.jpeg", 0, spinner_only=False)
        v1 = _make_video_frame(tmp / "vid1.jpeg", 1, spinner_only=False)
        v2 = _make_video_frame(tmp / "vid2.jpeg", 2, spinner_only=False)
        m_vid = o.check_temporal_video_motion([v0, v1, v2])
        check(m_vid["moving"] is True and m_vid["cov01"] >= 0.5, f"genuine 3-frame video motion accepted ({m_vid})")

        # 13-15: SA 3009 audio parser rejects paused/stopped streams and accepts RUNNING (rendererState / rendererStatus 2)
        a_paused = o.parse_sa3009_audio("audiorenderer stream size : 1\n - rendererState : 5\n samplingRate : 48000")
        a_running = o.parse_sa3009_audio("audiorenderer stream size : 1\n - rendererState : 2\n samplingRate : 48000")
        a_running_status = o.parse_sa3009_audio("audiorenderer stream size : 1\n - rendererStatus : 2\n samplingRate : 48000")
        check(a_paused["active"] is False, f"paused SA3009 audio (state 5) rejected ({a_paused})")
        check(a_running["active"] is True and a_running["running_streams"] == 1, f"RUNNING SA3009 audio (state 2) accepted ({a_running})")
        check(a_running_status["active"] is True and a_running_status["running_streams"] == 1, f"RUNNING SA3009 audio (rendererStatus 2) accepted ({a_running_status})")

        # 16-20: Verdict gate rejects silent audio, frozen video + audio, process death, launcher exit, rotation fail; accepts genuine PASS_FULL_AV
        v_vid_only, _ = o.evaluate_journey_verdict(
            pkg="com.video", fg_after="com.video", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, require_av=True, temporal_motion=m_vid, audio_info=a_paused, functional_ok=True,
        )
        check(v_vid_only == "PARTIAL_VIDEO_ONLY", f"video + paused audio downgraded to PARTIAL_VIDEO_ONLY ({v_vid_only})")

        v_aud_only, _ = o.evaluate_journey_verdict(
            pkg="com.zhiliaoapp.musically", fg_after="com.zhiliaoapp.musically", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, require_av=True, temporal_motion=m_frozen, audio_info=a_running_status, functional_ok=True,
        )
        check(v_aud_only == "PARTIAL_AUDIO_ONLY", f"frozen video + RUNNING audio downgraded to PARTIAL_AUDIO_ONLY ({v_aud_only})")

        v_dead, _ = o.evaluate_journey_verdict(
            pkg="com.app", fg_after="com.app", same_pid=False, faults=[], fatal_exception=False,
            bg_fg_ok=True, functional_ok=True,
        )
        check(v_dead == "FAIL_DIED", f"process restart (same_pid=False) rejected ({v_dead})")

        v_exit, _ = o.evaluate_journey_verdict(
            pkg="com.app", fg_after="com.ohos.sceneboard", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, functional_ok=True,
        )
        check(v_exit == "FAIL_EXITED", f"exit to launcher rejected ({v_exit})")

        v_rot, _ = o.evaluate_journey_verdict(
            pkg="com.app", fg_after="com.app", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, rotation_ok=False, functional_ok=True,
        )
        check(v_rot == "FAIL_ROTATION", f"broken orientation rotation rejected ({v_rot})")

        v_full, _ = o.evaluate_journey_verdict(
            pkg="com.video", fg_after="com.video", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, clip_info=c_ok, rotation_ok=True, require_av=True,
            temporal_motion=m_vid, audio_info=a_running, functional_ok=True,
        )
        check(v_full == "PASS_FULL_AV", f"genuine full-screen 3-frame video + RUNNING SA3009 audio accepted ({v_full})")

        # 21-26: Two-layer hardware-attributed SA 3001 HPAE + SA 3009 audio oracle checks
        real_sa3001_dump = """
Hpae AudioServer Playback sink Dump:

Speaker:
Nodes Connect Graph Structure (Total nodes: 11, Total Roots: 4)

Tree 3 (Root: hpaeSinkOutputNode):
hpaeSinkOutputNode: sessionId[0],nodeId[111],rate[48000],ch[2],bw[1],len[960],scene[9],streamType[-1]
|___ hpaeMixerNode: sessionId[0],nodeId[112],rate[48000],ch[2],bw[1],len[960],scene[9],streamType[-1], Parents[1]
     |___ hpaeSinkInputNode: sessionId[100014],nodeId[211],rate[48000],ch[1],bw[1],len[960],scene[7],streamType[1], Parents[1]

Playback Streams
- 1 Playback stream (s) available:
  Stream 1
  - Stream Id: 100014
  - Device Name: Speaker
  - Application Name: org.videolan.vlc
  - Process Id: 19704
  - User Id: 20010135
  - Stream Configuration: s16le 1ch 48000Hz
  - Status: RUNNING
"""
        real_sa3009_vol100 = (
            "audiorenderer stream size : 1\n - rendererStatus : 2\n - streamId : 100014\n"
            " - samplingRate : 48000\n - rendererState : 2\n - appVolume : 100\n"
        )
        real_sa3009_muted = real_sa3009_vol100.replace("appVolume : 100", "appVolume : 0")

        h_ok = o.parse_sa3001_hpae_audio(real_sa3001_dump, expected_pkg="org.videolan.vlc", expected_pid=19704)
        m_ok = o.merge_audio_probes(o.parse_sa3009_audio(real_sa3009_vol100), h_ok)
        check(h_ok["active"] is True and m_ok["active"] is True and m_ok["hpae_verified"] is True,
              f"SA3001+SA3009 matching pkg/pid wired RUNNING audio accepted ({m_ok})")

        h_foreign = o.parse_sa3001_hpae_audio(real_sa3001_dump, expected_pkg="com.google.android.youtube")
        m_foreign = o.merge_audio_probes(o.parse_sa3009_audio(real_sa3009_vol100), h_foreign)
        check(h_foreign["active"] is False and m_foreign["active"] is False,
              f"foreign-app SA3001 audio spoof rejected ({h_foreign})")

        h_wrong_pid = o.parse_sa3001_hpae_audio(real_sa3001_dump, expected_pkg="org.videolan.vlc", expected_pid=99999)
        check(h_wrong_pid["active"] is False, f"wrong-PID SA3001 audio spoof rejected ({h_wrong_pid})")

        unwired_sa3001 = real_sa3001_dump.replace("Root: hpaeSinkOutputNode", "Root: hpaeRenderEffectNode")
        h_unwired = o.parse_sa3001_hpae_audio(unwired_sa3001, expected_pkg="org.videolan.vlc")
        check(h_unwired["active"] is False, f"disconnected HPAE graph rejected ({h_unwired})")

        a_muted = o.parse_sa3009_audio(real_sa3009_muted)
        m_muted = o.merge_audio_probes(a_muted, h_ok)
        check(a_muted["muted"] is True and a_muted["active"] is False and m_muted["active"] is False,
              f"muted appVolume=0 stream rejected ({a_muted})")

        # 27-30: Visual anomaly oracle (dead black/white GPU void with tiny spinner vs genuine UI)
        dead_black = np.full((800, 360, 3), 2.0, dtype=np.float32)
        # Put a tiny 14x14 bright white dot inside body so raw stddev rises > 5 while 99% is dead black!
        dead_black[390:404, 173:187, :] = 255.0
        dead_black_p = _save_arr(tmp / "dead_black.jpeg", dead_black)
        va_black = o.detect_visual_anomaly(dead_black_p)
        check(va_black["anomalous"] is True and va_black["kind"] == "dead_black_void",
              f"dead black GPU void with tiny bright dot caught ({va_black})")
        v_void, _ = o.evaluate_journey_verdict(
            pkg="com.video", fg_after="com.video", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, visual_anomaly=va_black, functional_ok=True,
        )
        check(v_void == "FAIL_VISUAL_ANOMALY", f"verdict fails closed on dead black GPU void -> {v_void}")

        va_full = o.detect_visual_anomaly(full_img)
        check(va_full["anomalous"] is False, f"genuine full-screen UI passes visual anomaly check ({va_full})")

        va_clip = o.detect_visual_anomaly(clipped_img)
        v_va_clip, _ = o.evaluate_journey_verdict(
            pkg="com.video", fg_after="com.video", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, visual_anomaly=va_clip, functional_ok=True,
        )
        check(va_clip["anomalous"] is True and v_va_clip == "FAIL_WINDOW_CLIP",
              f"visual anomaly propagates window_clip -> FAIL_WINDOW_CLIP ({va_clip})")

        # 31-32: Blurred SceneBoard wallpaper (BG/FG LIFECYCLE_TIMEOUT scene loss) caught cleanly
        h, w = 800, 360
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        wp = np.stack([
            75.0 + 35.0 * np.sin(yy / 140.0) + 18.0 * np.cos(xx / 110.0),
            120.0 + 32.0 * np.sin(yy / 130.0) + 22.0 * np.cos(xx / 100.0),
            178.0 + 36.0 * np.sin(yy / 120.0) + 20.0 * np.cos(xx / 95.0),
        ], axis=-1)
        wp_p = _save_arr(tmp / "blurred_wallpaper.jpeg", wp)
        va_wp = o.detect_visual_anomaly(wp_p)
        check(va_wp["anomalous"] is True and va_wp["kind"] == "blurred_wallpaper",
              f"blurred SceneBoard wallpaper detected ({va_wp})")
        v_wp, _ = o.evaluate_journey_verdict(
            pkg="com.video", fg_after="com.video", same_pid=True, faults=[], fatal_exception=False,
            bg_fg_ok=True, visual_anomaly=va_wp, functional_ok=True,
        )
        check(v_wp == "FAIL_VISUAL_ANOMALY",
              f"verdict fails closed on blurred_wallpaper -> {v_wp}")

        # 33-34: Landscape (2400x1080) blurred SceneBoard wallpaper vs landscape sharp UI
        lh, lw = 360, 800
        lyy, lxx = np.mgrid[0:lh, 0:lw].astype(np.float32)
        lwp = np.stack([
            72.0 + 34.0 * np.sin(lyy / 110.0) + 20.0 * np.cos(lxx / 180.0),
            118.0 + 30.0 * np.sin(lyy / 100.0) + 24.0 * np.cos(lxx / 160.0),
            174.0 + 38.0 * np.sin(lyy / 95.0) + 22.0 * np.cos(lxx / 150.0),
        ], axis=-1)
        lwp_p = _save_arr(tmp / "landscape_blurred_wallpaper.jpeg", lwp)
        va_lwp = o.detect_visual_anomaly(lwp_p)
        check(va_lwp["anomalous"] is True and va_lwp["kind"] == "blurred_wallpaper",
              f"landscape blurred SceneBoard wallpaper detected ({va_lwp})")

        lim = Image.new("RGB", (800, 360), (28, 36, 48))
        ld = ImageDraw.Draw(lim)
        for x in range(40, 740, 120):
            ld.rectangle([x, 50, x + 90, 290], fill=(220, 170, 50), outline=(10, 10, 10), width=3)
            ld.text((x + 12, 140), f"LVL {x}", fill=(20, 20, 20))
        lui_p = tmp / "landscape_ui.jpeg"
        lim.save(lui_p, quality=92)
        va_lui = o.detect_visual_anomaly(lui_p)
        check(va_lui["anomalous"] is False, f"sharp landscape game UI passes visual anomaly check ({va_lui})")

        # 35-36: Periodic Mesa/Adreno GPU stipple detector (synthetic 16px periodic dashes vs dense clean text)
        stip = np.full((600, 960, 3), 210.0, dtype=np.float32)
        for yy in range(40, 560, 16):
            for xx in range(32, 930, 16):
                stip[yy : yy + 2, xx : xx + 4, :] = 10.0
        stip_p = _save_arr(tmp / "gpu_stipple.jpeg", stip)
        st_hit = o.detect_periodic_stipple(stip_p)
        check(
            st_hit["stippled"] is True and st_hit["col_period_px"] in (15, 16, 17),
            f"periodic 16px GPU stipple detected ({st_hit})",
        )
        txt_im = Image.new("RGB", (600, 960), (248, 248, 248))
        td = ImageDraw.Draw(txt_im)
        for row in range(60, 880, 26):
            td.text((28, row), "The quick brown fox jumps over the lazy dog 1234567890", fill=(20, 20, 20))
        txt_p = tmp / "dense_clean_text.jpeg"
        txt_im.save(txt_p, quality=92)
        st_clean = o.detect_periodic_stipple(txt_p)
        check(st_clean["stippled"] is False, f"dense clean article text not falsely flagged as stipple ({st_clean})")

        # 37: Bright-chromatic periodic 16px GPU stipple (#621 blue dots on dark purple) detected
        bstip = np.full((600, 960, 3), 24.0, dtype=np.float32)
        bstip[:, :, 2] = 68.0
        for yy in range(40, 560, 16):
            for xx in range(32, 930, 16):
                bstip[yy : yy + 2, xx : xx + 3, 0] = 20.0
                bstip[yy : yy + 2, xx : xx + 3, 1] = 130.0
                bstip[yy : yy + 2, xx : xx + 3, 2] = 255.0
        bstip_p = _save_arr(tmp / "gpu_bright_stipple.jpeg", bstip)
        st_bhit = o.detect_periodic_stipple(bstip_p)
        check(
            st_bhit["stippled"] is True
            and st_bhit.get("mode") == "bright_chromatic"
            and st_bhit["col_period_px"] in (15, 16, 17),
            f"bright-chromatic 16px GPU stipple detected ({st_bhit})",
        )

        # 38-52: r6h Audio Anti-Spoofing & Stream Corroboration Invariants
        # (stray RUNNING token, mixed multi-stream mute/pause, SA3001 vs SA3009 skew,
        #  cross-stream_id frame-delta rejection, bounded <=4s re-read, ALSA PCM counters)
        vol_unmuted = o.parse_sa3009_system_volume(
            " - MUSIC: 6\n MUSIC: mute = 0  minLevel = 0  maxLevel = 15  defaultLevel = 7\n"
        )
        vol_muted = o.parse_sa3009_system_volume(
            " - MUSIC: 0\n MUSIC: mute = 1  minLevel = 0  maxLevel = 15  defaultLevel = 7\n"
        )

        # 38: Stray RUNNING token in unrelated subsystem cannot spoof SA 3009 audio
        stray_running_dump = (
            "audiorenderer stream size : 1\n"
            " - streamId : 100950\n"
            " - rendererState : 5\n"
            " - appVolume : 100\n"
            "OtherAudioPolicySubsystem: RUNNING\n"
        )
        a_stray = o.parse_sa3009_audio(stray_running_dump)
        check(
            a_stray["active"] is False and a_stray["running_streams"] == 0 and not a_stray["usable_ids"],
            f"stray foreign RUNNING token rejected in SA3009 ({a_stray})",
        )

        # 39: Mixed 2-stream SA 3009 (stream 1 RUNNING+vol=0, stream 2 PAUSED+vol=100) cannot combine credit
        mixed_sa3009 = (
            "audiorenderer stream size : 2\n"
            " - streamId : 100950\n - rendererState : 2\n - appVolume : 0\n"
            " - streamId : 100951\n - rendererState : 5\n - appVolume : 100\n"
        )
        a_mixed = o.parse_sa3009_audio(mixed_sa3009)
        check(
            a_mixed["active"] is False and a_mixed["usable_ids"] == [],
            f"mixed muted-running + paused-unmuted streams rejected ({a_mixed})",
        )

        # 40: Truncated SA 3009 dump (header says 2, only 1 rendererState) fails closed
        trunc_sa3009 = "audiorenderer stream size : 2\n - streamId : 100950\n - rendererState : 2\n - appVolume : 100\n"
        a_trunc = o.parse_sa3009_audio(trunc_sa3009)
        check(a_trunc["consistent"] is False and a_trunc["active"] is False, f"truncated SA3009 rejected ({a_trunc})")

        # 41: SA 3001 wired stream 100014 vs SA 3009 usable stream 100015 flagged as service_skew & rejected
        sa3009_other_id = o.parse_sa3009_audio(real_sa3009_vol100.replace("100014", "100015"))
        m_skew = o.merge_audio_probes(sa3009_other_id, h_ok, sa3009_volume=vol_unmuted)
        check(
            m_skew["active"] is False
            and m_skew["service_skew"] is True
            and m_skew["corroborated_stream_ids"] == [],
            f"SA3001 vs SA3009 disjoint stream_id flagged as service_skew and rejected ({m_skew})",
        )

        # 42: ALSA PCM playback counter parser accepts valid RUNNING playback, ignores capture (pcm0c), rejects truncated
        pcm_raw_t0 = (
            "/proc/asound/card0/pcm0p/sub0/status\n"
            "state: RUNNING\n"
            "hw_ptr : 96000\n"
            "appl_ptr : 120000\n"
            "rate: 48000 (48000/1)\n"
            "/proc/asound/card0/pcm0c/sub0/status\n"
            "state: RUNNING\n"
            "hw_ptr : 1000\n"
            "appl_ptr : 2000\n"
            "rate: 48000 (48000/1)\n"
            "WL_PLAYBACK_END\n"
        )
        pcm_raw_t1 = pcm_raw_t0.replace("hw_ptr : 96000", "hw_ptr : 192000").replace("appl_ptr : 120000", "appl_ptr : 216000")
        pcm_t0 = o.parse_alsa_pcm_playback_counters(pcm_raw_t0)
        pcm_t1 = o.parse_alsa_pcm_playback_counters(pcm_raw_t1)
        pcm_trunc = o.parse_alsa_pcm_playback_counters(pcm_raw_t0.replace("WL_PLAYBACK_END", ""))
        check(
            pcm_t0["complete"] is True
            and list(pcm_t0["running_pcms"].keys()) == ["card0/pcm0p/sub0"]
            and pcm_trunc["complete"] is False,
            f"ALSA PCM playback-only parser accepts valid playback, ignores capture, rejects truncated ({pcm_t0})",
        )

        # 43: Same stream_id corroborated continuity with advancing PCM counters PASSES
        s_ok_0 = dict(
            o.merge_audio_probes(o.parse_sa3009_audio(real_sa3009_vol100), h_ok, sa3009_volume=vol_unmuted, pcm_counters=pcm_t0),
            at=10.0,
        )
        s_ok_1 = dict(
            o.merge_audio_probes(o.parse_sa3009_audio(real_sa3009_vol100), h_ok, sa3009_volume=vol_unmuted, pcm_counters=pcm_t1),
            at=12.0,
        )
        c_ok = o.verify_audio_stream_continuity([s_ok_0, s_ok_1], require_pcm_progress=True)
        check(
            c_ok["verified"] is True
            and c_ok["stream_ids"] == [100014]
            and c_ok["pcm_progress"]["hw_frames"] == 96000,
            f"same-stream_id corroborated audio + advancing PCM verified ({c_ok})",
        )

        # 44: Cross-stream_id switch (100014 -> 100015) MUST reject the whole group & never return frame deltas!
        h_next = o.parse_sa3001_hpae_audio(
            real_sa3001_dump.replace("100014", "100015"), expected_pkg="org.videolan.vlc", expected_pid=19704
        )
        s_next_1 = dict(
            o.merge_audio_probes(sa3009_other_id, h_next, sa3009_volume=vol_unmuted, pcm_counters=pcm_t1),
            at=12.0,
        )
        c_cross = o.verify_audio_stream_continuity([s_ok_0, s_next_1], require_pcm_progress=True)
        check(
            c_cross["verified"] is False
            and c_cross["reason"].startswith("cross_stream_id_switch")
            and c_cross["pcm_progress"] is None,
            f"cross-stream_id switch rejected as a group with zero frame credit ({c_cross})",
        )

        # 45: Muted system MUSIC volume with advancing hardware PCM counters MUST fail closed!
        s_muted_0 = dict(
            o.merge_audio_probes(o.parse_sa3009_audio(real_sa3009_vol100), h_ok, sa3009_volume=vol_muted, pcm_counters=pcm_t0),
            at=10.0,
        )
        s_muted_1 = dict(
            o.merge_audio_probes(o.parse_sa3009_audio(real_sa3009_vol100), h_ok, sa3009_volume=vol_muted, pcm_counters=pcm_t1),
            at=12.0,
        )
        c_muted = o.verify_audio_stream_continuity([s_muted_0, s_muted_1], require_pcm_progress=True)
        check(
            c_muted["verified"] is False and "muted_stream" in c_muted["reason"],
            f"muted MUSIC stream with advancing PCM rejected ({c_muted})",
        )

        # 46: Unresolved service skew in window MUST fail closed
        s_skew_1 = dict(m_skew, at=12.0)
        c_skew = o.verify_audio_stream_continuity([s_ok_0, s_skew_1])
        check(
            c_skew["verified"] is False and "unresolved_service_skew" in c_skew["reason"],
            f"unresolved SA3001/SA3009 service skew rejected ({c_skew})",
        )

        # 47: Bounded corroborating re-read (<= 4.0s) after transient skew onto new stream 100015 ACCEPTED
        s_recheck_0 = dict(
            o.merge_audio_probes(sa3009_other_id, h_next, sa3009_volume=vol_unmuted, pcm_counters=pcm_t0),
            at=10.0,
            recheck={
                "initial_skew_at": 8.5,
                "recheck_at": 10.0,
                "initial_sa3001_wired_ids": [100014],
                "initial_sa3009_usable_ids": [100015],
                "converged_stream_ids": [100015],
            },
        )
        c_recheck_ok = o.verify_audio_stream_continuity([s_recheck_0, s_next_1], max_reread_gap_s=4.0, require_pcm_progress=True)
        check(
            c_recheck_ok["verified"] is True and c_recheck_ok["stream_ids"] == [100015],
            f"bounded <=4s corroborating re-read after skew accepted ({c_recheck_ok})",
        )

        # 48: Stale re-read exceeding 4.0s bound MUST fail closed
        s_recheck_late = dict(s_recheck_0, recheck={**s_recheck_0["recheck"], "initial_skew_at": 4.0, "recheck_at": 10.0})
        c_recheck_late = o.verify_audio_stream_continuity([s_recheck_late, s_next_1], max_reread_gap_s=4.0)
        check(
            c_recheck_late["verified"] is False and "reread_gap_exceeded" in c_recheck_late["reason"],
            f"stale >4s skew re-read rejected ({c_recheck_late})",
        )

        # 49: Stalled/frozen ALSA PCM counters (hw_ptr unchanged) MUST fail closed when PCM checked
        s_stalled_1 = dict(
            o.merge_audio_probes(o.parse_sa3009_audio(real_sa3009_vol100), h_ok, sa3009_volume=vol_unmuted, pcm_counters=pcm_t0),
            at=12.0,
        )
        c_stalled = o.verify_audio_stream_continuity([s_ok_0, s_stalled_1], require_pcm_progress=True)
        check(
            c_stalled["verified"] is False and c_stalled["reason"] == "pcm_counters_stalled",
            f"frozen ALSA PCM hardware counters rejected ({c_stalled})",
        )

        # 50: Non-monotonic timestamps MUST fail closed
        c_backwards = o.verify_audio_stream_continuity([s_ok_1, s_ok_0])
        check(
            c_backwards["verified"] is False and c_backwards["reason"] == "non_monotonic_timestamps",
            f"non-monotonic audio timestamps rejected ({c_backwards})",
        )

    print(f"\ntest_l4_oracles: ALL {passed} ADVERSARIAL CHECKS PASSED")
    return 0


class TestL4OraclesAdversarial(unittest.TestCase):
    def test_all_adversarial_oracles(self) -> None:
        self.assertEqual(run_all(), 0)


if __name__ == "__main__":
    raise SystemExit(run_all())
