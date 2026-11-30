#!/usr/bin/env python3
"""Test the maintenance launcher and its summary without running system tasks."""
import ast
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

if not Gtk.init_check([])[0]:
    print("Sin pantalla: prueba GTK del acceso de mantenimiento omitida (usar xvfb-run).")
    sys.exit(0)

source = Path(__file__).resolve().parents[1] / "package/usr/bin/aio-debian-gui"
tree = ast.parse(source.read_text())
pasos = ast.literal_eval(next(node.value for node in tree.body if isinstance(node, ast.Assign)
                              and any(isinstance(target, ast.Name) and target.id == "PASOS" for target in node.targets)))
cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "VentanaPrincipal")
env = {"GLib": GLib, "Gtk": Gtk, "PASOS": pasos, "traducir": lambda value: value}
names = {"_iniciar_mantenimiento_estandar", "_mostrar_resumen_mantenimiento_directo"}
for node in cls.body:
    if isinstance(node, ast.FunctionDef) and node.name in names:
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), env)


class Window(Gtk.Window):
    def __init__(self):
        super().__init__()
        self.destruida = False
        self.consultando_estados = False
        self.notebook = Gtk.Notebook()
        self.notebook.append_page(Gtk.Box(), Gtk.Label(label="Mantenimiento"))
        self.botones_preset = {"estandar": Gtk.Button()}
        self._aplicar_preset = Mock()
        self._iniciar = Mock()
        self.estado = Gtk.Label(label="Terminó con errores. Revisa el registro.")
        self.resultados_tareas = {"upgrade": (None, "Completada"), "autoremove": (None, "Error"),
                                 "rebootcheck": (None, "No ejecutada")}
        self.errores_tareas = {"autoremove": "fallo simulado"}

    def _scroll_tarjetas(self, child):
        scroll = Gtk.ScrolledWindow()
        scroll.add(child)
        return scroll


for name in names:
    setattr(Window, name, env[name])


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.window = Window()
        self.addCleanup(self.window.destroy)

    def test_waits_for_status_then_uses_standard_preset_and_normal_confirmation(self):
        self.window.consultando_estados = True
        self.assertEqual(self.window._iniciar_mantenimiento_estandar(), GLib.SOURCE_CONTINUE)
        self.window._iniciar.assert_not_called()
        self.window.consultando_estados = False
        self.assertEqual(self.window._iniciar_mantenimiento_estandar(), GLib.SOURCE_REMOVE)
        self.window._aplicar_preset.assert_called_once_with(self.window.botones_preset["estandar"], "estandar")
        self.window._iniciar.assert_called_once_with(None)
        self.assertTrue(self.window.resumen_mantenimiento_directo)

    def test_destroyed_window_never_starts_maintenance(self):
        self.window.destruida = True
        self.assertEqual(self.window._iniciar_mantenimiento_estandar(), GLib.SOURCE_REMOVE)
        self.window._iniciar.assert_not_called()

    def test_summary_contains_success_error_and_skipped_tasks(self):
        self.window.resumen_mantenimiento_directo = True
        seen = []

        def inspect(dialog):
            self.assertEqual(dialog.get_title(), "Actualización de paquetes")
            text = dialog.get_content_area().get_children()[0].get_child()
            buffer = text.get_buffer()
            seen.append(buffer.get_text(*buffer.get_bounds(), True))
            return Gtk.ResponseType.CLOSE

        with patch.object(Gtk.Dialog, "run", inspect):
            self.window._mostrar_resumen_mantenimiento_directo()
            self.window._mostrar_resumen_mantenimiento_directo()
        self.assertEqual(len(seen), 1)
        self.assertIn("Actualizar los paquetes del sistema: Completada", seen[0])
        self.assertIn("Eliminar dependencias huérfanas: Error", seen[0])
        self.assertIn("No ejecutada", seen[0])
        self.assertIn("fallo simulado", seen[0])


if __name__ == "__main__":
    unittest.main()
