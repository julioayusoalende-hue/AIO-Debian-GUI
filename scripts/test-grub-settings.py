#!/usr/bin/env python3
"""Exercise GRUB settings against an isolated boot/configuration fixture."""
import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

helper_path = Path(__file__).resolve().parents[1] / "package/usr/lib/aio-debian-gui/aio-grub-settings"
loader = importlib.machinery.SourceFileLoader("grub_settings", str(helper_path))
spec = importlib.util.spec_from_loader(loader.name, loader)
grub = importlib.util.module_from_spec(spec)
loader.exec_module(grub)
probe_path = helper_path.parents[3] / "etc/grub.d/31_aio_ayusos"
loader = importlib.machinery.SourceFileLoader("ayusos_grub_probe", str(probe_path))
spec = importlib.util.spec_from_loader(loader.name, loader)
ayusos_probe = importlib.util.module_from_spec(spec)
loader.exec_module(ayusos_probe)


class BootSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.defaults = Path(directory) / "grub"
        self.defaults.write_text("GRUB_TIMEOUT=5\nGRUB_CMDLINE_LINUX_DEFAULT='quiet'\n")
        self.config = Path(directory) / "grub.cfg"
        self.config.write_text(
            "menuentry 'Debian GNU/Linux' $menuentry_id_option 'gnulinux-simple-disk' {\n"
            "}\n"
            "submenu 'Opciones avanzadas' $menuentry_id_option 'gnulinux-advanced-disk' {\n"
            "\tmenuentry 'Debian, con Linux 6.12' --id=linux-6.12 {\n"
            "\t}\n"
            "}\n"
            "if [ x = x ]; then\n"
            "  menuentry 'Windows Boot Manager' --id 'osprober-efi-disk' {\n"
            "  }\n"
            "fi\n"
        )
        self.fragment = self.defaults.with_name("grub.d") / grub.DROP_IN
        self.regenerate = Mock()

    def manage(self, action, request=None):
        return grub.manage(self.defaults, self.config, self.regenerate, action, request)

    def test_rename_and_reset_preserve_settings_and_ids(self):
        original = self.config.read_text()
        def generate(config, required, names):
            config.write_text(grub.rename_entries(original, names))
        self.regenerate.side_effect = generate
        initial = self.manage("status")
        identifier = initial["entries"][-1]["id"]
        updated = self.manage("rename", {"revision": initial["revision"], "id": identifier, "name": "Windows · SSD trabajo"})
        self.assertEqual(updated["names"], {identifier: "Windows · SSD trabajo"})
        self.assertEqual(updated["entries"][-1]["name"], "Windows · SSD trabajo")
        self.assertEqual(updated["settings"], initial["settings"])
        self.assertEqual([item["id"] for item in updated["entries"]], [item["id"] for item in initial["entries"]])
        restored = self.manage("rename", {"revision": updated["revision"], "id": identifier, "name": ""})
        self.assertEqual(restored["names"], {})
        self.assertEqual(self.config.read_text(), original)

    def test_rename_failure_rolls_back_aliases_and_revision(self):
        initial = self.manage("status")
        self.regenerate.side_effect = ValueError("bad generated configuration")
        with self.assertRaisesRegex(ValueError, "Previous names"):
            self.manage("rename", {"revision": initial["revision"], "id": initial["entries"][0]["id"], "name": "New title"})
        self.assertEqual(self.manage("status"), initial)

    def test_syntax_check_failure_keeps_active_menu_and_removes_pending_name(self):
        initial = self.manage("status")
        original = self.config.read_bytes()

        def commands(argv, **kwargs):
            if argv[0] == "/usr/sbin/grub-mkconfig":
                Path(argv[-1]).write_bytes(original)
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv[0] == "/usr/bin/grub-script-check":
                raise subprocess.CalledProcessError(1, argv, stderr="simulated syntax failure")
            raise AssertionError(argv)

        request = {"revision": initial["revision"], "id": initial["entries"][0]["id"], "name": "Main system"}
        with patch.object(grub.subprocess, "run", side_effect=commands), self.assertRaises(ValueError):
            grub.manage(self.defaults, self.config, grub.regenerate, "rename", request)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.fragment.parent / grub.NAMES_FILE).exists())
        self.assertEqual(self.manage("status"), initial)

    def test_names_reject_controls_stale_requests_and_unknown_entries(self):
        initial = self.manage("status")
        request = {"revision": initial["revision"], "id": initial["entries"][0]["id"], "name": "Renamed"}
        for extra in ({"revision": "stale"}, {"id": "missing"}, {"name": "\nreboot"}, {"name": "a" * 121}, {"name": "\x1btest"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.manage("rename", {**request, **extra})
        self.regenerate.assert_not_called()

    def test_titles_are_literal_and_boot_instructions_unchanged(self):
        original = self.config.read_text().replace("}\n", "  echo 'unchanged boot code'\n}\n")
        identifier = grub.menu_entries(original)[0]["id"]
        parser = os.environ.get("GRUB_SCRIPT_CHECK_PATH") or shutil.which("grub-script-check")
        for title in ("Debian trabajo", "Windows (SSD)", "Bob's \"Linux\" $root; reboot", "Linux \\ respaldo", "Linux $(reboot) `reboot`", "Debian ñ · 数据"):
            with self.subTest(title=title):
                renamed = grub.rename_entries(original, {identifier: title})
                self.assertEqual(grub.menu_entries(renamed)[0]["name"], title)
                self.assertEqual(renamed.splitlines()[1:], original.splitlines()[1:])
                self.assertEqual(grub.rename_entries(renamed, {identifier: title}), renamed)
                if parser:
                    subprocess.run([parser], input=renamed, capture_output=True, text=True, check=True)

    def test_title_defaults_keep_the_same_boot_entry(self):
        original = 'set default="Debian GNU/Linux"\n' + self.config.read_text()
        identifier = grub.menu_entries(original)[0]["id"]
        renamed = grub.rename_entries(original, {identifier: "Debian trabajo"})
        self.assertIn("set default='" + identifier + "'", renamed)
        self.assertEqual(grub.effective_settings(renamed, grub.menu_entries(renamed), {})["GRUB_DEFAULT"], identifier)

    def test_saved_and_next_title_references_are_resolved_without_changing_dynamic_defaults(self):
        original = ('if [ x = x ]; then\nset default="${saved_entry}"\nelse\n'
                    'set default="${next_entry}"\nfi\n') + self.config.read_text().replace('}\n', "  echo 'boot'\n}\n")
        identifier = grub.menu_entries(original)[0]["id"]
        names = {identifier: "Main Debian"}
        renamed = grub.rename_entries(original, names)
        self.assertIn('set default="${saved_entry}"', renamed)
        self.assertIn("set saved_entry='" + identifier + "'", renamed)
        self.assertIn("set next_entry='" + identifier + "'", renamed)
        self.assertEqual(grub.rename_entries(renamed, names), renamed)
        parser = os.environ.get("GRUB_SCRIPT_CHECK_PATH") or shutil.which("grub-script-check")
        if parser:
            subprocess.run([parser], input=renamed, capture_output=True, text=True, check=True)

    def test_nested_alias_does_not_change_submenu_or_other_entries(self):
        original = self.config.read_text()
        entries = grub.menu_entries(original)
        renamed = grub.menu_entries(grub.rename_entries(original, {entries[1]["id"]: "Kernel de respaldo"}))
        self.assertEqual(renamed[1]["title"], "Opciones avanzadas › Kernel de respaldo")
        self.assertEqual(renamed[0], entries[0])
        self.assertEqual(renamed[2], entries[2])

    def test_reapply_after_external_generation_is_validated_atomic_and_idempotent(self):
        original = self.config.read_text()
        names = {grub.menu_entries(original)[0]["id"]: "Debian principal"}
        with patch.object(grub.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            grub.regenerate(self.config, None, names, refresh=False)
            self.assertEqual(run.call_args.args[0][0], "/usr/bin/grub-script-check")
            self.assertEqual(self.config.with_name(self.config.name + grub.BACKUP_SUFFIX).read_text(), original)
            run.reset_mock()
            grub.regenerate(self.config, None, names, refresh=False)
            run.assert_not_called()

    def test_names_file_symlink_is_rejected(self):
        self.fragment.parent.mkdir()
        (self.fragment.parent / grub.NAMES_FILE).symlink_to(self.defaults)
        with self.assertRaises(ValueError):
            self.manage("status")

    def test_effective_boot_settings_without_aio_overrides(self):
        header = (
            'set default="${next_entry}"\n'
            'set default="1>0"\n'
            'set timeout=30\n'
            'set timeout_style=hidden\n'
            'set timeout=0\n'
            '### END /etc/grub.d/00_header ###\n'
        )
        config = header + self.config.read_text()
        self.config.write_text(config)
        status = self.manage("status")
        self.assertEqual(status["settings"], {})
        self.assertEqual(status["effective"], {
            "GRUB_DEFAULT": "gnulinux-advanced-disk>linux-6.12",
            "GRUB_TIMEOUT": "0",
            "GRUB_TIMEOUT_STYLE": "hidden",
            "GRUB_DISABLE_OS_PROBER": "true",
        })
        self.config.write_text(config.replace('default="1>0"', 'default="${saved_entry}"'))
        with patch.object(grub, "grub_environment", return_value={"saved_entry": "osprober-efi-disk"}):
            self.assertEqual(self.manage("status")["effective"]["GRUB_DEFAULT"], "osprober-efi-disk")
        self.config.write_text(config + (
            '### BEGIN /etc/grub.d/30_os-prober ###\n'
            'set timeout_style=menu\nif [ "${timeout}" = 0 ]; then\n'
            '  set timeout=10\nfi\n### END /etc/grub.d/30_os-prober ###\n'
        ))
        effective = self.manage("status")["effective"]
        self.assertEqual((effective["GRUB_TIMEOUT"], effective["GRUB_TIMEOUT_STYLE"]), ("10", "menu"))

    def test_manual_regeneration_refreshes_entries_without_changing_settings(self):
        status = self.manage("status")
        settings = {"GRUB_TIMEOUT": "8", "GRUB_DISABLE_OS_PROBER": "false"}
        self.manage("apply", {"revision": status["revision"], "settings": settings})
        previous = self.fragment.read_bytes()
        defaults = self.defaults.read_bytes()
        self.regenerate.reset_mock()

        def detect(config, required_entry, names):
            config.write_text(config.read_text() + "menuentry 'Other Linux' --id=other {\n}\n")

        self.regenerate.side_effect = detect
        updated = self.manage("regenerate")
        self.regenerate.assert_called_once_with(self.config, None, {})
        self.assertIn("other", [entry["id"] for entry in updated["entries"]])
        self.assertEqual(updated["settings"], settings)
        self.assertEqual(self.fragment.read_bytes(), previous)
        self.assertEqual(self.defaults.read_bytes(), defaults)

    def test_manual_regeneration_failure_preserves_settings(self):
        status = self.manage("status")
        settings = {"GRUB_DEFAULT": "gnulinux-simple-disk"}
        self.manage("apply", {"revision": status["revision"], "settings": settings})
        previous = self.fragment.read_bytes()
        config = self.config.read_bytes()
        self.regenerate.reset_mock()
        self.regenerate.side_effect = ValueError("generation failed")
        with self.assertRaisesRegex(ValueError, "generation failed"):
            self.manage("regenerate")
        self.regenerate.assert_called_once_with(self.config, "gnulinux-simple-disk", {})
        self.assertEqual(self.fragment.read_bytes(), previous)
        self.assertEqual(self.config.read_bytes(), config)

    def test_apply_and_restore(self):
        old_defaults = self.defaults.read_text()
        status = self.manage("status")
        entries = status["entries"]
        self.assertEqual([entry["id"] for entry in entries],
                         ["gnulinux-simple-disk", "gnulinux-advanced-disk>linux-6.12",
                          "osprober-efi-disk"])
        self.assertEqual(entries[1]["title"], "Opciones avanzadas › Debian, con Linux 6.12")
        settings = {"GRUB_DEFAULT": entries[1]["id"], "GRUB_TIMEOUT": "-1",
                    "GRUB_TIMEOUT_STYLE": "menu"}
        updated = self.manage("apply", {"revision": status["revision"], "settings": settings})
        self.assertEqual(updated["settings"], settings)
        self.assertEqual(self.fragment.read_text(), grub.render(settings))
        self.assertEqual(self.defaults.read_text(), old_defaults)
        self.manage("apply", {"revision": updated["revision"], "settings": {}})
        self.assertFalse(self.fragment.exists())
        self.assertEqual(self.defaults.read_text(), old_defaults)
        self.assertEqual(self.regenerate.call_count, 2)

    def test_reject_invalid_request_without_mutation(self):
        revision = self.manage("status")["revision"]
        for settings in (
            {"GRUB_DEFAULT": "missing"},
            {"GRUB_DEFAULT": "';touch /tmp/invalid;#"},
            {"GRUB_TIMEOUT": "1\n"},
            {"GRUB_TIMEOUT_STYLE": "arbitrary"},
            {"OTHER_VARIABLE": "42"},
            [],
        ):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.manage("apply", {"revision": revision, "settings": settings})
        with self.assertRaisesRegex(ValueError, "Reload"):
            self.manage("apply", {"revision": "stale", "settings": {"GRUB_TIMEOUT": "8"}})
        self.assertFalse(self.fragment.exists())
        self.regenerate.assert_not_called()

    def test_restore_previous_fragment_on_update_failure(self):
        initial = self.manage("status")
        self.regenerate.side_effect = subprocess.CalledProcessError(1, ["update-grub"], stderr="simulated failure")
        with self.assertRaisesRegex(ValueError, "Previous settings restored"):
            self.manage("apply", {"revision": initial["revision"], "settings": {"GRUB_TIMEOUT": "5"}})
        self.assertFalse(self.fragment.exists())
        self.fragment.write_text(grub.render({"GRUB_TIMEOUT": "10"}))
        before = self.manage("status")
        with self.assertRaisesRegex(ValueError, "simulated failure"):
            self.manage("apply", {"revision": before["revision"], "settings": {}})
        self.assertEqual(self.manage("status"), before)

    def test_validate_generated_menu_before_replacing_boot_configuration(self):
        original = self.config.read_text()

        def generate(argv, **_kwargs):
            if argv[0] == "/usr/sbin/grub-mkconfig":
                Path(argv[-1]).write_text("menuentry 'Debian' --id=debian {\n}\n")
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv[0] == "/usr/bin/grub-script-check":
                return subprocess.CompletedProcess(argv, 0, "", "")
            raise AssertionError(f"Comando inesperado: {argv}")

        with patch.object(grub.subprocess, "run", side_effect=generate):
            with self.assertRaisesRegex(ValueError, "selected entry is missing"):
                grub.regenerate(self.config, "missing")
            self.assertEqual(self.config.read_text(), original)
            grub.regenerate(self.config, "debian")
        self.assertIn("--id=debian", self.config.read_text())
        backup = self.config.with_name(self.config.name + grub.BACKUP_SUFFIX)
        self.assertEqual(backup.read_text(), original)

    def test_reject_empty_or_entryless_configuration(self):
        original = self.config.read_text()
        for contents, message in (("", "empty configuration"),
                                  ("set timeout=5\n", "no bootable menu entries")):
            with self.subTest(contents=contents):
                def empty(argv, _contents=contents, **_kwargs):
                    if argv[0] == "/usr/sbin/grub-mkconfig":
                        Path(argv[-1]).write_text(_contents)
                    return subprocess.CompletedProcess(argv, 0, "", "")

                with patch.object(grub.subprocess, "run", side_effect=empty):
                    with self.assertRaisesRegex(ValueError, message):
                        grub.regenerate(self.config, None)
                self.assertEqual(self.config.read_text(), original)

    def test_reject_invalid_grub_syntax(self):
        original = self.config.read_text()

        def generate(argv, **_kwargs):
            if argv[0] == "/usr/sbin/grub-mkconfig":
                Path(argv[-1]).write_text("menuentry 'Debian' --id=debian {\n")
                return subprocess.CompletedProcess(argv, 0, "", "")
            raise subprocess.CalledProcessError(1, argv, stderr="syntax error")

        with patch.object(grub.subprocess, "run", side_effect=generate):
            with self.assertRaisesRegex(ValueError, "invalid configuration"):
                grub.regenerate(self.config, None)
        self.assertEqual(self.config.read_text(), original)
        self.assertFalse(self.config.with_name(self.config.name + grub.BACKUP_SUFFIX).exists())

    def test_reject_regeneration_timeout(self):
        original = self.config.read_text()
        with patch.object(grub.subprocess, "run", side_effect=subprocess.TimeoutExpired(["grub-mkconfig"], 1)):
            with self.assertRaisesRegex(ValueError, "timed out"):
                grub.regenerate(self.config, None)
        self.assertEqual(self.config.read_text(), original)

    def test_decline_modified_fragment_and_missing_grub(self):
        self.fragment.parent.mkdir()
        # Sin esto, con umask 002 la carpeta queda en 0775 y el ayudante se
        # niega antes por permisos, así que la prueba no llegaba a comprobar
        # el fragmento modificado fuera de la aplicación.
        self.fragment.parent.chmod(0o755)
        self.fragment.write_text("GRUB_TIMEOUT=20\n")
        with self.assertRaisesRegex(ValueError, "modified outside"):
            self.manage("status")
        self.config.unlink()
        with self.assertRaisesRegex(ValueError, "generated GRUB"):
            self.manage("status")

    def test_fragment_is_read_last_and_legacy_is_migrated(self):
        self.assertGreater(grub.DROP_IN, "ayusos.cfg")
        directory = self.fragment.parent
        directory.mkdir()
        directory.chmod(0o755)
        legacy = directory / grub.LEGACY_DROP_IN
        legacy.write_text(grub.render({"GRUB_TIMEOUT": "2"}))
        status = self.manage("status")
        self.assertEqual(status["settings"], {"GRUB_TIMEOUT": "2"})
        self.assertTrue(status["legacy"])
        self.manage("apply", {"revision": status["revision"], "settings": {"GRUB_TIMEOUT": "2"}})
        self.assertFalse(legacy.exists())
        self.assertEqual(self.fragment.read_text(), grub.render({"GRUB_TIMEOUT": "2"}))
        self.regenerate.assert_called_once()

    def test_os_prober_toggle(self):
        # Debian lo desactiva por defecto; /etc/default/grub puede activarlo.
        status = self.manage("status")
        self.assertEqual(status["effective"]["GRUB_DISABLE_OS_PROBER"], "true")
        self.assertIn("os_prober_installed", status)
        self.defaults.write_text(self.defaults.read_text() + "GRUB_DISABLE_OS_PROBER=false\n")
        status = self.manage("status")
        self.assertEqual(status["effective"]["GRUB_DISABLE_OS_PROBER"], "false")
        # El fragmento de la app se lee el último y manda; aplicar regenera GRUB.
        updated = self.manage("apply", {"revision": status["revision"],
                                        "settings": {"GRUB_DISABLE_OS_PROBER": "true"}})
        self.assertEqual(self.fragment.read_text(),
                         grub.HEADER + "GRUB_DISABLE_OS_PROBER='true'\n")
        self.assertEqual(updated["effective"]["GRUB_DISABLE_OS_PROBER"], "true")
        self.assertEqual(self.regenerate.call_count, 1)
        updated = self.manage("apply", {"revision": updated["revision"],
                                        "settings": {"GRUB_DISABLE_OS_PROBER": "false"}})
        self.assertEqual(updated["effective"]["GRUB_DISABLE_OS_PROBER"], "false")
        self.assertEqual(self.regenerate.call_count, 2)
        with self.assertRaises(ValueError):
            self.manage("apply", {"revision": updated["revision"],
                                  "settings": {"GRUB_DISABLE_OS_PROBER": "yes"}})

    def test_reports_overridden_values(self):
        directory = self.fragment.parent
        directory.mkdir()
        directory.chmod(0o755)
        self.fragment.write_text(grub.render({"GRUB_TIMEOUT": "2"}))
        self.config.write_text("set timeout_style=menu\nset timeout=5\n"
                               "### END /etc/grub.d/00_header ###\n" + self.config.read_text())
        self.assertEqual(self.manage("status")["overridden"], ["GRUB_TIMEOUT"])

    def test_reports_only_entries_added_by_os_prober(self):
        native = self.config.read_text()
        begin = "### BEGIN /etc/grub.d/30_os-prober ###\n"
        end = "### END /etc/grub.d/30_os-prober ###\n"
        self.config.write_text(native + "\n" + begin + end)
        self.assertFalse(self.manage("status")["os_prober_has_entries"])

        self.config.write_text(native + "\n" + begin
                               + "menuentry 'AyusOS Linux' --id osprober-ayusos {\n}\n" + end)
        self.assertTrue(self.manage("status")["os_prober_has_entries"])
        self.config.write_text(native + "\nmenuentry 'AyusOS' --id aio-ayusos-test {\n}\n")
        self.assertTrue(self.manage("status")["os_prober_has_entries"])

    def test_ayusos_btrfs_fallback_requires_identity_and_grub_menu(self):
        uuid = "2cca16be-1525-42cc-9830-162677ea52d4"
        device = {"name": "/dev/test", "fstype": "btrfs", "uuid": uuid, "mountpoints": [None]}
        files = {
            "/@/etc/ayusos-release": 'AYUSOS_VERSION="1.5"\n',
            "/@/boot/grub/grub.cfg": "menuentry 'AyusOS' {\n}\n",
        }
        def probe(_device, path):
            return files.get(path, "")
        [entry] = ayusos_probe.entries([device, device], set(), probe)
        self.assertIn("--fs-uuid --set=root " + uuid, entry)
        self.assertIn("configfile /@/boot/grub/grub.cfg", entry)
        self.assertEqual(list(ayusos_probe.entries([device], {uuid}, probe)), [])
        self.assertEqual(list(ayusos_probe.entries(
            [{**device, "mountpoints": ["/mnt"]}], set(), probe)), [])
        files.pop("/@/boot/grub/grub.cfg")
        self.assertEqual(list(ayusos_probe.entries([device], set(), probe)), [])

    def test_ayusos_btrfs_fallback_obeys_disabled_detection(self):
        with patch.dict(os.environ, {"GRUB_DISABLE_OS_PROBER": "true"}, clear=True), \
             patch.object(ayusos_probe, "read_command") as read:
            ayusos_probe.main()
        read.assert_not_called()



    def test_flatpak_detection_and_host_commands(self):
        # es_flatpak() detecta FLATPAK_ID
        with patch.dict(os.environ, {'FLATPAK_ID': 'test.app'}, clear=True):
            self.assertTrue(grub.es_flatpak())
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(grub.es_flatpak())

        # comando_host() usa flatpak-spawn --host en Flatpak
        with patch.dict(os.environ, {'FLATPAK_ID': 'test.app'}, clear=True):
            self.assertEqual(grub.comando_host("cmd", "arg"), ["flatpak-spawn", "--host", "cmd", "arg"])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(grub.comando_host("cmd", "arg"), ["cmd", "arg"])

    def test_grub_environment_uses_host_in_flatpak(self):
        with patch.dict(os.environ, {'FLATPAK_ID': 'test.app'}, clear=True):
            with patch.object(grub.subprocess, "run") as mock_run:
                mock_run.return_value = subprocess.CompletedProcess([], 0, "saved_entry=test\n", "")
                grub.grub_environment(self.config)
                mock_run.assert_called_once()
                args = mock_run.call_args.args[0]
                self.assertEqual(args[:2], ["flatpak-spawn", "--host"])
                self.assertEqual(args[2], "/usr/bin/grub-editenv")

    def test_os_prober_disabled_uses_host_in_flatpak(self):
        with patch.dict(os.environ, {'FLATPAK_ID': 'test.app'}, clear=True):
            with patch.object(grub.subprocess, "run") as mock_run:
                mock_run.return_value = subprocess.CompletedProcess([], 0, "true", "")
                grub.os_prober_disabled(self.defaults)
                mock_run.assert_called_once()
                args = mock_run.call_args.args[0]
                self.assertEqual(args[:2], ["flatpak-spawn", "--host"])

    def test_regenerate_uses_host_commands_in_flatpak(self):
        with patch.dict(os.environ, {'FLATPAK_ID': 'test.app'}, clear=True):
            with patch.object(grub.subprocess, "run") as mock_run:
                def side_effect(argv, **kwargs):
                    if argv[0] == "flatpak-spawn" and argv[1] == "--host" and argv[2] == "/usr/sbin/grub-mkconfig":
                        Path(argv[-1]).write_text("menuentry 'Test' --id=test {\n}\n")
                        return subprocess.CompletedProcess(argv, 0, "", "")
                    if argv[0] == "flatpak-spawn" and argv[1] == "--host" and argv[2] == "/usr/bin/grub-script-check":
                        return subprocess.CompletedProcess(argv, 0, "", "")
                    raise AssertionError(f"Unexpected argv: {argv}")
                mock_run.side_effect = side_effect
                self.config.read_text()
                grub.regenerate(self.config, "test")
                # Verificar que se llamaron los comandos correctos
                calls = [call.args[0] for call in mock_run.call_args_list]
                self.assertTrue(any(c[0] == "flatpak-spawn" and c[1] == "--host" and c[2] == "/usr/sbin/grub-mkconfig" for c in calls))
                self.assertTrue(any(c[0] == "flatpak-spawn" and c[1] == "--host" and c[2] == "/usr/bin/grub-script-check" for c in calls))

    def test_main_checks_host_tools_in_flatpak(self):
        with patch.dict(os.environ, {'FLATPAK_ID': 'test.app'}, clear=True):
            with patch.object(grub.subprocess, "run") as mock_run:
                with patch.object(grub.os, "geteuid", return_value=0):
                    with patch.object(grub.sys, "argv", ["grub", "status"]):
                        # Simular que grub-mkconfig y grub-script-check existen en el host
                        mock_run.return_value = subprocess.CompletedProcess([], 0, "", "")
                        real_open = os.open
                        with patch.object(grub.os, "open", side_effect=lambda *a, **k: real_open(os.devnull, os.O_RDWR)):
                            with patch.object(grub, "manage", return_value={}):
                                grub.main()
                calls = [call.args[0] for call in mock_run.call_args_list]
                # Debe verificar grub-mkconfig --version y grub-script-check --version en el host
                self.assertTrue(any(c == ["flatpak-spawn", "--host", "/usr/sbin/grub-mkconfig", "--version"] for c in calls))
                self.assertTrue(any(c == ["flatpak-spawn", "--host", "/usr/bin/grub-script-check", "--version"] for c in calls))

    def test_main_rejects_missing_host_tools_in_flatpak(self):
        with patch.dict(os.environ, {'FLATPAK_ID': 'test.app'}, clear=True):
            with patch.object(grub.subprocess, "run") as mock_run:
                with patch.object(grub.os, "geteuid", return_value=0):
                    with patch.object(grub.sys, "argv", ["grub", "status"]):
                        # Simular que grub-script-check NO existe en el host
                        def side_effect(argv, **kwargs):
                            if argv[2] == "/usr/sbin/grub-mkconfig":
                                return subprocess.CompletedProcess(argv, 0, "", "")
                            if argv[2] == "/usr/bin/grub-script-check":
                                raise subprocess.CalledProcessError(1, argv, stderr="not found")
                            raise AssertionError(f"Unexpected argv: {argv}")
                        mock_run.side_effect = side_effect
                        with self.assertRaises(ValueError) as cm:
                            grub.main()
                        self.assertIn("grub-script-check is not installed on host", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
