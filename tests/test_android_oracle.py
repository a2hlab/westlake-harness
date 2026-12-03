"""Unit tests for device/android_oracle.py (ADR-0010 V10-5 native Android oracle runner)."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location("android_oracle", Path(__file__).parents[1] / "device" / "android_oracle.py")
android_oracle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(android_oracle)


class AndroidOracleTests(unittest.TestCase):
    def test_build_install_cmd_single_vs_multiple(self) -> None:
        self.assertEqual(
            android_oracle.build_install_cmd(["/tmp/app.apk"]),
            ["install", "-r", "-g", "--bypass-low-target-sdk-block", "/tmp/app.apk"],
        )
        self.assertEqual(
            android_oracle.build_install_cmd(["/tmp/base.apk", "/tmp/arm64.apk"]),
            ["install-multiple", "-r", "-g", "--bypass-low-target-sdk-block", "/tmp/base.apk", "/tmp/arm64.apk"],
        )

    def test_parse_uiautomator_views_filters_foreign_packages(self) -> None:
        xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
        <hierarchy rotation="0">
          <node package="com.android.systemui" class="android.widget.TextView" text="12:00" bounds="[0,0][100,50]" clickable="false" />
          <node package="org.example.app" class="android.widget.Button" resource-id="org.example.app:id/btn_ok" text="Continue" bounds="[100,200][500,320]" clickable="true" />
          <node package="com.google.android.permissioncontroller" class="android.widget.Button" resource-id="com.android.permissioncontroller:id/allow" text="Allow" bounds="[100,400][500,520]" clickable="true" />
          <node package="org.example.app" class="android.view.View" text="" bounds="[0,0][2,2]" clickable="false" />
        </hierarchy>"""
        views = android_oracle.parse_uiautomator_views(xml, "org.example.app")
        self.assertEqual(len(views), 2)
        self.assertEqual([(v.vid, v.text, v.clickable) for v in views], [("btn_ok", "Continue", True), ("allow", "Allow", True)])

    def test_parse_crash_lines_attributes_only_target_package(self) -> None:
        crash_log = "\n".join([
            "12-02 10:00:00.123 1000 1000 E AndroidRuntime: FATAL EXCEPTION: main",
            "12-02 10:00:00.123 1000 1000 E AndroidRuntime: Process: com.example.target, PID: 4242",
        ])
        hits = android_oracle.parse_crash_lines(crash_log, "com.example.target")
        self.assertEqual(len(hits), 2)
        self.assertEqual(android_oracle.parse_crash_lines(crash_log, "com.other.app"), [])

    def test_find_bundle_prefers_manifest_filename_then_glob(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "com.demo.app@play.xapk").write_bytes(b"x")
            self.assertEqual(
                android_oracle.find_bundle(root, {"package": "com.demo.app", "filename": "com.demo.app@play.xapk"}),
                root / "com.demo.app@play.xapk",
            )
            self.assertEqual(
                android_oracle.find_bundle(root, {"package": "com.demo.app"}),
                root / "com.demo.app@play.xapk",
            )
            self.assertIsNone(android_oracle.find_bundle(root, {"package": "com.missing.app"}))


if __name__ == "__main__":
    unittest.main()
