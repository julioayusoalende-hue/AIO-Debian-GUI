import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "package/usr/lib/aio-debian-gui/extensions"))
sys.path.insert(0, str(ROOT.parent / "package/usr/lib/aio-debian-gui"))
from ayusos.aio_core import ayusos_notify as notify, ayusos_refresh as refresh
from gi.repository import GLib


class UpdateNotifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "state.json"
        self.app = notify.UpdateNotifier()
        self.app.send_notification = Mock()
        self.app.withdraw_notification = Mock()

    def test_check_new_candidate_and_throttle(self):
        candidate = notify.Candidate("2.0", "2.0.1")
        with patch.object(notify, "installed_session", return_value=True), \
             patch.object(notify, "query_candidate", return_value=candidate), \
             patch.object(notify, "state_path", return_value=self.state):
            self.app.check()
            self.assertEqual(self.app.send_notification.call_count, 1)
            self.assertEqual(json.loads(self.state.read_text())["version"], "2.0.1")
            self.app.check()
            self.assertEqual(self.app.send_notification.call_count, 1)
        with patch.object(notify, "installed_session", return_value=True), \
             patch.object(notify, "query_candidate", return_value=notify.Candidate("2.0", "2.0.2")), \
             patch.object(notify, "state_path", return_value=self.state):
            self.app.check()
            self.assertEqual(self.app.send_notification.call_count, 2)

    def test_not_ayusos_and_unknown_do_not_trigger_notification(self):
        with patch.object(notify, "installed_session", return_value=False), \
             patch.object(notify, "query_candidate") as query:
            self.app.check()
            query.assert_not_called()
        with patch.object(notify, "installed_session", return_value=True), \
             patch.object(notify, "query_candidate", side_effect=RuntimeError("indices incompletos")):
            self.app.check()
        self.app.send_notification.assert_not_called()
        self.app.withdraw_notification.assert_not_called()

    def test_current_version_withdraws_stale_notification(self):
        notify.save_state(self.state, "2.0.1", 999999999)
        with patch.object(notify, "installed_session", return_value=True), \
             patch.object(notify, "query_candidate", return_value=None), \
             patch.object(notify, "state_path", return_value=self.state):
            self.app.check()
        self.app.withdraw_notification.assert_called_once_with(notify.NOTICE_ID)
        self.assertFalse(self.state.exists())

    def test_install_action_only_launches_existing_confirming_updater(self):
        exe=Path(self.temp.name) / "actualizar-terminal"
        exe.touch()
        with patch.object(notify, "query_candidate", return_value=notify.Candidate("2.0", "2.0.1")), \
             patch.object(notify, "UPDATE_EXEC", exe), \
             patch.object(notify, "state_path", return_value=self.state), \
             patch.object(notify.subprocess, "Popen") as popen:
            self.app.install(None, GLib.Variant("s", "2.0.1"))
            popen.assert_called_once_with(["/usr/bin/gnome-terminal", "--title", "Actualizar AyusOS", "--", str(exe)], start_new_session=True)
            self.assertEqual(notify.load_state(self.state)["version"], "2.0.1")

    def test_stale_action_does_not_launch(self):
        with patch.object(notify, "query_candidate", return_value=notify.Candidate("2.0", "2.0.2")), \
             patch.object(self.app, "check") as check, \
             patch.object(notify.subprocess, "Popen") as popen:
            self.app.install(None, GLib.Variant("s", "2.0.1"))
            popen.assert_not_called()
            check.assert_called_once_with(force=True)

    def test_later_defers_and_keeps_version(self):
        with patch.object(notify, "query_candidate", return_value=notify.Candidate("2.0", "2.0.1")), \
             patch.object(notify, "state_path", return_value=self.state), \
             patch.object(notify.time, "time", return_value=1000):
            self.app.later(None, GLib.Variant("s", "2.0.1"))
        self.assertEqual(notify.load_state(self.state), {"version": "2.0.1", "until": 1000 + notify.SNOOZE_SECONDS})

    def test_root_refresh_only_reads_ayusos_indexes(self):
        cmd = refresh.command()
        self.assertEqual(cmd[-1], "update")
        self.assertIn("Dir::Etc::sourcelist=/etc/apt/sources.list.d/ayusos.sources", cmd)
        self.assertIn("Dir::Etc::sourceparts=-", cmd)
        self.assertIn("APT::Get::List-Cleanup=false", cmd)
        self.assertIn("APT::Get::AllowUnauthenticated=false", cmd)
        self.assertNotIn("install", cmd)
        self.assertNotIn("upgrade", cmd)

    def test_query_respects_trust_and_pin(self):
        source=Path(self.temp.name)/"ayusos.sources"
        key=Path(self.temp.name)/"ayusos.gpg"
        source.touch()
        key.touch()
        origin=SimpleNamespace(archive="",trusted=True,origin="AyusOS")
        pkg=SimpleNamespace(installed=SimpleNamespace(version="2.0"),candidate=None,versions=[SimpleNamespace(version="2.0.1",origins=[origin],uris=[notify.ayusos_archive.NEW_URI+"pkg.deb"])])
        apt=SimpleNamespace(Cache=lambda: {"ayusos-release":pkg})
        apt_pkg=SimpleNamespace(TagFile=lambda f: [{"Signed-By":str(key), "URIs":notify.ayusos_archive.NEW_URI,"Types":"deb","Suites":"./"}],version_compare=lambda a,b: (a>b)-(a<b))
        with patch.object(notify,"installed_session",return_value=True), \
             patch.object(notify.ayusos_update,"AYUSOS_REPO_SOURCES",source), \
             patch.object(notify.ayusos_update,"AYUSOS_KEYRING",key), \
             patch.dict(sys.modules,{"apt":apt,"apt_pkg":apt_pkg}), \
             patch.object(notify.subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout="install")) as run:
            self.assertEqual(notify.query_candidate(),notify.Candidate("2.0","2.0.1"))
            run.return_value.stdout="hold"
            self.assertIsNone(notify.query_candidate())
            run.return_value.stdout="install"
            origin.trusted=False
            with self.assertRaises(RuntimeError):
                notify.query_candidate()
            origin.trusted=True
            pkg.versions[0].uris=["https://example.invalid/pkg.deb"]
            with self.assertRaises(RuntimeError):
                notify.query_candidate()
            pkg.versions[0].uris=[notify.ayusos_archive.NEW_URI+"pkg.deb"]
            pkg.versions[0].version="2.0"
            self.assertIsNone(notify.query_candidate())


if __name__ == "__main__":
    unittest.main()
