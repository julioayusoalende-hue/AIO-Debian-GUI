#!/usr/bin/env python3
"""Flujo GTK de selección múltiple y cola de instalación del gestor de software."""
import sys
import time
from threading import Event
from pathlib import Path
from unittest.mock import patch

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

if not Gtk.init_check([])[0]:
    print('Sin pantalla: prueba GTK de la cola omitida (usar xvfb-run).')
    sys.exit(0)

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'package/usr/lib/aio-debian-gui'))
from software_manager import backend
from software_manager.manager import SoftwareManagerPage

window = Gtk.Window()
page = SoftwareManagerPage(window, lambda text: text, lambda: False)
page.store.clear()
for row in (
    ('Uno', 'uno:amd64', '1.0', 'Disponible', 'amd64'),
    ('Dos', 'dos:amd64', '2.0', 'Actualizable', 'amd64'),
    ('Tres', 'tres:amd64', '3.0', 'Instalado', 'amd64'),
):
    page.store.append(row)
selection = page.view.get_selection()
for index in range(3):
    selection.select_path(Gtk.TreePath.new_from_indices([index]))
assert [row[1] for row in page.selected_rows()] == [
    'uno:amd64', 'dos:amd64', 'tres:amd64']

page.queue_action('install')
assert [item['identifier'] for item in page.queue] == ['uno:amd64']
page.queue_action('upgrade')
assert [item['identifier'] for item in page.queue] == ['uno:amd64', 'dos:amd64']
page.queue_action('remove')
assert [item['identifier'] for item in page.queue] == [
    'uno:amd64', 'dos:amd64', 'tres:amd64']
page.queue_action('install')
assert len(page.queue) == 3, 'No se deben duplicar paquetes en la cola'
assert page.queue_frame.get_visible()
labels = [row.get_child().get_children()[0].get_text()
          for row in page.queue_list.get_children()]
assert labels == ['Instalar Uno', 'Actualizar Dos', 'Desinstalar Tres'], labels
page.dequeue(1)
assert [item['identifier'] for item in page.queue] == ['uno:amd64', 'tres:amd64']

# La cola pertenece a la página y al ámbito actuales: al cambiar, se vacía.
with patch.object(page, 'load'):
    page.page.set_active(1)
assert page.queue == [] and not page.queue_frame.get_visible()
with patch.object(page, 'load'):
    page.page.set_active(0)

for index in range(3):
    selection.select_path(Gtk.TreePath.new_from_indices([index]))
page.queue_action('install')
assert [item['identifier'] for item in page.queue] == ['uno:amd64']
captured = {}


def fake_execute(items, current_page, scope, fingerprints):
    captured.update(items=items, page=current_page, scope=scope, fingerprints=fingerprints)


approved_plan = 'Inst uno:amd64 (1.0 Debian:stable)\nConf uno:amd64 (1.0 Debian:stable)\n'
with patch.object(backend, 'run', return_value=approved_plan), \
        patch.object(page, 'message', return_value=True), \
        patch.object(page, 'execute_queue', side_effect=fake_execute):
    page.apply_queue()
    limit = time.monotonic() + 3
    while not captured and time.monotonic() < limit:
        while Gtk.events_pending():
            Gtk.main_iteration()
        time.sleep(.005)
    assert captured, 'No se confirmó la cola'
    assert [item['identifier'] for item in captured['items']] == ['uno:amd64']
    assert captured['page'] == 0 and not page.busy
    assert captured['fingerprints'] == {'install': backend.apt_plan_digest(approved_plan)}

for error in (None, 'APT devolvió un error de prueba'):
    continuar = Event()

    def ejecutar(_command, progress):
        progress(0.42)
        assert continuar.wait(3)
        if error:
            raise RuntimeError(error)

    with patch.object(backend, 'run_with_progress', side_effect=ejecutar), \
         patch.object(page, 'message', return_value=True) as dialog, \
         patch.object(page, 'load'):
        page.modify('Desinstalar Uno', ['apt'])
        assert page.progress.get_visible()
        try:
            limit = time.monotonic() + 2
            while page.progress.get_fraction() < 0.42 and time.monotonic() < limit:
                while Gtk.events_pending():
                    Gtk.main_iteration()
                time.sleep(.005)
            assert page.progress.get_fraction() == 0.42
        finally:
            continuar.set()
        limit = time.monotonic() + 2
        while page.busy and time.monotonic() < limit:
            while Gtk.events_pending():
                Gtk.main_iteration()
            time.sleep(.005)
        assert not page.busy and not page.progress.get_visible()
        assert dialog.call_args.args == (('Error', error) if error else
                                        ('Operación completada', 'Desinstalar Uno'))

page.destroy()
window.destroy()
print('✔ Selección múltiple y cola de instalación en GTK')
