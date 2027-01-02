"""Unit & adversarial tests for Predict-First capability predictor, calibration scorer, and blind-holdout verifier (r6d)."""
from __future__ import annotations

import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "harness"))
sys.path.insert(0, str(REPO / "device"))

from westlake_gap import calibration_scorer as cs  # noqa: E402
from westlake_gap import predict_first as pf  # noqa: E402
import l4_oracles as oracles  # noqa: E402
import blind_holdout_verifier as bhv  # noqa: E402


def _encode_uleb128(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _build_minimal_dex(strings: list[str], type_indices: list[int], methods: list[tuple[int, int]]) -> bytes:
    """Build a valid minimal DEX 035 binary containing string_ids, type_ids, and method_ids."""
    header_size = 112
    str_ids_off = header_size
    type_ids_off = str_ids_off + len(strings) * 4
    meth_ids_off = type_ids_off + len(type_indices) * 4
    data_off = meth_ids_off + len(methods) * 8

    str_data = bytearray()
    str_offsets: list[int] = []
    for s in strings:
        str_offsets.append(data_off + len(str_data))
        raw = s.encode("utf-8")
        str_data.extend(_encode_uleb128(len(s)))
        str_data.extend(raw)
        str_data.append(0)

    buf = bytearray(header_size)
    buf[0:8] = b"dex\n035\x00"
    struct.pack_into("<I", buf, 36, header_size)
    struct.pack_into("<II", buf, 56, len(strings), str_ids_off)
    struct.pack_into("<II", buf, 64, len(type_indices), type_ids_off)
    struct.pack_into("<II", buf, 88, len(methods), meth_ids_off)

    for off in str_offsets:
        buf.extend(struct.pack("<I", off))
    for ti in type_indices:
        buf.extend(struct.pack("<I", ti))
    for cls_idx, name_idx in methods:
        buf.extend(struct.pack("<HHI", cls_idx, 0, name_idx))
    buf.extend(str_data)
    struct.pack_into("<I", buf, 32, len(buf))
    return bytes(buf)


def _make_fake_apk(
    dst: Path,
    *,
    dex_bytes: bytes,
    extra_entries: dict[str, bytes] | None = None,
) -> Path:
    with zipfile.ZipFile(dst, "w") as zf:
        zf.writestr("classes.dex", dex_bytes)
        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)
    return dst


class TestPredictFirstAndCalibration(unittest.TestCase):
    def test_minimal_dex_parser_extracts_strings_types_and_methods(self) -> None:
        dex = _build_minimal_dex(
            strings=[
                "Landroidx/core/splashscreen/SplashScreen;",
                "setOnExitAnimationListener",
                "Landroid/media/AudioTrack;",
                "play",
            ],
            type_indices=[0, 2],
            methods=[(0, 1), (1, 3)],
        )
        strings, types, methods = pf.extract_dex_symbols(dex)
        self.assertIn("Landroidx/core/splashscreen/SplashScreen;", types)
        self.assertIn("Landroidx/core/splashscreen/SplashScreen;->setOnExitAnimationListener", methods)
        self.assertIn("Landroid/media/AudioTrack;->play", methods)
        self.assertIn("setOnExitAnimationListener", strings)

    def test_splash_exit_listener_predicts_fail_on_pre_r6b_and_pass_on_r6c(self) -> None:
        dex = _build_minimal_dex(
            strings=["Landroidx/core/splashscreen/SplashScreen;", "setOnExitAnimationListener"],
            type_indices=[0],
            methods=[(0, 1)],
        )
        fake_manifest = {
            "package": "apps.r.calculator",
            "version_name": "9.1.8",
            "version_code": "1",
            "min_sdk": 24,
            "target_sdk": 34,
            "application_label": "Calculator",
            "launcher_activity": "apps.r.calculator.Theme.LightGreen",
            "permissions": [],
            "features": [],
            "declared_services": [],
            "declared_receivers": [],
            "declared_providers": [],
            "has_bind_vpn_service": False,
            "has_bind_accessibility_service": False,
            "has_bind_device_admin": False,
            "has_appwidget_receiver": False,
            "foreground_service_types": [],
        }
        with tempfile.TemporaryDirectory() as td:
            apk = _make_fake_apk(Path(td) / "calc.apk", dex_bytes=dex)
            with mock.patch.object(pf, "_parse_aapt2_manifest", return_value=fake_manifest):
                fc_old = pf.predict_apk(apk, profile_name="westlake_pre_r6b_legacy")
                fc_new = pf.predict_apk(apk, profile_name="westlake_r6c_v3_op6t")

        self.assertEqual(fc_old["overall_launch_prediction"], pf.PREDICT_FAIL)
        self.assertIn("splash_exit_listener", fc_old["startup_blockers"])
        self.assertEqual(fc_new["overall_launch_prediction"], pf.PREDICT_PASS)
        self.assertEqual(fc_new["startup_blockers"], [])
        self.assertTrue(pf.verify_forecast_digest(fc_old))
        self.assertTrue(pf.verify_forecast_digest(fc_new))

    def test_32bit_only_apk_predicts_launch_fail(self) -> None:
        dex = _build_minimal_dex(strings=["Lcom/example/Old;"], type_indices=[0], methods=[])
        fake_manifest = {
            "package": "com.example.old32",
            "version_name": "1.0",
            "version_code": "1",
            "min_sdk": 21,
            "target_sdk": 30,
            "application_label": "Old32",
            "launcher_activity": "com.example.old32.MainActivity",
            "permissions": [],
            "features": [],
            "declared_services": [],
            "declared_receivers": [],
            "declared_providers": [],
            "has_bind_vpn_service": False,
            "has_bind_accessibility_service": False,
            "has_bind_device_admin": False,
            "has_appwidget_receiver": False,
            "foreground_service_types": [],
        }
        with tempfile.TemporaryDirectory() as td:
            apk = _make_fake_apk(
                Path(td) / "old32.apk",
                dex_bytes=dex,
                extra_entries={"lib/armeabi-v7a/libnative.so": b"\x7fELF"},
            )
            with mock.patch.object(pf, "_parse_aapt2_manifest", return_value=fake_manifest):
                fc = pf.predict_apk(apk, profile_name="westlake_r6c_v3_op6t")
        self.assertEqual(fc["overall_launch_prediction"], pf.PREDICT_FAIL)
        self.assertIn("abi_arm64_missing", fc["startup_blockers"])

    def test_vpn_core_app_predicts_launch_pass_but_core_fail(self) -> None:
        dex = _build_minimal_dex(
            strings=["Landroid/net/VpnService$Builder;", "establish"],
            type_indices=[0],
            methods=[(0, 1)],
        )
        fake_manifest = {
            "package": "org.example.vpn",
            "version_name": "2.0",
            "version_code": "2",
            "min_sdk": 26,
            "target_sdk": 34,
            "application_label": "VpnApp",
            "launcher_activity": "org.example.vpn.HomeActivity",
            "permissions": ["android.permission.INTERNET"],
            "features": [],
            "declared_services": ["org.example.vpn.TunnelService"],
            "declared_receivers": [],
            "declared_providers": [],
            "has_bind_vpn_service": True,
            "has_bind_accessibility_service": False,
            "has_bind_device_admin": False,
            "has_appwidget_receiver": False,
            "foreground_service_types": [],
        }
        with tempfile.TemporaryDirectory() as td:
            apk = _make_fake_apk(Path(td) / "vpn.apk", dex_bytes=dex)
            with mock.patch.object(pf, "_parse_aapt2_manifest", return_value=fake_manifest):
                fc = pf.predict_apk(apk, profile_name="westlake_r6c_v3_op6t")
        self.assertEqual(fc["overall_launch_prediction"], pf.PREDICT_PASS)
        self.assertEqual(fc["overall_core_prediction"], pf.PREDICT_FAIL)
        self.assertIn("vpn_service", fc["core_blockers"])
        self.assertIn("vpn_capability_check", fc["required_runtime_oracles"])

    def test_sa3009_system_volume_fails_closed_when_muted(self) -> None:
        unmuted_dump = """
Stream Volumes:
 - MUSIC: 5
Volume config of streams:
 MUSIC: mute = 0  minLevel = 0  maxLevel = 15  defaultLevel = 7
"""
        muted_zero = """
Stream Volumes:
 - MUSIC: 0
Volume config of streams:
 MUSIC: mute = 0  minLevel = 0  maxLevel = 15  defaultLevel = 7
"""
        muted_flag = """
Stream Volumes:
 - MUSIC: 5
Volume config of streams:
 MUSIC: mute = 1  minLevel = 0  maxLevel = 15  defaultLevel = 7
"""
        v_ok = oracles.parse_sa3009_system_volume(unmuted_dump)
        v_zero = oracles.parse_sa3009_system_volume(muted_zero)
        v_flag = oracles.parse_sa3009_system_volume(muted_flag)
        v_empty = oracles.parse_sa3009_system_volume("")

        self.assertTrue(v_ok["speaker_enabled"])
        self.assertFalse(v_zero["speaker_enabled"])
        self.assertFalse(v_flag["speaker_enabled"])
        self.assertFalse(v_empty["speaker_enabled"])

        # Even if SA 3009 + SA 3001 report active RUNNING hardware audio, muted system MUSIC MUST fail closed!
        sa3009_active = {"active": True, "running_streams": 1}
        sa3001_active = {"available": True, "active": True}
        merged_ok = oracles.merge_audio_probes(sa3009_active, sa3001_active, sa3009_volume=v_ok)
        merged_muted = oracles.merge_audio_probes(sa3009_active, sa3001_active, sa3009_volume=v_zero)
        self.assertTrue(merged_ok["active"])
        self.assertFalse(merged_muted["active"])
        self.assertFalse(merged_muted["speaker_enabled"])
        self.assertEqual(merged_muted["muted_reason"], "stream_music_volume_zero")

    def test_calibration_scorer_detects_tampering_and_temporal_violations(self) -> None:
        fc = pf.freeze_forecast({
            "package": "com.example.test",
            "apk_sha256": "a" * 64,
            "runtime_jar_sha256": "b" * 64,
            "frozen_at_utc": "2027-01-01T21:00:00Z",
            "overall_launch_prediction": pf.PREDICT_PASS,
            "overall_core_prediction": pf.PREDICT_PASS,
            "startup_blockers": [],
            "core_blockers": [],
            "degraded_features": [],
            "feature_predictions": {
                "launcher_activity_startup": {"prediction": pf.PREDICT_PASS},
                "exact_alarm_wakeup": {"prediction": pf.PREDICT_DEGRADED},
            },
        })
        obs = {
            "package": "com.example.test",
            "apk_sha256": "a" * 64,
            "runtime_jar_sha256": "b" * 64,
            "trial_started_at_utc": "2027-01-01T21:01:00Z",
            "observed_launch_verdict": cs.ACTUAL_PASS,
            "observed_core_verdict": cs.ACTUAL_PASS,
            "observed_features": {
                "launcher_activity_startup": {"outcome": cs.ACTUAL_PASS, "detail": "ok"},
                "exact_alarm_wakeup": {"outcome": cs.ACTUAL_UNVERIFIED, "detail": "not tested"},
            },
        }
        res_ok = cs.score_cohort([fc], [obs])
        self.assertTrue(res_ok["integrity_all_ok"])
        self.assertEqual(res_ok["launch_calibration"]["tp"], 1)
        self.assertEqual(res_ok["feature_calibration"]["unverified_count"], 1)

        # Tamper with forecast after freezing
        tampered = dict(fc)
        tampered["overall_core_prediction"] = pf.PREDICT_FAIL
        res_tamp = cs.score_cohort([tampered], [obs])
        self.assertFalse(res_tamp["integrity_all_ok"])

        # Observation predates forecast (retroactive cheating!)
        retro_obs = dict(obs)
        retro_obs["trial_started_at_utc"] = "2027-01-01T20:59:00Z"
        res_retro = cs.score_cohort([fc], [retro_obs])
        self.assertFalse(res_retro["integrity_all_ok"])

    def test_blind_verifier_splash_stall_and_muted_audio_adjudication(self) -> None:
        stalled, reason = bhv.detect_splash_stall(
            vt_count_t1=1,
            vt_count_t2=1,
            ocr_t1="",
            ocr_t2="",
            vis_t2={"anomalous": False, "content_stddev": 8.5},
            rms_t1_t2=0.1,
        )
        self.assertTrue(stalled)
        self.assertIn("stuck_on_splash", reason)

        # Muted audio must fail core functionality for an audio-core app!
        fc_audio = {
            "feature_predictions": {
                "launcher_activity_startup": {"prediction": pf.PREDICT_PASS, "core": True},
                "audio_playback_unmuted": {"prediction": pf.PREDICT_PASS, "core": True},
            }
        }
        adj = bhv.adjudicate_blind_observation(
            forecast=fc_audio,
            launch_ok=True,
            splash_stalled=False,
            splash_reason="",
            alive_after_interact=True,
            same_pid=True,
            has_fatal_errors=False,
            poison_detected=False,
            poison_detail="",
            consistency={"consistent": True, "issues": []},
            interact_deltas=[12.0],
            vt_changed=True,
            bg_fg={"same_pid": True, "non_blank": True, "anomalous": False},
            audio_probe={"active": False, "speaker_enabled": False, "muted_reason": "stream_music_volume_zero"},
            vpn_probe=None,
        )
        self.assertEqual(adj["observed_launch_verdict"], cs.ACTUAL_PASS)
        self.assertEqual(adj["observed_core_verdict"], cs.ACTUAL_FAIL)
        self.assertEqual(adj["observed_features"]["audio_playback_unmuted"]["outcome"], cs.ACTUAL_FAIL)

    def test_pick_dynamic_controls_reads_xywh_schema_and_ocr_fallback(self) -> None:
        # Matches real `OhDevice.dump_view_tree` x/y/w/h output
        vt = [
            {"cls": "Button", "id": "btn_start", "x": 100, "y": 900, "w": 400, "h": 120, "clickable": True, "text": "Start"},
            {"cls": "Button", "id": "btn_delete", "x": 100, "y": 1100, "w": 400, "h": 120, "clickable": True, "text": "Delete all"},
        ]
        ctrls = bhv.pick_dynamic_controls(vt, screen_w=1080, screen_h=2340)
        self.assertEqual(len(ctrls), 1)
        self.assertEqual(ctrls[0]["cx"], 300)
        self.assertEqual(ctrls[0]["cy"], 960)
        self.assertIn("Start", ctrls[0]["label"])

        # Rejects off-screen ViewPager children (x >= screen_w)
        vt_offscreen = [
            {"cls": "TextView", "id": "offscreen_item", "x": 1120, "y": 500, "w": 600, "h": 100, "clickable": True, "text": "Radio Armisa"},
            {"cls": "Button", "id": "btn_visible", "x": 100, "y": 900, "w": 400, "h": 120, "clickable": True, "text": "Top Click"},
        ]
        ctrls_vis = bhv.pick_dynamic_controls(vt_offscreen, screen_w=1080, screen_h=2340)
        self.assertEqual(len(ctrls_vis), 1)
        self.assertIn("Top Click", ctrls_vis[0]["label"])

        # Flutter/Unity empty ViewTree falls back cleanly to OCR boxes
        ocr_boxes = [{"text": "Play", "cx": 540, "cy": 1400}]
        ctrls_ocr = bhv.pick_dynamic_controls([], screen_w=1080, screen_h=2340, ocr_boxes=ocr_boxes)
        self.assertEqual(len(ctrls_ocr), 1)
        self.assertEqual(ctrls_ocr[0]["cx"], 540)

    def test_minimal_light_mode_ui_not_falsely_killed_as_dead_white_void(self) -> None:
        # FreeOTP+ empty vault screen: high white_frac, stddev=11.3, 7 views, 6 OCR words
        vt = [{"cls": "TextView", "x": 40, "y": 200, "w": 400, "h": 60, "text": f"item{i}"} for i in range(7)]
        res = bhv.check_viewtree_visual_consistency(
            vt_views=vt,
            ocr_text="FreeOTP+ No OTP keys installed.",
            vis_anom={"anomalous": True, "kind": "dead_white_void", "content_stddev": 11.3},
            ui_obs=None,
        )
        self.assertTrue(res["consistent"])
        self.assertTrue(res["minimal_light_ui_override"])

        # True crashed blank white screen (0 views, 0 OCR words, stddev=1.0) MUST still fail closed!
        res_blank = bhv.check_viewtree_visual_consistency(
            vt_views=[],
            ocr_text="",
            vis_anom={"anomalous": True, "kind": "dead_white_void", "content_stddev": 1.0},
            ui_obs=None,
        )
        self.assertFalse(res_blank["consistent"])

    def test_ui_state_driver_dismisses_generic_welcome_skip_and_changelog_ok(self) -> None:
        import ui_state_driver as uisd
        obs_welcome = uisd.classify_ui_state(
            [{"cls": "Button", "text": "SKIP", "x": 40, "y": 2000, "w": 200, "h": 100}],
            "Welcome noice Focus, meditate and relax. Explore all the features by swipe left! SKIP",
        )
        self.assertEqual(obs_welcome.state, uisd.STATE_CONSENT_MODAL)
        obs_ch = uisd.classify_ui_state(
            [{"cls": "Button", "text": "OK", "x": 700, "y": 1500, "w": 180, "h": 90}],
            "Final Changelogs This is the last update for this app. OK",
        )
        self.assertEqual(obs_ch.state, uisd.STATE_CONSENT_MODAL)

    def test_manage_external_storage_and_godot_predicted_degraded(self) -> None:
        dex = _build_minimal_dex(
            strings=["android.settings.MANAGE_APP_ALL_FILES_ACCESS_PERMISSION", "Lcom/godot/game/GodotApp;"],
            type_indices=[1],
            methods=[],
        )
        fake_manifest = {
            "package": "io.gitlab.derjosef.jigsaw",
            "version_name": "1.3.0",
            "version_code": "13",
            "min_sdk": 21,
            "target_sdk": 34,
            "application_label": "Jigsaw",
            "launcher_activity": "com.godot.game.GodotApp",
            "permissions": ["android.permission.MANAGE_EXTERNAL_STORAGE"],
            "features": [],
            "declared_services": [],
            "declared_receivers": [],
            "declared_providers": [],
            "has_bind_vpn_service": False,
            "has_bind_accessibility_service": False,
            "has_bind_device_admin": False,
            "has_appwidget_receiver": False,
            "foreground_service_types": [],
        }
        with tempfile.TemporaryDirectory() as td:
            apk = _make_fake_apk(
                Path(td) / "jigsaw.apk",
                dex_bytes=dex,
                extra_entries={"lib/arm64-v8a/libgodot_android.so": b"\x7fELF"},
            )
            with mock.patch.object(pf, "_parse_aapt2_manifest", return_value=fake_manifest):
                fc = pf.predict_apk(apk, profile_name="westlake_r6c_v3_op6t")
        self.assertEqual(fc["overall_launch_prediction"], pf.PREDICT_PASS)
        self.assertEqual(fc["overall_core_prediction"], pf.PREDICT_DEGRADED)
        self.assertIn("manage_external_storage_intent", fc["degraded_features"])
        self.assertIn("godot_engine", fc["degraded_features"])

    def test_activity_alias_launcher_resolution_avoids_false_no_launcher_alarm(self) -> None:
        xmltree = '''
          E: activity-alias (line=72)
            A: http://schemas.android.com/apk/res/android:name(0x01010003)="org.fossify.notes.activities.SplashActivity.Blue_grey" (Raw: "org.fossify.notes.activities.SplashActivity.Blue_grey")
            A: http://schemas.android.com/apk/res/android:enabled(0x0101000e)=false
            A: http://schemas.android.com/apk/res/android:targetActivity(0x01010202)="org.fossify.notes.activities.SplashActivity" (Raw: "org.fossify.notes.activities.SplashActivity")
              E: intent-filter (line=79)
                  E: action (line=80)
                    A: http://schemas.android.com/apk/res/android:name(0x01010003)="android.intent.action.MAIN" (Raw: "android.intent.action.MAIN")
                  E: category (line=82)
                    A: http://schemas.android.com/apk/res/android:name(0x01010003)="android.intent.category.LAUNCHER" (Raw: "android.intent.category.LAUNCHER")
        '''
        self.assertEqual(
            pf._extract_launcher_from_xmltree(xmltree),
            "org.fossify.notes.activities.SplashActivity",
        )

    def test_find_visual_cta_button_detects_icon_only_compose_pill_and_ignores_blank(self) -> None:
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as td:
            # 1. White screen with a prominent blue Play pill in lower half (like ComposeStopwatch)
            p_btn = Path(td) / "compose_btn.jpg"
            im = Image.new("RGB", (540, 1170), (248, 248, 250))
            draw = ImageDraw.Draw(im)
            draw.rounded_rectangle([80, 920, 460, 1020], radius=40, fill=(45, 95, 195))
            im.save(p_btn)
            cta = bhv.find_visual_cta_button(p_btn)
            self.assertIsNotNone(cta)
            self.assertTrue(80 <= cta["cx"] <= 460)
            self.assertTrue(900 <= cta["cy"] <= 1040)

            # 2. Pure monochrome white blank screen -> returns None
            p_blank = Path(td) / "blank.jpg"
            Image.new("RGB", (540, 1170), (255, 255, 255)).save(p_blank)
            self.assertIsNone(bhv.find_visual_cta_button(p_blank))

    def test_accessibility_core_fails_closed_even_when_ui_launches(self) -> None:
        fc_acc = {
            "feature_predictions": {
                "launcher_activity_startup": {"prediction": pf.PREDICT_PASS, "core": True},
                "accessibility_service": {"prediction": pf.PREDICT_FAIL, "core": True},
            }
        }
        adj = bhv.adjudicate_blind_observation(
            forecast=fc_acc,
            launch_ok=True,
            splash_stalled=False,
            splash_reason="",
            alive_after_interact=True,
            same_pid=True,
            has_fatal_errors=False,
            poison_detected=False,
            poison_detail="",
            consistency={"consistent": True, "issues": []},
            interact_deltas=[18.0],
            vt_changed=True,
            bg_fg={"same_pid": True, "non_blank": True, "anomalous": False},
            audio_probe=None,
            vpn_probe=None,
            os_priv_probe={"accessibility_bound": False, "device_admin_active": False, "manage_all_files_no_equiv": False},
        )
        self.assertEqual(adj["observed_launch_verdict"], cs.ACTUAL_PASS)
        self.assertEqual(adj["observed_core_verdict"], cs.ACTUAL_FAIL)
        self.assertEqual(adj["observed_features"]["accessibility_service"]["outcome"], cs.ACTUAL_FAIL)

    def test_unicode_splash_count_minimal_green_ui_and_update_dialog(self) -> None:
        import ui_state_driver as uisd
        # Arabic Flutter language picker has >= 3 readable Unicode words -> NOT stuck on splash
        stalled, _ = bhv.detect_splash_stall(
            vt_count_t1=0,
            vt_count_t2=0,
            ocr_t1="اختر اللغة العربية English التالي",
            ocr_t2="اختر اللغة العربية English التالي",
            vis_t2={"anomalous": False, "content_stddev": 21.0},
            rms_t1_t2=0.0,
        )
        self.assertFalse(stalled)

        # Solid-green PDF Wallet with live ViewTree + OCR text -> NOT blurred SceneBoard wallpaper
        vt = [{"cls": "Button", "x": 300, "y": 900, "w": 200, "h": 100, "text": "ADD"}] * 4
        res_green = bhv.check_viewtree_visual_consistency(
            vt_views=vt,
            ocr_text="PDF Wallet ADD",
            vis_anom={"anomalous": True, "kind": "blurred_wallpaper", "content_stddev": 43.3},
            ui_obs=None,
        )
        self.assertTrue(res_green["consistent"])

        # True blurred wallpaper (0 views, 0 words) MUST still fail closed!
        res_wall = bhv.check_viewtree_visual_consistency(
            vt_views=[],
            ocr_text="",
            vis_anom={"anomalous": True, "kind": "blurred_wallpaper", "content_stddev": 43.3},
            ui_obs=None,
        )
        self.assertFalse(res_wall["consistent"])

        # Update prompt modal ("New Update Available ... Later") classified for dismissal
        obs_upd = uisd.classify_ui_state(
            [{"cls": "Button", "text": "Later", "x": 100, "y": 1900, "w": 300, "h": 100}],
            "New Update Available Version v0.11.0 is now available. Later Update Now",
        )
        self.assertEqual(obs_upd.state, uisd.STATE_CONSENT_MODAL)

        # OCR-box scorer prioritizes bottom "+ Search" button over top title bar
        ocr_boxes = [
            {"text": "GeoWeather", "cx": 200, "cy": 220},
            {"text": "No locations added yet.", "cx": 540, "cy": 1100},
            {"text": "+ Search", "cx": 860, "cy": 2080},
        ]
        picked = bhv.pick_dynamic_controls([], screen_w=1080, screen_h=2340, ocr_boxes=ocr_boxes)
        self.assertEqual(picked[0]["label"], "ocr:+ Search")

    def test_widget_core_prediction_and_flutter_bgfg_minimal_ui_reconciliation(self) -> None:
        dex = _build_minimal_dex(strings=["Lcat/example/Widget;"], type_indices=[0], methods=[])
        fake_manifest = {
            "package": "cat.example.minimalcalendarwidget",
            "version_name": "1.0",
            "version_code": "1",
            "min_sdk": 24,
            "target_sdk": 35,
            "application_label": "MinCal Widget",
            "launcher_activity": "cat.example.MainActivity",
            "permissions": [],
            "features": [],
            "declared_services": [],
            "declared_receivers": ["cat.example.WidgetProvider"],
            "declared_providers": [],
            "has_bind_vpn_service": False,
            "has_bind_accessibility_service": False,
            "has_bind_device_admin": False,
            "has_appwidget_receiver": True,
            "foreground_service_types": [],
        }
        with tempfile.TemporaryDirectory() as td:
            apk = _make_fake_apk(Path(td) / "widget.apk", dex_bytes=dex)
            with mock.patch.object(pf, "_parse_aapt2_manifest", return_value=fake_manifest):
                fc = pf.predict_apk(apk, profile_name="westlake_r6c_v3_op6t")
        self.assertEqual(fc["overall_launch_prediction"], pf.PREDICT_PASS)
        self.assertEqual(fc["overall_core_prediction"], pf.PREDICT_FAIL)
        self.assertIn("app_widgets_homescreen", fc["core_blockers"])

        # Flutter minimal tab bar on BG->FG (vt=0, std=7.5, 5 OCR words) -> reconciled OK
        self.assertTrue(bhv._is_minimal_rendered_app_ui({"anomalous": False, "kind": "", "content_stddev": 7.5}, 0, 5))
        # True blank screen (vt=0, std=0.8, 0 OCR words) -> still rejected
        self.assertFalse(bhv._is_minimal_rendered_app_ui({"anomalous": True, "kind": "dead_white_void", "content_stddev": 0.8}, 0, 0))

    def test_r6f_capability_profile_inheritance_and_sha256(self) -> None:
        prof = pf.load_capability_profile("westlake_r6f_op6t")
        self.assertEqual(
            prof["runtime_jar_sha256"],
            "067755b8f5940a66657bdf744db1bdebb0ae2a6a48d7f5fefda5146dee1055bc",
        )
        caps = prof["capabilities"]
        self.assertEqual(caps["special_access_settings_intents"]["status"], "SUPPORTED")
        self.assertEqual(caps["manage_external_storage_intent"]["status"], "DEGRADED")
        self.assertIn("r6f", caps["manage_external_storage_intent"]["evidence"])
        self.assertEqual(caps["splash_exit_listener"]["status"], "SUPPORTED")

    def test_r6g_capability_profile_inheritance_and_sha256(self) -> None:
        prof = pf.load_capability_profile("westlake_r6g_op6t")
        self.assertEqual(
            prof["runtime_jar_sha256"],
            "15df08056c4e78efff9dd0fff33d23b3579e386bc6a89605dd822d02b2e2c43f",
        )
        caps = prof["capabilities"]
        self.assertEqual(caps["graphicsstats_shm_buffer"]["status"], "SUPPORTED")
        self.assertEqual(caps["settings_ringtone_cache"]["status"], "SUPPORTED")
        self.assertEqual(caps["special_access_settings_intents"]["status"], "SUPPORTED")
        self.assertEqual(caps["splash_exit_listener"]["status"], "SUPPORTED")

    def test_r6h_probe_audio_3layer_handles_skew_reread_and_rejects_unresolved_skew(self) -> None:
        vol_ok = " - MUSIC: 6\n MUSIC: mute = 0  minLevel = 0  maxLevel = 15  defaultLevel = 7\n"
        srv_71 = (
            "Hpae AudioServer Playback sink Dump:\n"
            "Tree 1 (Root: hpaeSinkOutputNode):\n"
            "  hpaeSinkInputNode: sessionId[71]\n"
            "Playback Streams\n- 1 Playback stream (s) available:\n"
            "  Stream 1\n  - Stream Id: 71\n  - Device Name: Speaker\n"
            "  - Application Name: com.example.audio\n  - Process Id: 4200\n"
            "  - Stream Configuration: s16le 2ch 48000Hz\n  - Status: RUNNING\n"
        )
        srv_72 = srv_71.replace("71", "72")
        pol_72 = (
            "audiorenderer stream size : 1\n - streamId : 72\n"
            " - rendererStatus : 2\n - rendererState : 2\n - appVolume : 100\n"
        )
        pcm_running = (
            "/proc/asound/card0/pcm0p/sub0/status\n"
            "state: RUNNING\nhw_ptr : 96000\nappl_ptr : 120000\nrate: 48000 (48000/1)\n"
            "WL_PLAYBACK_END\n"
        )
        snap_skew = f"{vol_ok}WL_VOL_END\n{srv_71}WL_SERVER_END\n{pol_72}WL_POLICY_END\n{pcm_running}"
        snap_conv = f"{vol_ok}WL_VOL_END\n{srv_72}WL_SERVER_END\n{pol_72}WL_POLICY_END\n{pcm_running}"

        fake_dev = mock.Mock()
        fake_dev.shell.side_effect = [snap_skew, snap_conv]
        with mock.patch.object(bhv.time, "monotonic", side_effect=[10.0, 11.2]):
            res = bhv._probe_audio_3layer(fake_dev, "com.example.audio", 4200, max_reread_gap_s=4.0)
        self.assertTrue(res["active"])
        self.assertEqual(res["corroborated_stream_ids"], [72])
        self.assertIn("recheck", res)
        self.assertEqual(res["recheck"]["converged_stream_ids"], [72])
        self.assertAlmostEqual(res["recheck"]["gap_s"], 1.2, places=2)

        # Unresolved skew (second read STILL skewed) MUST fail closed with recheck_failed=True!
        fake_dev2 = mock.Mock()
        fake_dev2.shell.side_effect = [snap_skew, snap_skew]
        with mock.patch.object(bhv.time, "monotonic", side_effect=[10.0, 11.2]):
            res_fail = bhv._probe_audio_3layer(fake_dev2, "com.example.audio", 4200, max_reread_gap_s=4.0)
        self.assertFalse(res_fail["active"])
        self.assertTrue(res_fail.get("recheck_failed"))

        # Stale re-read (> 4.0s gap) MUST fail closed!
        fake_dev3 = mock.Mock()
        fake_dev3.shell.side_effect = [snap_skew, snap_conv]
        with mock.patch.object(bhv.time, "monotonic", side_effect=[10.0, 15.5]):
            res_stale = bhv._probe_audio_3layer(fake_dev3, "com.example.audio", 4200, max_reread_gap_s=4.0)
        self.assertFalse(res_stale["active"])
        self.assertTrue(res_stale.get("recheck_failed"))


if __name__ == "__main__":
    unittest.main()
