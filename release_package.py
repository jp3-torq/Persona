#!/usr/bin/env python3
"""Build and verify an explicit, reusable Persona source package. No Git writes.

This creates a local review candidate, not a licensed or published release.
Self-test uses synthetic data under a temporary HOME, never the user's workspace.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import zipfile

FILES = (
    '.gitignore', 'AGENTS.md', 'README.md',
    'initialize.py', 'tasks.py', 'today.py', 'office_store.py', 'connections.py',
    'cloud_workspace.py', 'work_engine.py', 'office_profiles.py', 'sources.py', 'operations.py',
    'test_cloud_workspace.py', 'test_work_engine.py', 'test_office_profiles.py', 'test_acceptance.py',
    'docs/OPERATIONS.md', 'install.py',
    'persona.py', 'setup_flow.py', 'dot_cloud.py', 'work_site.py', 'release_package.py',
    'assistant/SKILL.md', 'docs/ARCHITECTURE.md', 'docs/CONNECTIONS.md', 'docs/VERIFICATION.md',
    'web/site.html', 'test_initialize.py', 'test_tasks.py', 'test_connections.py',
    'test_office.py', 'test_office_integrity.py', 'test_site_server.py',
    'test_cli_workflow.py', 'test_setup_flow.py', 'test_dot_cloud.py', 'test_release_package.py',
)
MANIFEST = 'MANIFEST.json'
MAX_FILE = 2_000_000
MAX_TOTAL = 32_000_000


def _privacy_check(name, raw):
    try:
        text = raw.decode('utf-8')
    except UnicodeError:
        raise ValueError('Package source must be UTF-8 text: ' + name) from None
    # Conservative known-pattern check, not proof that all private content is absent.
    patterns = (
        r'/(?:Users|home)/[^/\s\"\'<>]+',
        r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
        r'\bgh[pousr]_[A-Za-z0-9]{25,}\b',
        r'\bsk-[A-Za-z0-9_-]{24,}\b',
    )
    if any(re.search(pattern, text) for pattern in patterns):
        raise ValueError('Possible private path or credential in ' + name + '; review it before packaging.')
    for tenant in re.findall(r'https://([a-z0-9-]+)\.sharepoint\.com', text, flags=re.I):
        if tenant.lower().removesuffix('-my') not in ('example', 'contoso', 'tenant'):
            raise ValueError('Non-example SharePoint tenant in ' + name + '; review it before packaging.')


def _source(root):
    root = Path(root).absolute()
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Choose the real Persona source directory, not a symbolic link.')
    result = {}
    for name in FILES:
        path = root
        for part in PurePosixPath(name).parts:
            path = path / part
            if path.is_symlink():
                raise ValueError('Source symbolic links are not packaged: ' + name)
        if not path.is_file():
            raise ValueError('Required package source is missing: ' + name)
        if path.stat().st_size > MAX_FILE:
            raise ValueError('Source file exceeds the supported size: ' + name)
        raw = path.read_bytes()
        _privacy_check(name, raw)
        result[name] = raw
    if sum(map(len, result.values())) > MAX_TOTAL:
        raise ValueError('Package source exceeds the supported size.')
    return root, result


def _manifest(files):
    return dict(schema='persona-source-package/v1', package='Persona', python='3.9+',
                release_status='local review candidate; not published',
                license='Not specified. Distribution terms require owner review.',
                privacy='Explicit source allowlist and known-pattern scan; human source review is still required.',
                files={name: dict(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))
                       for name, raw in sorted(files.items())})


def _zip_entry(name, raw):
    entry = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    entry.create_system = 3
    entry.external_attr = (stat.S_IFREG | 0o644) << 16
    entry.compress_type = zipfile.ZIP_DEFLATED
    return entry, raw


def build_package(source=None, name='persona-source.zip'):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.zip', name):
        raise ValueError('Choose a ZIP filename without directory components.')
    root, files = _source(source or Path(__file__).resolve().parent)
    output = root / 'output'
    if output.is_symlink():
        raise ValueError('The output directory must not be a symbolic link.')
    output.mkdir(mode=0o700, exist_ok=True)
    if not output.is_dir():
        raise ValueError('The output destination is not a directory.')
    target = output / name
    if target.exists() or target.is_symlink():
        raise ValueError('Choose a new ZIP name; existing packages are not replaced.')
    manifest = _manifest(files)
    descriptor, temporary = tempfile.mkstemp(prefix='.persona-package-', suffix='.zip', dir=output)
    os.close(descriptor)
    temporary = Path(temporary)
    try:
        with zipfile.ZipFile(temporary, 'w') as archive:
            for filename, raw in sorted(files.items()):
                archive.writestr(*_zip_entry(filename, raw))
            archive.writestr(*_zip_entry(MANIFEST, (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode('utf-8')))
        verify_package(temporary)
        # Atomic exclusive publication: never replace an existing package or follow a link.
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return dict(path=str(target), sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                files=len(files), manifest=MANIFEST, published=False, license_assumed=False,
                next='Run self-test on this exact archive before considering distribution.')


def verify_package(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Choose an existing ZIP file, not a symbolic link.')
    if path.stat().st_size > MAX_TOTAL:
        raise ValueError('ZIP exceeds the supported package size.')
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(set(names)) != len(names) or set(names) != set(FILES) | {MANIFEST}:
                raise ValueError('ZIP entries do not match the reviewed source allowlist.')
            if sum(entry.file_size for entry in entries) > MAX_TOTAL:
                raise ValueError('Extracted package exceeds the supported size.')
            for entry in entries:
                if (entry.is_dir() or entry.file_size > MAX_FILE or entry.flag_bits & 1
                        or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)):
                    raise ValueError('Unsupported ZIP entry: ' + entry.filename)
            manifest = json.loads(archive.read(MANIFEST))
            if (not isinstance(manifest, dict) or manifest.get('schema') != 'persona-source-package/v1'
                    or not isinstance(manifest.get('files'), dict) or set(manifest['files']) != set(FILES)):
                raise ValueError('Invalid source manifest.')
            for name in FILES:
                raw = archive.read(name)
                expected = manifest['files'][name]
                if (not isinstance(expected, dict) or expected.get('size') != len(raw)
                        or expected.get('sha256') != hashlib.sha256(raw).hexdigest()):
                    raise ValueError('Package checksum mismatch: ' + name)
                _privacy_check(name, raw)
    except (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError):
        raise ValueError('Invalid or damaged source package.') from None
    return manifest


def _extract_verified(path, target):
    verify_package(path)
    target.mkdir(mode=0o700)
    with zipfile.ZipFile(path) as archive:
        # Names were checked for exact allowlist membership. No extractall/path traversal.
        for name in (*FILES, MANIFEST):
            destination = target.joinpath(*PurePosixPath(name).parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(archive.read(name))


def _environment(home, temporary):
    # Do not inherit real HOME, Python paths, credentials, proxy configuration or agent settings.
    return dict(HOME=str(home), TMPDIR=str(temporary), TEMP=str(temporary), TMP=str(temporary),
                PATH=str(Path(sys.executable).parent) + os.pathsep + '/usr/bin:/bin',
                PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PYTHONUTF8='1', LC_ALL='C')


SMOKE = r'''
import json, os, subprocess, sys
from pathlib import Path
from office_store import Office, blank
from work_site import build, site_html
home = Path.home() / '.persona'
office = Office(home)
doc = blank()
doc['profile'].update(name='Example Person', office_name='Example work')
doc['jobs'] = [dict(id='role', title='Designer', organization='Example', responsibilities='Design', success='Useful work')]
doc['projects'] = [dict(id='selected', name='Website refresh', room='Work', job_id='role', status='active', outcome='Clear pages', notes='PRIVATE_NOTE_SENTINEL'), dict(id='private', name='UNSELECTED_PROJECT_SENTINEL', room='Personal', status='planned')]
saved = office.save(doc, 0)
build(office, ['selected'], [dict(name='Morgan', role='Research', url='https://example.com/morgan')])
page = site_html(office)
assert 'Website refresh' in page and 'https://example.com/morgan' in page
assert 'PRIVATE_NOTE_SENTINEL' not in page and 'UNSELECTED_PROJECT_SENTINEL' not in page

def cli(*args, stdin=None):
    result = subprocess.run([sys.executable, '-B', 'persona.py', *args], input=stdin, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)

state = cli('status')
assert state['workspace']['profile']['name'] == 'Example Person'
cli('project', 'update', '--id', 'selected', '--revision', str(saved['revision']), '--input', '-', stdin=json.dumps({'outcome':'Updated outcome'}))
assert 'Updated outcome' in site_html(Office(home))
backup = Path(os.environ['TMPDIR']) / 'example-backup.json'
cli('backup', '--output', str(backup))
restored = Path.home() / 'restored'
cli('--home', str(restored), 'restore', '--input', str(backup))
state = cli('--home', str(restored), 'status')
assert state['workspace']['projects'][0]['outcome'] == 'Updated outcome'
assert state['connections']['sharepoint']['status'] == 'not_configured'
assert (restored / 'site/index.html').is_file()
print(json.dumps({'synthetic_profile': True, 'durable_project': True, 'selected_site': True, 'private_fields_excluded': True, 'coworker_link': True, 'cli_update': True, 'backup_restore': True, 'real_accounts_used': False}))
'''


def _run(command, cwd, env):
    try:
        result = subprocess.run(command, cwd=cwd, env=env, text=True, capture_output=True, timeout=120)
        return dict(passed=result.returncode == 0, returncode=result.returncode,
                    stdout=result.stdout[-24000:], stderr=result.stderr[-24000:])
    except subprocess.TimeoutExpired:
        return dict(passed=False, returncode=None, stdout='', stderr='Clean-install command exceeded 120 seconds.')


def self_test(path):
    """Verify exact archive, run synthetic workflow, then the complete extracted suite.

    Unit tests include loopback binding. A denied local bind is a failed check,
    never silently skipped or called a successful clean install.
    """
    path = Path(path)
    verify_package(path)
    archive_bytes = path.read_bytes()
    if len(archive_bytes) > MAX_TOTAL:
        raise ValueError('ZIP exceeds the supported package size.')
    digest = hashlib.sha256(archive_bytes).hexdigest()
    with tempfile.TemporaryDirectory(prefix='persona-clean-') as folder:
        root = Path(folder).resolve()
        frozen = root / 'verified.zip'
        with frozen.open('xb') as stream:
            stream.write(archive_bytes)
        frozen.chmod(0o600)
        manifest = verify_package(frozen)
        source, home, temporary = root / 'source', root / 'user-home', root / 'temporary'
        _extract_verified(frozen, source)
        home.mkdir(mode=0o700)
        temporary.mkdir(mode=0o700)
        env = _environment(home, temporary)
        smoke = _run([sys.executable, '-B', '-c', SMOKE], source, env)
        suite = _run([sys.executable, '-B', '-m', 'unittest', 'discover', '-v'], source, env)
    return dict(passed=smoke['passed'] and suite['passed'], archive_sha256=digest,
                files=len(manifest['files']), synthetic_workflow=smoke, unit_tests=suite,
                isolated_home=True, real_accounts_used=False,
                limits='Synthetic clean install only. Live connections, license, Git publication and hosted access remain separate.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    build = actions.add_parser('build'); build.add_argument('--name', default='persona-source.zip')
    verify = actions.add_parser('verify'); verify.add_argument('archive', type=Path)
    test = actions.add_parser('self-test'); test.add_argument('archive', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == 'build':
            result = build_package(name=args.name)
        elif args.action == 'verify':
            manifest = verify_package(args.archive)
            result = dict(verified=True, files=len(manifest['files']), privacy_review='Known-pattern scan only; inspect source before distribution.')
        else:
            result = self_test(args.archive)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get('passed') is False else 0
    except (ValueError, OSError, RuntimeError) as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
