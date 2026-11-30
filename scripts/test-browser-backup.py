#!/usr/bin/env python3
"""Isolated browser/Secret Service fixtures; never access real browser data."""
import base64
import copy
import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "package/usr/lib/aio-debian-gui"))
from aio_core import browser_backup as backup
from aio_core import browser_secrets

DISCOVER = backup.discover


def key(value=b"test-browser-key", application="chromium"):
    return {"attributes": {"application": application,
                           "xdg:schema": "chrome_libsecret_os_crypt_password_v2"},
            "value": base64.b64encode(value).decode("ascii")}


class MemoryKeyring:
    def __init__(self, records):
        self.records = copy.deepcopy(records)
        self.calls = []

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def export(self, application):
        self.calls.append(("export", application))
        return copy.deepcopy(self.records)

    def import_keys(self, application, records):
        self.calls.append(("import", application))
        self.records = copy.deepcopy(records)

    def remove_keys(self, application, records):
        self.calls.append(("remove", application))
        self.records = [item for item in self.records if item not in records]


class BrowserBackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "home"
        self.profile = self.make_profile(self.home / ".config/chromium/Default")
        self.keyring = MemoryKeyring([key()])
        self.password = "test backup passphrase"
        self.out = self.root / "backup.gpg"
        self.enterContext(patch.object(backup, "discover", return_value=[]))
        gnupg = self.root / "gnupg"
        gnupg.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, {"GNUPGHOME": str(gnupg)}))

    def make_profile(self, path, browser="chromium"):
        path.mkdir(parents=True)
        return backup.Profile(browser, path.parent, path, browser + " test")

    def login(self, path, password=b"v11encrypted"):
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("CREATE TABLE logins (password_value BLOB)")
            connection.execute("INSERT INTO logins VALUES (?)", (password,))
            connection.commit()

    def data(self):
        (self.profile.path / "Bookmarks").write_bytes(b'{"roots":{"bookmark_bar":{}}}')
        self.login(self.profile.path / "Login Data")
        (self.profile.root / "Local State").write_text('{"os_crypt":{"test":true},"unrelated":"keep"}')
        return backup.capture(self.profile, ["bookmarks", "passwords"], self.keyring)

    def test_discovery_native_flatpak_and_no_symlinks(self):
        flatpak = self.home / ".var/app/com.google.Chrome/config/google-chrome/Profile 2"
        flatpak.mkdir(parents=True)
        firefox = self.home / ".mozilla/firefox/test.default"
        firefox.mkdir(parents=True)
        (firefox / "prefs.js").touch()
        (self.profile.root / "Profile 3").symlink_to(self.profile.path, target_is_directory=True)
        profiles = DISCOVER(self.home, self.home / ".config")
        self.assertEqual({item.browser for item in profiles}, {"chrome", "chromium", "firefox"})
        self.assertFalse(any(item.path.name == "Profile 3" for item in profiles))

    @unittest.skipUnless(shutil.which("gpg"), "gnupg is required")
    def test_encrypted_round_trip_with_browser_key_and_private_permissions(self):
        meta, files = self.data()
        backup.save(self.out, meta, files, self.password)
        self.assertEqual(backup.read(self.out, self.password), (meta, files))
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o600)
        self.assertNotIn(b"test-browser-key", self.out.read_bytes())
        self.assertNotIn(b"bookmark_bar", self.out.read_bytes())
        with self.assertRaisesRegex(ValueError, "contraseña incorrecta"):
            backup.read(self.out, "wrong password")

    def test_backup_only_bookmarks_does_not_contact_keyring(self):
        (self.profile.path / "Bookmarks").write_bytes(b"bookmarks")
        meta, files = backup.capture(self.profile, ["bookmarks"], self.keyring)
        self.assertEqual(set(files), {"Bookmarks"})
        self.assertEqual(meta["keys"], [])
        self.assertEqual(self.keyring.calls, [])

    def test_missing_key_never_produces_password_backup(self):
        self.login(self.profile.path / "Login Data")
        with self.assertRaisesRegex(ValueError, "No se encontró la clave"):
            backup.capture(self.profile, ["passwords"], MemoryKeyring([]))

    def test_browser_lock_and_symlinks_are_rejected(self):
        lock = self.profile.root / "SingletonLock"
        lock.symlink_to("host-12345")
        with self.assertRaisesRegex(ValueError, "Cierra completamente"):
            backup.snapshot(self.profile, ["bookmarks"])
        lock.unlink()
        target = self.root / "outside"
        target.write_bytes(b"private")
        (self.profile.path / "Bookmarks").symlink_to(target)
        with self.assertRaisesRegex(ValueError, "enlaces simbólicos"):
            backup.snapshot(self.profile, ["bookmarks"])

    def test_empty_wal_does_not_block_copy(self):
        self.login(self.profile.path / "Login Data")
        (self.profile.path / "Login Data-wal").touch()
        self.assertTrue(backup.has_passwords(backup.snapshot(self.profile, ["passwords"])))

    def test_empty_wal_does_not_block_restore_preparation(self):
        self.login(self.profile.path / "Login Data")
        wal = self.profile.path / "Login Data-wal"
        wal.touch()
        backup.settle_restore_databases(self.profile, {"Login Data"})
        self.assertFalse(wal.exists())

    def leave_committed_wal(self, destination):
        source = self.root / "browser-database"
        with closing(sqlite3.connect(source)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
            conn.execute("CREATE TABLE logins (password_value BLOB)")
            conn.execute("INSERT INTO logins VALUES (?)", (b"v11committed-in-wal",))
            conn.commit()
            shutil.copyfile(source, destination)
            shutil.copyfile(str(source) + "-wal", str(destination) + "-wal")

    def password_rows(self, data):
        path = self.root / "verify-passwords.sqlite"
        path.write_bytes(data)
        with closing(sqlite3.connect(path)) as conn:
            return conn.execute("SELECT password_value FROM logins").fetchall()

    @unittest.skipUnless(shutil.which("gpg"), "gnupg is required")
    def test_encrypted_copy_includes_committed_rows_from_wal(self):
        profile = self.make_profile(self.home / ".config/google-chrome/Default", "chrome")
        keyring = MemoryKeyring([key(application="chrome")])
        path = profile.path / "Login Data"
        wal = profile.path / "Login Data-wal"
        self.leave_committed_wal(path)
        original_files = (path.read_bytes(), wal.read_bytes())

        backup.backup(profile, ["passwords"], self.out, self.password, keyring)
        meta, files = backup.read(self.out, self.password)

        self.assertEqual(self.password_rows(files["Login Data"]), [(b"v11committed-in-wal",)])
        self.assertEqual(meta["keys"], [key(application="chrome")])
        self.assertEqual(keyring.calls, [("export", "chrome")])
        self.assertEqual((path.read_bytes(), wal.read_bytes()), original_files)
        self.assertFalse((profile.path / "Login Data-shm").exists())

    @unittest.skipUnless(shutil.which("gpg"), "gnupg is required")
    def test_restore_with_pending_wal_keeps_previous_records_in_recovery(self):
        meta, files = self.data()
        path = self.profile.path / "Login Data"
        self.leave_committed_wal(path)

        recovery = backup.restore(self.profile, meta, files, ["passwords"], self.password,
                                  self.root / "recovery", self.keyring)

        _, before = backup.read(recovery, self.password)
        self.assertEqual(self.password_rows(before["Login Data"]), [(b"v11committed-in-wal",)])
        self.assertEqual(self.password_rows(path.read_bytes()), [(b"v11encrypted",)])
        self.assertFalse((self.profile.path / "Login Data-wal").exists())

    def test_copy_rejects_symlinked_sidecar(self):
        path = self.profile.path / "Login Data"
        self.login(path)
        (self.profile.path / "Login Data-wal").symlink_to(self.root / "outside")
        with self.assertRaisesRegex(ValueError, "enlaces simbólicos"):
            backup.snapshot(self.profile, ["passwords"])

    def test_firefox_requires_matching_key_file(self):
        profile = self.make_profile(self.home / ".mozilla/firefox/test", "firefox")
        (profile.path / "logins.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "key4.db"):
            backup.capture(profile, ["passwords"], self.keyring)
        (profile.path / "key4.db").write_bytes(b"key")
        meta, files = backup.capture(profile, ["passwords"], self.keyring)
        self.assertEqual(set(files), {"logins.json", "key4.db"})
        self.assertEqual(meta["keys"], [])

    @unittest.skipUnless(shutil.which("gpg"), "gnupg is required")
    def test_restore_recovers_browser_key_without_touching_unrelated_state(self):
        meta, files = self.data()
        self.keyring.records = [key(b"destination-key")]
        (self.profile.path / "Bookmarks").write_bytes(b"destination bookmarks")
        (self.profile.root / "Local State").write_text('{"os_crypt":{},"unrelated":"destination"}')
        recovery = backup.restore(self.profile, meta, files, ["bookmarks", "passwords"],
                                  self.password, self.root / "recovery", self.keyring)
        self.assertEqual(self.keyring.records, meta["keys"])
        self.assertEqual((self.profile.path / "Bookmarks").read_bytes(), files["Bookmarks"])
        self.assertEqual(json.loads((self.profile.root / "Local State").read_text())["unrelated"], "destination")
        old_meta, old_files = backup.read(recovery, self.password)
        self.assertEqual(old_files["Bookmarks"], b"destination bookmarks")
        self.assertEqual(old_meta["keys"], [key(b"destination-key")])

    def test_changed_shared_key_does_not_break_other_profiles(self):
        meta, files = self.data()
        self.keyring.records = [key(b"another-key")]
        other = self.make_profile(self.profile.root / "Profile 2")
        self.login(other.path / "Login Data")
        with self.assertRaisesRegex(ValueError, "compartida por otros perfiles"):
            backup.restore(self.profile, meta, files, ["passwords"], self.password,
                           self.root / "recovery", self.keyring)
        self.assertEqual(self.keyring.records, [key(b"another-key")])

    def test_changed_encryption_state_also_protects_other_profiles(self):
        meta, files = self.data()
        other = self.make_profile(self.profile.root / "Profile 2")
        self.login(other.path / "Login Data")
        meta["os_crypt"] = {"different": True}
        with self.assertRaisesRegex(ValueError, "compartida por otros perfiles"):
            backup.restore(self.profile, meta, files, ["passwords"], self.password,
                           self.root / "recovery", self.keyring)

    @unittest.skipUnless(shutil.which("gpg"), "gnupg is required")
    def test_failed_restore_rolls_back_files_and_key(self):
        meta, files = self.data()
        self.keyring.records = [key(b"old-key")]
        (self.profile.path / "Bookmarks").write_bytes(b"old bookmarks")
        original_write = backup.write_file
        calls = 0

        def fail_once(path, data):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated write failure")
            original_write(path, data)

        with patch.object(backup, "write_file", side_effect=fail_once), \
                self.assertRaisesRegex(RuntimeError, "se recuperó el estado anterior"):
            backup.restore(self.profile, meta, files, ["bookmarks", "passwords"], self.password,
                           self.root / "recovery", self.keyring)
        self.assertEqual((self.profile.path / "Bookmarks").read_bytes(), b"old bookmarks")
        self.assertEqual(self.keyring.records, [key(b"old-key")])

    @unittest.skipUnless(shutil.which("gpg"), "gnupg is required")
    def test_bookmark_restore_never_changes_passwords_or_keyring(self):
        meta, files = self.data()
        self.keyring.calls.clear()
        before = (self.profile.path / "Login Data").read_bytes()
        backup.restore(self.profile, meta, files, ["bookmarks"], self.password,
                       self.root / "recovery", self.keyring)
        self.assertEqual(self.keyring.calls, [])
        self.assertEqual((self.profile.path / "Login Data").read_bytes(), before)

    def test_unexpected_paths_browser_keys_and_components_are_rejected(self):
        meta, files = self.data()
        for name in ("../escape", "/etc/passwd", "cookies", "Login Data/../escape"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                backup.validate(meta, {name: b"bad"})
        invalid = copy.deepcopy(meta)
        invalid["keys"][0]["attributes"]["application"] = "unrelated-app"
        with self.assertRaises(ValueError):
            backup.validate(invalid, files)
        invalid = {**meta, "components": [["passwords"]]}
        with self.assertRaises(ValueError):
            backup.validate(invalid, files)
        with self.assertRaises(ValueError):
            browser_secrets.validate([key(), key()], "chromium")

    def test_secret_service_wire_format_uses_only_browser_items(self):
        from gi.repository import Gio, GLib
        session, item = "/session/test", "/collection/test/item"
        record = key()
        connection = Mock()
        connection.call_sync.side_effect = [
            GLib.Variant("(vo)", (GLib.Variant("s", ""), session)),
            GLib.Variant("(aoao)", ([item], [])),
            GLib.Variant("(a{sv})", ({"Attributes": GLib.Variant("a{ss}", record["attributes"])},)),
            GLib.Variant("((oayays))", ((session, b"", b"test-browser-key", "text/plain"),)),
            GLib.Variant("(aoao)", ([item], [])),
            GLib.Variant("(a{sv})", ({"Attributes": GLib.Variant("a{ss}", record["attributes"])},)),
            GLib.Variant("(o)", ("/collection/test",)),
            GLib.Variant("()", ()),
            GLib.Variant("()", ()),
        ]
        with patch.object(Gio, "bus_get_sync", return_value=connection), browser_secrets.SecretService() as service:
            self.assertEqual(service.export("chromium"), [record])
            service.import_keys("chromium", [record])
        calls = connection.call_sync.call_args_list
        self.assertEqual(calls[1].args[4].unpack(), ({"application": "chromium"},))
        self.assertEqual(calls[7].args[3], "SetSecret")
        self.assertEqual(bytes(calls[7].args[4].unpack()[0][2]), b"test-browser-key")

    def test_secret_service_creates_browser_key_in_default_collection(self):
        from gi.repository import Gio, GLib
        connection = Mock()
        connection.call_sync.side_effect = [
            GLib.Variant("(vo)", (GLib.Variant("s", ""), "/session/test")),
            GLib.Variant("(aoao)", ([], [])),
            GLib.Variant("(o)", ("/collection/default",)),
            GLib.Variant("(oo)", ("/item/new", "/")),
            GLib.Variant("()", ()),
        ]
        with patch.object(Gio, "bus_get_sync", return_value=connection), browser_secrets.SecretService() as service:
            service.import_keys("chromium", [key()])
        call = connection.call_sync.call_args_list[3]
        self.assertEqual(call.args[1:4], ("/collection/default", "org.freedesktop.Secret.Collection", "CreateItem"))
        props, secret, replace = call.args[4].unpack()
        self.assertEqual(props["org.freedesktop.Secret.Item.Attributes"], key()["attributes"])
        self.assertEqual(bytes(secret[2]), b"test-browser-key")
        self.assertTrue(replace)

    def test_locked_keyring_is_not_read_or_replaced(self):
        from gi.repository import Gio, GLib
        connection = Mock()
        connection.call_sync.side_effect = [
            GLib.Variant("(vo)", (GLib.Variant("s", ""), "/session/test")),
            GLib.Variant("(aoao)", ([], ["/item/locked"])),
            GLib.Variant("()", ()),
        ]
        with patch.object(Gio, "bus_get_sync", return_value=connection), \
                browser_secrets.SecretService() as service, \
                self.assertRaisesRegex(ValueError, "Desbloquea"):
            service.export("chromium")
        self.assertFalse(any(call.args[3] in ("GetSecret", "SetSecret", "CreateItem")
                             for call in connection.call_sync.call_args_list))

    @unittest.skipUnless(shutil.which("gpg"), "gnupg is required")
    def test_archive_traversal_is_rejected(self):
        plain = self.root / "invalid.zip"
        with zipfile.ZipFile(plain, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format": "aio-browser-1", "browser": "chromium",
                                                        "components": ["bookmarks"], "keys": []}))
            archive.writestr("files/../escape", b"bad")
        self.out.write_bytes(backup.transform(plain.read_bytes(), self.password))
        with self.assertRaises(ValueError):
            backup.read(self.out, self.password)


if __name__ == "__main__":
    unittest.main()
