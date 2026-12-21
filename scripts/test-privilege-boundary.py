#!/usr/bin/env python3
"""Regresiones de la frontera privilegiada sin GTK, root ni operaciones APT."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / 'package/usr/lib/aio-debian-gui'

# Importar solo los módulos bajo prueba, no el inicializador GTK del core.
core = types.ModuleType('aio_core')
core.__path__ = [str(LIB / 'aio_core')]
sys.modules['aio_core'] = core
from aio_core import constants

spec = importlib.util.spec_from_file_location('aio_admin', LIB / 'software_manager/admin.py')
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)

DIGEST = 'a' * 64
RULE = '''polkit.addRule(function(action, subject) {
    if (action.id === "es.aiodebian.gui.mantenimiento" &&
        action.lookup("program") === "/usr/lib/aio-debian-gui/aio-debian-gui-helper" &&
        subject.user === "julio" &&
        subject.local &&
        subject.active) {
        return polkit.Result.YES;
    }
});
'''


class PrivilegeTests(unittest.TestCase):
    def test_policy_defaults(self):
        actions = ET.parse(ROOT / 'package/usr/share/polkit-1/actions/es.aiodebian.gui.policy')
        for action in actions.findall('action'):
            with self.subTest(action=action.attrib['id']):
                expected = 'yes' if action.attrib['id'] == 'es.aiodebian.gui.reloj' else 'auth_admin'
                self.assertEqual(action.findtext('defaults/allow_active'), expected)
                self.assertEqual(action.findtext('defaults/allow_any'), 'no')
                self.assertEqual(action.findtext('defaults/allow_inactive'), 'no')
                self.assertFalse(any(a.get('key') == 'org.freedesktop.policykit.exec.allow_gui'
                                     for a in action.findall('annotate')))

    def test_recognize_only_exact_rule(self):
        self.assertTrue(constants._regla_passwordless_valida(RULE, 'julio'))
        for invalid in ('/*' + RULE + '*/',
                        RULE.replace('subject.active)', 'subject.active || true)'),
                        RULE.replace('julio', 'ju lio'),
                        RULE.replace('return polkit.Result.YES', 'return polkit.Result.NO')):
            self.assertFalse(constants._regla_passwordless_valida(invalid, 'julio'))

    def mock_apt(self, directory):
        apt = MagicMock()
        apt.config.find_b.return_value = False
        apt.config.find_dir.return_value = str(directory)
        apt.config.find_file.return_value = str(directory / 'missing.list')
        version = MagicMock()
        version.file_list = [('index', 'file')]
        apt.Cache.return_value.__getitem__.return_value.version_list = [version]
        apt.SourceList.return_value.find_index.return_value.is_trusted = True
        apt.PackageRecords.return_value.lookup.return_value = True
        apt.PackageRecords.return_value.sha256_hash = DIGEST
        return apt

    def test_authentication_overrides_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            apt = self.mock_apt(directory)
            with patch.dict(sys.modules, {'apt_pkg': apt}):
                self.assertTrue(admin.trusted_archive('test-pkg', DIGEST))
                for option in ('APT::Get::AllowUnauthenticated', 'Acquire::AllowInsecureRepositories',
                               'Acquire::AllowWeakRepositories',
                               'Acquire::AllowDowngradeToInsecureRepositories'):
                    apt.config.find_b.side_effect = lambda name, default: name == option
                    self.assertFalse(admin.trusted_archive('test-pkg', DIGEST))
                apt.config.find_b.side_effect = None
                for field in ('Trusted', 'Allow-Insecure', 'Allow-Weak', 'Allow-Downgrade-To-Insecure'):
                    source = directory / 'custom.sources'
                    source.write_text(f'Types: deb\n{field}: yes\n')
                    self.assertFalse(admin.trusted_archive('test-pkg', DIGEST))
                    source.unlink()
                source = directory / 'custom.list'
                source.write_text('deb [allow-insecure=yes] https://example.org/debian stable main\n')
                self.assertFalse(admin.trusted_archive('test-pkg', DIGEST))
                source.write_text('# trusted=yes\n')
                self.assertTrue(admin.trusted_archive('test-pkg', DIGEST))

    def test_admin_requires_arguments(self):
        with patch.object(admin.os, 'geteuid', return_value=0):
            with self.assertRaises(ValueError):
                admin.main([])


if __name__ == '__main__':
    unittest.main()
