#!/usr/bin/env python3
"""Exercise the GRUB name dialog without administrator actions."""
import ast
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

if not Gtk.init_check([])[0]:
    print("Sin pantalla: prueba GTK de nombres GRUB omitida (usar xvfb-run).")
    sys.exit(0)
source = Path(__file__).resolve().parents[1] / "package/usr/bin/aio-debian-gui"
tree = ast.parse(source.read_text())
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "VentanaPrincipal")
method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_editar_nombres_grub")
env = {"Gtk": Gtk, "json": json, "threading": threading, "traducir": lambda x: x,
       "etiqueta": lambda text: Gtk.Label(label=text, wrap=True)}
exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), "exec"), env)


class Window(Gtk.Window):
    _editar_nombres_grub = env["_editar_nombres_grub"]

    def __init__(self):
        super().__init__()
        self.grub_estado = {"revision": "current", "names": {"windows": "Windows original alias"},
                            "entries": [{"id": "debian", "title": "Debian", "name": "Debian"},
                                        {"id": "windows", "title": "Windows original alias", "name": "Windows original alias"}]}
        self.grub_action_in_progress = False
        self.grub_pagina = Gtk.Box()
        self.grub_mensaje = Gtk.Label()
        self._procesar_grub = Mock()
        self._actualizar_sensibilidad = Mock()


class DialogTests(unittest.TestCase):
    def setUp(self):
        self.window = Window()
        self.addCleanup(self.window.destroy)

    def choose(self, dialog, response, name="Windows trabajo"):
        children = dialog.get_content_area().get_children()
        selector = next(item for item in children if isinstance(item, Gtk.ComboBoxText))
        entry = next(item for item in children if isinstance(item, Gtk.Entry))
        selector.set_active_id("windows")
        self.assertEqual(entry.get_text(), "Windows original alias")
        entry.set_text(name)
        return response

    def test_saves_name_for_selected_id_with_current_revision(self):
        with patch.object(Gtk.Dialog, "run", lambda dialog: self.choose(dialog, Gtk.ResponseType.OK)), \
                patch.object(threading, "Thread") as thread:
            self.window._editar_nombres_grub(None)
        arguments, = thread.call_args.kwargs["args"]
        self.assertEqual(arguments[0], "rename")
        self.assertEqual(json.loads(arguments[1]), {"revision": "current", "id": "windows", "name": "Windows trabajo"})
        self.assertTrue(self.window.grub_action_in_progress)
        thread.return_value.start.assert_called_once()

    def test_original_name_removes_alias(self):
        with patch.object(Gtk.Dialog, "run", lambda dialog: self.choose(dialog, Gtk.ResponseType.REJECT)), \
                patch.object(threading, "Thread") as thread:
            self.window._editar_nombres_grub(None)
        self.assertEqual(json.loads(thread.call_args.kwargs["args"][0][1])["name"], "")

    def test_cancel_does_not_change_boot_configuration(self):
        with patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.CANCEL), \
                patch.object(threading, "Thread") as thread:
            self.window._editar_nombres_grub(None)
        thread.assert_not_called()
        self.assertFalse(self.window.grub_action_in_progress)

    def test_busy_or_unloaded_state_never_opens_dialog(self):
        with patch.object(Gtk.Dialog, "run") as run:
            self.window.grub_action_in_progress = True
            self.window._editar_nombres_grub(None)
            self.window.grub_action_in_progress = False
            self.window.grub_estado = None
            self.window._editar_nombres_grub(None)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
