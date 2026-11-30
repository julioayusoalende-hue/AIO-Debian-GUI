import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "package/usr/lib/aio-debian-gui/extensions"))
sys.path.insert(0, str(ROOT.parent / "package/usr/lib/aio-debian-gui"))
from ayusos import pages
from ayusos.aio_core import ayusos_archive as archive
from ayusos.aio_core import ayusos_update


class ArchiveMigrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "etc/apt/sources.list.d/ayusos.sources"
        self.keyring = self.root / archive.KEYRING.lstrip("/")
        self.public = self.root / archive.NEW_KEY.lstrip("/")
        self.source.parent.mkdir(parents=True)
        self.keyring.parent.mkdir(parents=True)
        (self.root / "etc/ayusos-release").write_text('NAME="AyusOS Linux"\nAYUSOS_VERSION="1.5"\n')
        self.old_source = ("Types: deb\nURIs: " + archive.REPOSITORY + "refs/heads/apt-stable/\n"
                           "Suites: ./\nArchitectures: amd64\nSigned-By: " + archive.KEYRING + "\n")
        self.source.write_text(self.old_source)
        self.keyring.write_bytes(b"original-public-key")
        self.public.write_bytes(b"new-public-key")

    def test_original_updater_keyring_path_and_old_keys_are_preserved(self):
        self.assertTrue(archive.migrate(self.root))
        self.assertIn("URIs: " + archive.NEW_URI, self.source.read_text())
        self.assertIn("Signed-By: " + archive.KEYRING, self.source.read_text())
        self.assertEqual(self.keyring.read_bytes(), b"original-public-keynew-public-key")
        self.assertEqual(self.keyring.with_name(self.keyring.name + ".pre-v3").read_bytes(), b"original-public-key")
        self.assertEqual(self.source.with_name(self.source.name + ".pre-v3").read_text(), self.old_source)
        self.assertFalse(archive.migrate(self.root))
        self.assertEqual(self.keyring.read_bytes().count(b"new-public-key"), 1)

    def test_v2_official_channel_also_migrates(self):
        self.source.write_text(self.old_source.replace("apt-stable/", "apt-stable-v2/"))
        self.assertTrue(archive.migrate(self.root))

    def test_v2_packaged_group_write_permissions_are_repaired(self):
        self.source.write_text(self.old_source.replace("apt-stable/", "apt-stable-v2/"))
        identity = self.root / "etc/ayusos-release"
        for path in (identity, self.source, self.keyring):
            path.chmod(0o664)
        self.assertTrue(archive.migrate(self.root))
        for path in (identity, self.source, self.keyring):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.assertIn(archive.NEW_URI, self.source.read_text())
        self.assertIn(b"original-public-key", self.keyring.read_bytes())

    def test_custom_group_writable_source_is_not_chmodded(self):
        self.source.write_text(self.old_source.replace(archive.REPOSITORY, "https://example.org/"))
        self.source.chmod(0o664)
        with self.assertRaises(ValueError):
            archive.migrate(self.root)
        self.assertEqual(stat.S_IMODE(self.source.stat().st_mode), 0o664)

    def test_world_writable_and_foreign_group_sources_remain_rejected(self):
        self.source.chmod(0o666)
        with self.assertRaises(ValueError):
            archive.migrate(self.root)
        self.source.chmod(0o664)
        with patch.object(archive.os, "getegid", return_value=os.getegid() + 1), self.assertRaises(ValueError):
            archive.migrate(self.root)
        self.assertEqual(self.keyring.read_bytes(), b"original-public-key")

    def test_bundled_new_key_is_never_treated_as_legacy(self):
        self.source.chmod(0o664)
        self.public.chmod(0o664)
        with self.assertRaises(ValueError):
            archive.migrate(self.root)
        self.assertEqual(stat.S_IMODE(self.source.stat().st_mode), 0o664)

    def test_plain_debian_has_no_changes(self):
        (self.root / "etc/ayusos-release").unlink()
        self.assertFalse(archive.migrate(self.root))
        self.assertEqual(self.source.read_text(), self.old_source)
        self.assertEqual(self.keyring.read_bytes(), b"original-public-key")

    def test_custom_or_insecure_sources_are_not_rewritten(self):
        for content in (self.old_source.replace(archive.REPOSITORY, "https://example.org/"),
                        self.old_source + "Trusted: yes\n",
                        self.old_source + "\n" + self.old_source):
            with self.subTest(content=content):
                self.source.write_text(content)
                with self.assertRaises(ValueError):
                    archive.migrate(self.root)
                self.assertEqual(self.source.read_text(), content)
                self.assertEqual(self.keyring.read_bytes(), b"original-public-key")

    def test_symlink_never_changes_external_file(self):
        target = self.root / "external"
        target.write_bytes(b"untouched")
        self.keyring.unlink()
        self.keyring.symlink_to(target)
        with self.assertRaises(ValueError):
            archive.migrate(self.root)
        self.assertEqual(target.read_bytes(), b"untouched")
        self.assertEqual(self.source.read_text(), self.old_source)

    def test_failed_key_write_keeps_original_source(self):
        with patch.object(archive, "write", side_effect=OSError("simulated disk failure")), \
                self.assertRaises(OSError):
            archive.migrate(self.root)
        self.assertEqual(self.source.read_text(), self.old_source)
        self.assertEqual(self.keyring.read_bytes(), b"original-public-key")


class ArchiveUpdateCheckTests(unittest.TestCase):
    def test_check_refreshes_indexes_before_reading_candidate(self):
        window = SimpleNamespace(ayusos_check_btn=Mock(), ayusos_update_status=Mock(),
                                 comando_refresco_diagnostico=Mock(return_value=["authorized-refresh"]),
                                 _ayusos_check_done=Mock())
        def thread(target, **_kwargs):
            return SimpleNamespace(start=target)
        with patch.object(pages.threading, "Thread", side_effect=thread), \
                patch.object(pages.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run, \
                patch.object(ayusos_update, "cli_check_updates", return_value=json.dumps({"update_available": True})) as check, \
                patch.object(pages.GLib, "idle_add") as idle:
            pages.AyusOSPagesMixin._ayusos_check_updates(window, None)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["authorized-refresh"])
        check.assert_called_once()
        self.assertEqual(idle.call_args.args[1:], (True, {"update_available": True}))

    def test_denied_refresh_never_reports_cached_indexes_as_current(self):
        window = SimpleNamespace(ayusos_check_btn=Mock(), ayusos_update_status=Mock(),
                                 comando_refresco_diagnostico=Mock(return_value=["authorized-refresh"]),
                                 _ayusos_check_done=Mock())
        def thread(target, **_kwargs):
            return SimpleNamespace(start=target)
        with patch.object(pages.threading, "Thread", side_effect=thread), \
                patch.object(pages.subprocess, "run", return_value=subprocess.CompletedProcess([], 126, "", "denied")), \
                patch.object(ayusos_update, "cli_check_updates") as check, \
                patch.object(pages.GLib, "idle_add") as idle:
            pages.AyusOSPagesMixin._ayusos_check_updates(window, None)
        check.assert_not_called()
        self.assertEqual(idle.call_args.args[1:], (False, "denied"))
