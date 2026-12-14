"""Synthetic release checks. Never read real work or invoke live connections."""
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import release_package as package


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'source'
        self.root.mkdir()
        for name in package.FILES:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('# Synthetic reusable source\n', encoding='utf-8')

    def build(self, name='candidate.zip'):
        return Path(package.build_package(self.root, name)['path'])

    def rewrite(self, archive, replacements=None, extra=None, omit=None):
        replacements = replacements or {}
        target = archive.with_name('changed-' + archive.name)
        with zipfile.ZipFile(archive) as old, zipfile.ZipFile(target, 'w') as new:
            for entry in old.infolist():
                if entry.filename == omit:
                    continue
                new.writestr(entry, replacements.get(entry.filename, old.read(entry.filename)))
            if extra:
                new.writestr(extra[0], extra[1])
        return target

    def test_exact_allowlist_ignores_runtime_git_and_secret_files(self):
        for name in ('connections-secrets.json', 'office.sqlite3', 'profile.json', 'private.json', '.git/config', 'output/old.zip'):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('PRIVATE_SENTINEL_DO_NOT_PACKAGE')
        archive = self.build()
        manifest = package.verify_package(archive)
        self.assertEqual(set(manifest['files']), set(package.FILES))
        with zipfile.ZipFile(archive) as opened:
            self.assertEqual(set(opened.namelist()), set(package.FILES) | {package.MANIFEST})
            for name in opened.namelist():
                self.assertNotIn(b'PRIVATE_SENTINEL_DO_NOT_PACKAGE', opened.read(name))
        self.assertEqual(manifest['release_status'], 'local review candidate; not published')
        self.assertIn('Not specified', manifest['license'])

    def test_manifest_matches_bytes_and_build_is_reproducible(self):
        first, second = self.build(), self.build('candidate-two.zip')
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with zipfile.ZipFile(first) as opened:
            manifest = json.loads(opened.read(package.MANIFEST))
            for name, detail in manifest['files'].items():
                raw = opened.read(name)
                self.assertEqual(detail, dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest()))

    def test_missing_required_source_fails_before_creating_package(self):
        (self.root / 'setup_flow.py').unlink()
        with self.assertRaisesRegex(ValueError, 'missing'):
            self.build()
        self.assertFalse((self.root / 'output').exists())

    def test_symlink_source_and_output_are_rejected(self):
        target = self.root / 'persona.py'
        target.unlink(); target.symlink_to(self.root / 'tasks.py')
        with self.assertRaisesRegex(ValueError, 'symbolic'):
            self.build()
        target.unlink(); target.write_text('# Synthetic\n')
        (self.root / 'output').symlink_to(self.root.parent)
        with self.assertRaisesRegex(ValueError, 'symbolic'):
            self.build()

    def test_private_path_key_and_real_tenant_patterns_fail(self):
        private_path = '/' + 'Users' + '/' + 'private-person' + '/work'
        key = 'ghp_' + 'A' * 40
        tenant = 'https://' + 'private-business' + '.sharepoint.com/sites/Work'
        for text in (private_path, key, tenant):
            (self.root / 'README.md').write_text(text)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'review'):
                self.build()
        (self.root / 'README.md').write_text('https://example.sharepoint.com/sites/Work')
        self.build()

    def test_existing_package_and_unsafe_names_are_rejected(self):
        archive = self.build()
        original = archive.read_bytes()
        with self.assertRaises(ValueError): self.build()
        self.assertEqual(archive.read_bytes(), original)
        for name in ('../escape.zip', '/absolute.zip', 'no-extension', 'output/other.zip'):
            with self.assertRaises(ValueError): self.build(name)

    def test_tampered_missing_extra_and_traversal_entries_are_rejected(self):
        archive = self.build()
        bad = self.rewrite(archive, replacements={'persona.py': b'# Replaced\n'})
        with self.assertRaisesRegex(ValueError, 'checksum'): package.verify_package(bad)
        bad = self.rewrite(archive, omit='README.md')
        with self.assertRaisesRegex(ValueError, 'allowlist'): package.verify_package(bad)
        for name in ('office.sqlite3', '../outside', '/absolute'):
            bad = self.rewrite(archive, extra=(name, b'Private'))
            with self.assertRaisesRegex(ValueError, 'allowlist'): package.verify_package(bad)

    def test_archive_symlink_and_symlink_entry_are_rejected(self):
        archive = self.build()
        link = archive.with_name('link.zip'); link.symlink_to(archive)
        with self.assertRaises(ValueError): package.verify_package(link)
        with self.assertRaises(ValueError): package.self_test(link)
        target = archive.with_name('symlink-entry.zip')
        with zipfile.ZipFile(archive) as old, zipfile.ZipFile(target, 'w') as new:
            for entry in old.infolist():
                if entry.filename == 'persona.py':
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                new.writestr(entry, old.read(entry.filename))
        with self.assertRaisesRegex(ValueError, 'Unsupported'): package.verify_package(target)

    def test_verified_extraction_contains_only_allowlisted_regular_files(self):
        archive = self.build()
        destination = self.root.parent / 'extracted'
        package._extract_verified(archive, destination)
        names = {p.relative_to(destination).as_posix() for p in destination.rglob('*') if p.is_file()}
        self.assertEqual(names, set(package.FILES) | {package.MANIFEST})
        self.assertEqual((destination / 'persona.py').read_text(), '# Synthetic reusable source\n')
        if os.name == 'posix':
            self.assertEqual(stat.S_IMODE((destination / 'persona.py').stat().st_mode), 0o600)

    def test_clean_install_uses_isolated_home_and_full_suite(self):
        archive = self.build()
        commands = []
        homes = []
        def run(command, cwd, env):
            commands.append(command)
            homes.append(Path(env['HOME']))
            self.assertTrue((cwd / 'persona.py').is_file())
            self.assertNotEqual(cwd, self.root)
            self.assertNotIn('SECRET_FOR_TEST', env)
            self.assertNotIn('PYTHONPATH', env)
            self.assertTrue(Path(env['HOME']).is_dir())
            self.assertNotEqual(Path(env['HOME']), Path.home())
            return dict(passed=True, returncode=0, stdout='synthetic check', stderr='')
        with patch.dict(os.environ, {'SECRET_FOR_TEST': 'must-not-inherit'}), patch('release_package._run', side_effect=run):
            result = package.self_test(archive)
        self.assertTrue(result['passed'])
        self.assertEqual(len(commands), 2)
        self.assertIn('-c', commands[0])
        self.assertEqual(commands[1][-4:], ['-m', 'unittest', 'discover', '-v'])
        self.assertEqual(homes[0], homes[1])
        self.assertFalse(homes[0].exists())
        self.assertEqual(result['archive_sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_denied_loopback_test_is_failure_not_skipped_success(self):
        archive = self.build()
        results = [dict(passed=True, returncode=0, stdout='', stderr=''),
                   dict(passed=False, returncode=1, stdout='', stderr='PermissionError: local bind denied')]
        with patch('release_package._run', side_effect=results):
            result = package.self_test(archive)
        self.assertFalse(result['passed'])
        self.assertIn('bind denied', result['unit_tests']['stderr'])


if __name__ == '__main__':
    unittest.main()
