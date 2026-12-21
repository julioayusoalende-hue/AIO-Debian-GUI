#!/usr/bin/env python3
"""APT review and Deb822 regression tests: no system changes."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'package/usr/lib/aio-debian-gui'))
from software_manager import admin, backend

INSTALL = 'Inst test-pkg (1.0 Debian:stable)\nConf test-pkg (1.0 Debian:stable)\n'
REMOVE = 'Remv test-pkg [1.0]\n'
NOOP = '0 upgraded, 0 newly installed, 0 to remove and 5 not upgraded.\n'


class AptReviewTests(unittest.TestCase):
    def test_digest_tracks_install_configuration_and_remove(self):
        self.assertNotEqual(admin.apt_plan_digest(INSTALL),
                            admin.apt_plan_digest(INSTALL.replace('1.0', '2.0')))
        self.assertNotEqual(admin.apt_plan_digest(INSTALL),
                            admin.apt_plan_digest(INSTALL.splitlines()[0]))
        self.assertNotEqual(admin.apt_plan_digest(INSTALL), admin.apt_plan_digest(REMOVE))
        for output in ('', 'Reading package lists...', 'Inst'):
            with self.assertRaises(ValueError):
                admin.apt_plan_digest(output)
        self.assertEqual(admin.apt_plan_digest(NOOP),
                         admin.apt_plan_digest('Summary:\n  Upgrading: 0, Installing: 0, Removing: 0\n'))

    def test_checked_operation(self):
        with patch.object(admin, 'apt_transaction_lock', side_effect=nullcontext), \
             patch.object(admin.subprocess, 'run', return_value=MagicMock(
                 returncode=0, stdout=INSTALL, stderr='')) as simulate, \
             patch.object(admin.subprocess, 'call', return_value=0) as execute:
            self.assertEqual(admin.checked_apt(['/usr/bin/apt-get', '-y'], 'install',
                                               ['test-pkg'], admin.apt_plan_digest(INSTALL), {}), 0)
            self.assertIn('--no-remove', simulate.call_args.args[0])
            self.assertIn('--no-remove', execute.call_args.args[0])

    def test_refuse_changed_failed_or_unexpected_removal(self):
        expected = admin.apt_plan_digest(INSTALL)
        with patch.object(admin, 'apt_transaction_lock', side_effect=nullcontext), \
             patch.object(admin.subprocess, 'call') as execute:
            for status, output in ((0, REMOVE), (0, NOOP), (1, INSTALL), (0, '')):
                with patch.object(admin.subprocess, 'run', return_value=MagicMock(
                        returncode=status, stdout=output, stderr='')):
                    with self.assertRaises(ValueError):
                        admin.checked_apt(['/usr/bin/apt-get'], 'install',
                                          ['test-pkg'], expected, {})
            execute.assert_not_called()

    def test_remove_requires_matching_plan(self):
        with patch.object(admin, 'apt_transaction_lock', side_effect=nullcontext), \
             patch.object(admin.subprocess, 'run', return_value=MagicMock(
                 returncode=0, stdout=REMOVE, stderr='')), \
             patch.object(admin.subprocess, 'call', return_value=0) as execute:
            self.assertEqual(admin.checked_apt(['/usr/bin/apt-get'], 'remove', ['test-pkg'],
                                               admin.apt_plan_digest(REMOVE), {}), 0)
            with self.assertRaises(ValueError):
                admin.checked_apt(['/usr/bin/apt-get'], 'remove', ['test-pkg'],
                                  admin.apt_plan_digest(NOOP), {})
            self.assertEqual(execute.call_count, 1)

    @unittest.skipUnless(shutil.which('dpkg-deb') and Path('/usr/bin/apt-get').is_file(),
                         'APT y dpkg-deb son necesarios para la prueba real de simulación')
    def test_real_apt_local_fixture(self):
        # Un estado APT vacío y un DEB efímero: nunca usa repositorios reales,
        # instala paquetes ni modifica las listas del sistema de pruebas.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'pkg/DEBIAN').mkdir(parents=True)
            (root / 'pkg/DEBIAN/control').write_text(
                'Package: aio-test-fixture\nVersion: 1.0\nArchitecture: all\n'
                'Maintainer: Test <test@example.invalid>\nDescription: APT simulation fixture\n')
            for path in ('one', 'two', 'lists/partial', 'cache/archives/partial', 'parts'):
                (root / path).mkdir(parents=True)
            for name in ('status', 'sources.list'):
                (root / name).touch()
            subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(root / 'pkg'),
                            str(root / 'one/package.deb')], check=True, capture_output=True)
            shutil.copyfile(root / 'one/package.deb', root / 'two/package.deb')
            outputs = []
            for name in ('one', 'two'):
                command = ['/usr/bin/apt-get', '-s',
                           '-o', f'Dir::Etc::sourcelist={root}/sources.list',
                           '-o', f'Dir::Etc::sourceparts={root}/parts',
                           '-o', f'Dir::State::status={root}/status',
                           '-o', f'Dir::State::lists={root}/lists',
                           '-o', f'Dir::Cache={root}/cache', '--no-remove', 'install',
                           '--', str(root / name / 'package.deb')]
                output = subprocess.run(command, check=True, capture_output=True,
                                        text=True, timeout=30).stdout
                self.assertIn('Inst aio-test-fixture', output)
                outputs.append(output)
            self.assertEqual(admin.apt_plan_digest(outputs[0]), admin.apt_plan_digest(outputs[1]))

    def test_deb822_continuations_and_enabled_fields(self):
        records = list(backend.source_records(
            'Types: deb\nURIs: https://deb.debian.org/debian\n'
            ' https://ftp.es.debian.org/debian\nSuites: trixie\n trixie-updates\n'
            'Components: main\nEnabled: no\n\n'
            'Types: deb\nURIs: https://example.org\nSuites: stable\n'))
        self.assertEqual(records[0]['uris'].split(), [
            'https://deb.debian.org/debian', 'https://ftp.es.debian.org/debian'])
        self.assertEqual(records[0]['suites'], 'trixie trixie-updates')
        self.assertEqual(records[0]['enabled'], 'no')
        self.assertNotIn('enabled', records[1])
        self.assertEqual(list(backend.source_records('URIs: x\nuris: y\n')), [])


if __name__ == '__main__':
    unittest.main()
