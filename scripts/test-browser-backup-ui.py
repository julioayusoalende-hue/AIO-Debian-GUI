#!/usr/bin/env python3
"""Browser backup dialogs and worker handoff with synthetic data only."""
import ast
import datetime
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk

if not Gtk.init_check([])[0]:
    print("Sin pantalla: prueba GTK de navegador omitida (usar xvfb-run).")
    sys.exit(0)

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "package/usr/lib/aio-debian-gui"))
from aio_core import browser_backup as backend

source = root / "package/usr/bin/aio-debian-gui"
tree = ast.parse(source.read_text())
cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "VentanaPrincipal")
env = {"Gtk": Gtk, "Gio": Gio, "GLib": GLib, "Path": Path, "os": os, "datetime": datetime,
       "threading": threading, "core_browser_backup": backend,
       "traducir": lambda text: text, "etiqueta": lambda text: Gtk.Label(label=text, wrap=True)}
names = {"_accion_navegador", "_abrir_exportador_chrome", "_procesar_navegador",
         "_confirmar_restauracion_navegador", "_navegador_finalizado"}
for node in cls.body:
    if isinstance(node, ast.FunctionDef) and node.name in names:
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), env)


class Window(Gtk.Window):
    def __init__(self, directory):
        super().__init__()
        for name in ("backup_action_in_progress", "en_curso", "diagnostico_en_curso",
                     "comprobando_actualizacion", "programando"):
            setattr(self, name, False)
        self.preferencias = {"carpeta_repositorios": directory}
        self.backup_status = Gtk.Label()
        self._actualizar_sensibilidad = Mock()
        self._mensaje = Mock()
        self._confirmar_escritorio = Mock(return_value=True)


for name in names:
    setattr(Window, name, env[name])


class BrowserDialogTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.window = Window(directory)
        self.addCleanup(self.window.destroy)
        self.profile = backend.Profile("chromium", Path(directory), Path(directory) / "Default", "Chromium · Default")
        self.password = "synthetic test password"
        self.enterContext(patch.object(backend, "discover", return_value=[self.profile]))

    def fill(self, dialog, restore=False):
        if isinstance(dialog, Gtk.FileChooserDialog):
            return Gtk.ResponseType.OK
        entries = [item for item in dialog.get_content_area().get_children() if isinstance(item, Gtk.Entry)]
        self.assertEqual(len(entries), 1 if restore else 2)
        for entry in entries:
            self.assertFalse(entry.get_visibility())
            entry.set_text(self.password)
        return Gtk.ResponseType.OK

    def test_backup_dialog_hands_profile_components_and_password_to_worker(self):
        with patch.object(Gtk.Dialog, "run", lambda dialog: self.fill(dialog)), patch.object(threading, "Thread") as thread:
            self.window._accion_navegador(None, "browser-backup")
        args = thread.call_args.kwargs["args"]
        self.assertEqual(args[:3], ("browser-backup", self.profile, ["bookmarks", "passwords"]))
        self.assertTrue(args[3].endswith(".gpg"))
        self.assertEqual(args[4], self.password)
        self.assertTrue(self.window.backup_action_in_progress)
        thread.return_value.start.assert_called_once()

    def test_native_export_opens_chrome_without_reading_profiles(self):
        for action, uri in (("chrome-passwords", "chrome://password-manager/settings"),
                            ("chrome-bookmarks", "chrome://bookmarks/")):
            with self.subTest(action=action), patch.object(Gio.DesktopAppInfo, "new") as desktop:
                self.window._accion_navegador(None, action)
                desktop.assert_called_once_with("google-chrome.desktop")
                desktop.return_value.launch_uris.assert_called_once_with([uri], None)
        backend.discover.assert_not_called()
        self.window._mensaje.assert_not_called()

    def test_native_export_falls_back_to_flatpak_and_manual_address(self):
        flatpak = Mock()
        with patch.object(Gio.DesktopAppInfo, "new", side_effect=[None, flatpak]) as desktop:
            self.window._accion_navegador(None, "chrome-bookmarks")
        self.assertEqual(desktop.call_args.args, ("com.google.Chrome.desktop",))
        flatpak.launch_uris.assert_called_once_with(["chrome://bookmarks/"], None)

        with patch.object(Gio.DesktopAppInfo, "new", return_value=None):
            self.window._accion_navegador(None, "chrome-passwords")
        message = self.window._mensaje.call_args.args[2]
        self.assertIn("chrome://password-manager/settings", message)
        self.assertIn("sin cifrar", message)

    def test_restore_file_chooser_uses_selected_encrypted_copy(self):
        path = str(self.profile.root / "selected.gpg")
        with patch.object(Gtk.Dialog, "run", lambda dialog: self.fill(dialog, restore=True)), \
                patch.object(Gtk.FileChooserDialog, "get_filename", return_value=path), \
                patch.object(threading, "Thread") as thread:
            self.window._accion_navegador(None, "browser-restore")
        self.assertEqual(thread.call_args.kwargs["args"],
                         ("browser-restore", self.profile, ["bookmarks", "passwords"], path, self.password))

    def test_cancel_and_busy_window_never_start_an_operation(self):
        with patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.CANCEL), \
                patch.object(threading, "Thread") as thread:
            self.window._accion_navegador(None, "browser-backup")
            self.window.backup_action_in_progress = True
            self.window._accion_navegador(None, "browser-restore")
        thread.assert_not_called()

    def test_restore_requires_confirmation_after_decryption(self):
        meta = {"browser": "chromium", "components": ["bookmarks"], "keys": []}
        self.window.backup_action_in_progress = True
        self.window._confirmar_escritorio.return_value = False
        with patch.object(backend, "read", return_value=(meta, {"Bookmarks": b"data"})), \
                patch.object(backend, "restore") as restore, \
                patch.object(GLib, "idle_add", side_effect=lambda callback, *args: callback(*args)):
            self.window._procesar_navegador("browser-restore", self.profile, ["bookmarks"],
                                           "test.gpg", self.password)
        self.window._confirmar_escritorio.assert_called_once()
        restore.assert_not_called()
        self.assertFalse(self.window.backup_action_in_progress)

    def test_wrong_password_restores_ui_state_without_touching_profile(self):
        self.window.backup_action_in_progress = True
        with patch.object(backend, "read", side_effect=ValueError("Contraseña incorrecta")), \
                patch.object(backend, "restore") as restore, \
                patch.object(GLib, "idle_add", side_effect=lambda callback, *args: callback(*args)):
            self.window._procesar_navegador("browser-restore", self.profile, ["passwords"],
                                           "test.gpg", self.password)
        self.assertFalse(self.window.backup_action_in_progress)
        self.window._mensaje.assert_called_once()
        restore.assert_not_called()


if __name__ == "__main__":
    unittest.main()
