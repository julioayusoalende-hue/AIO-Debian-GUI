"""Originales Rolling y acciones de galería: solo cambia la sesión al elegir."""
import hashlib
import json
import os
import sys
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "package/usr/lib/aio-debian-gui/extensions"))
sys.path.insert(0, str(ROOT.parent / "package/usr/lib/aio-debian-gui"))

from ayusos import pages
from ayusos.aio_core import ayusos_branding as branding
from gi.repository import Gio, GLib, Gtk, GdkPixbuf

WALLS = ROOT / "package/usr/share/backgrounds/ayusos"
XML = ROOT / "package/usr/share/gnome-background-properties/ayusos-rolling.xml"


class Gallery(pages.AyusOSPagesMixin):
    def __init__(self):
        self.branding_status = Gtk.Label()


def descendants(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from descendants(child)


class RollingWallpapersTests(unittest.TestCase):
    def test_exact_images_and_catalog(self):
        manifest = json.loads((ROOT / "wallpapers-rolling.json").read_text())
        self.assertEqual(len(manifest["files"]), 12)
        catalog = ET.parse(XML).getroot().findall("wallpaper")
        self.assertEqual(len(catalog), 6)
        names = {Path(node.findtext(tag)).name for node in catalog
                 for tag in ("filename", "filename-dark")}
        self.assertEqual(names, {"rolling-" + entry["name"] for entry in manifest["files"]})
        for entry in manifest["files"]:
            path = WALLS / ("rolling-" + entry["name"])
            data = path.read_bytes()
            self.assertEqual(len(data), entry["size"])
            self.assertEqual(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest(),
                             entry["git_blob"])
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
            self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), tuple(entry.get("resolution", [2560,1440])))
            if entry["name"].startswith("quietud-de-jade-"):
                self.assertEqual(entry["source_commit"], "0bf2d3923327f1e46941672eb1a38e14e67e7e27")
                self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"])
                self.assertEqual(entry["resolution"], [3840,2160])

    def test_catalog_lists_six_complete_pairs_without_hiding_old_images(self):
        with patch.object(branding, "WALLPAPERS_DIR", WALLS):
            pairs = branding.get_rolling_wallpaper_pairs()
            self.assertEqual(len(pairs), 6)
            all_walls = branding.get_available_wallpapers()
            self.assertTrue(any(w["id"] == "ayusos-claro" for w in all_walls))
            self.assertFalse(branding.set_wallpaper_pair(pairs[0]["light"], pairs[1]["dark"]))
            self.assertFalse(branding.set_wallpaper_pair("/tmp/not-a-wallpaper", pairs[0]["dark"]))

    def test_real_gallery_click_sets_only_the_two_uris(self):
        if not Gtk.init_check([])[0]:
            self.skipTest("GTK sin pantalla")
        if os.environ.get("GSETTINGS_BACKEND") != "memory":
            self.skipTest("La prueba de interacción aislada requiere GSETTINGS_BACKEND=memory")
        settings = Gio.Settings.new("org.gnome.desktop.background")
        interface = Gio.Settings.new("org.gnome.desktop.interface")
        previous_scheme = interface.get_string("color-scheme")
        settings.set_string("picture-uri", "file:///tmp/original.jpg")
        settings.set_string("picture-uri-dark", "file:///tmp/original-dark.jpg")
        with patch.object(branding, "WALLPAPERS_DIR", WALLS):
            gallery = Gallery()
            pairs = branding.get_rolling_wallpaper_pairs()
            for pair in pairs:
                card = gallery._crear_tarjeta_pareja_wallpaper(pair)
                button = next(w for w in descendants(card) if isinstance(w, Gtk.Button)
                              and "Usar pareja" in w.get_label())
                self.assertIn(pair["name"], button.get_accessible().get_name())
                card.destroy()
            self.assertEqual(settings.get_string("picture-uri"), "file:///tmp/original.jpg")
            self.assertEqual(settings.get_string("picture-uri-dark"), "file:///tmp/original-dark.jpg")
            pair = next(pair for pair in pairs if pair["id"] == "quietud-de-jade")
            card = gallery._crear_tarjeta_pareja_wallpaper(pair)
            button = next(w for w in descendants(card) if isinstance(w, Gtk.Button)
                          and "Usar pareja" in w.get_label())
            button.clicked()
            limit = time.monotonic() + 10
            while "correctamente" not in gallery.branding_status.get_text() and time.monotonic() < limit:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.01)
            self.assertIn("correctamente", gallery.branding_status.get_text())
            self.assertEqual(settings.get_string("picture-uri"), Path(pair["light"]).as_uri())
            self.assertEqual(settings.get_string("picture-uri-dark"), Path(pair["dark"]).as_uri())
            self.assertEqual(interface.get_string("color-scheme"), previous_scheme)
            card.destroy()
            gallery.branding_status.destroy()


if __name__ == "__main__":
    unittest.main()
