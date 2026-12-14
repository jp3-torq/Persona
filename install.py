"""Install, upgrade or roll back a verified Persona source package without touching user data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import sys
from initialize import destination, directory, private_path
import release_package as package


def install(archive,root,expected=None):
    archive=Path(archive)
    package.verify_package(archive)
    raw=archive.read_bytes()
    version=hashlib.sha256(raw).hexdigest()
    if expected and expected!=version:
        raise ValueError('Package checksum differs from expected release.')
    root=destination(root)
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    private_path(root,stat.S_ISDIR)
    if (root/'office.sqlite3').exists():
        raise ValueError('Use a separate install directory.')
    versions=root/'versions'
    directory(versions)
    current=root/'current'
    if (current.exists() and not current.is_symlink()) or (current.is_symlink() and current.resolve().parent!=versions):
        raise ValueError('Existing current entry is not a managed Persona installation.')
    target=versions/version
    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage=Path(temp)
        frozen=stage/'source.zip'
        frozen.write_bytes(raw)
        manifest=package.verify_package(frozen)
        if target.exists() or target.is_symlink():
            private_path(target,stat.S_ISDIR)
            actual={p.relative_to(target).as_posix() for p in target.rglob('*') if not p.is_dir() and not ('__pycache__' in p.parts and p.suffix=='.pyc')}
            if actual!=set(package.FILES)|{package.MANIFEST} or any(p.is_symlink() for p in target.rglob('*')):
                raise ValueError('Existing version contains unexpected files. Review it before reusing.')
            for name,info in manifest['files'].items():
                if hashlib.sha256((target/name).read_bytes()).hexdigest()!=info['sha256']:
                    raise ValueError('Installed version changed. Preserve edits before upgrading.')
        else:
            package._extract_verified(frozen,stage/'code')
            (stage/'code').rename(target)
        previous=current.resolve().name if current.is_symlink() else None
        (stage/'link').symlink_to(target,target_is_directory=True)
        os.replace(stage/'link',current)
    return dict(version=version,previous=previous,cli=str(current/'persona.py'),data_changed=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--root',type=Path,default=Path.home()/'.persona-app')
    parser.add_argument('--sha256')
    args=parser.parse_args()
    try:
        print(json.dumps(install(args.archive,args.root,args.sha256),indent=2))
    except (ValueError,OSError) as exc:
        sys.exit(str(exc))
