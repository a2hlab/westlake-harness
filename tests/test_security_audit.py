"""Unit tests for ADR-0012 host security auditor & bionic exclusion manifest."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROBES_DIR = Path(__file__).resolve().parents[1] / "probes"
if str(PROBES_DIR) not in sys.path:
    sys.path.insert(0, str(PROBES_DIR))

import security_audit as sa  # noqa: E402


class SecurityAuditTests(unittest.TestCase):
    def test_parse_stat_and_ls_formats(self) -> None:
        e1 = sa.parse_stat_line("0 0 755 regular file /data/local/tmp/asx/run.sh")
        self.assertIsNotNone(e1)
        assert e1 is not None
        self.assertEqual(e1.uid, 0)
        self.assertEqual(e1.gid, 0)
        self.assertEqual(e1.mode, 0o755)
        self.assertEqual(e1.kind, "file")
        self.assertEqual(e1.path, "/data/local/tmp/asx/run.sh")

        e2 = sa.parse_stat_line("srw-rw-rw- 1 0 1000 0 2026-12-01 10:00 /dev/unix/socket/appspawnx")
        self.assertIsNotNone(e2)
        assert e2 is not None
        self.assertEqual(e2.mode, 0o666)
        self.assertEqual(e2.kind, "socket")
        self.assertEqual(e2.path, "/dev/unix/socket/appspawnx")

    def test_stage_script_catches_app_owned_run_sh(self) -> None:
        vuln = sa.StatEntry("/data/local/tmp/asx/run.sh", uid=20010042, gid=20010042, mode=0o755, kind="file")
        chk = sa.audit_stage_scripts([vuln])
        self.assertFalse(chk.passed)
        self.assertEqual(chk.severity, "p0")

        fixed = sa.StatEntry("/data/local/tmp/asx/run.sh", uid=0, gid=0, mode=0o755, kind="file")
        chk_ok = sa.audit_stage_scripts([fixed])
        self.assertTrue(chk_ok.passed)
        self.assertEqual(chk_ok.status, "pass")

        absent = sa.audit_stage_scripts([])
        self.assertTrue(absent.passed)
        self.assertEqual(absent.status, "not_present")

    def test_appspawnx_socket_catches_0666(self) -> None:
        dir_ok = sa.StatEntry("/data/service/el1/public/appspawnx", uid=0, gid=1000, mode=0o711, kind="dir")
        sock_bad = sa.StatEntry("/data/service/el1/public/appspawnx/ctl.sock", uid=0, gid=0, mode=0o666, kind="socket")
        checks = sa.audit_appspawnx_surface(dir_ok, [sock_bad])
        self.assertTrue(checks[0].passed)
        self.assertFalse(checks[1].passed)

    def test_westlake_source_static_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bridge = root / "framework/window/jni/oh_input_bridge.cpp"
            bridge.parent.mkdir(parents=True)
            bridge.write_text("// noice_tap\nswitch(c) { case 'x': break; case 'G': break; }\n")
            play = root / "framework/play-services/java/com/westlake/play/PlayServicesChannel.java"
            play.parent.mkdir(parents=True)
            play.write_text('boolean enforce = "enforce".equals(System.getenv("WESTLAKE_CHANNEL_IDENTITY")); // "log"\n')
            checks = {c.id: c for c in sa.audit_westlake_source(root)}
            self.assertFalse(checks["adr0012:noice-tap-reflection-stripped"].passed)
            self.assertFalse(checks["adr0012:play-channel-identity-default-enforce"].passed)

    def test_bionic_exclusions_manifest_valid(self) -> None:
        excl_path = PROBES_DIR / "bionic-conformance" / "exclusions.json"
        doc = json.loads(excl_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(doc["curated_sources"]), 15)
        self.assertGreaterEqual(len(doc["excluded_suites"]), 5)
        for key in ("excluded_suites", "excluded_tests"):
            for item in doc[key]:
                self.assertTrue(item["pattern"])
                self.assertTrue(item["category"])
                self.assertTrue(item["reason"])


if __name__ == "__main__":
    unittest.main()
