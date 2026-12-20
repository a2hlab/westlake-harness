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

    print(f"\ntest_l4_oracles: ALL {passed} ADVERSARIAL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all())
