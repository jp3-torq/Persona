"""Set up a private local profile and an empty personal vault. Python 3.9+."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys

SECTIONS = (
    "00_system", "01_daily", "02_weekly-reviews", "03_monthly-reviews",
    "04_patterns", "05_growth-packets", "06_skill-updates", "07_archive",
)


def private_path(path, kind):
    info = path.lstat()
    if not kind(info.st_mode):
        raise ValueError(f"Unexpected file type or symbolic link at {path}")
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError(f"Expected owner-only access at {path}")


def directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    private_path(path, stat.S_ISDIR)


def prepare_vault(home):
    directory(home / "vault")
    for section in SECTIONS:
        directory(home / "vault" / section)


def destination(path):
    path = Path(path).expanduser()
    if path.is_symlink():
        raise ValueError("Choose a dedicated directory, not a symbolic link.")
    home = path.resolve()
    source = Path(__file__).resolve().parent
    # Protect the enclosing checkout as well as a standalone extracted package.
    for parent in source.parents:
        if (parent / ".git").exists():
            source = parent
            break
    if home == source or source in home.parents or home in source.parents:
        raise ValueError("Keep private data separate from the source tree.")
    return home


def initialize(home, name=None, role="", goal="", preferences=""):
    home = destination(home)
    profile = home / "profile.json"
    if home.exists():
        private_path(home, stat.S_ISDIR)
        if any(home.iterdir()):
            private_path(profile, stat.S_ISREG)
            saved = json.loads(profile.read_text(encoding="utf-8"))
            if (not isinstance(saved, dict) or saved.get("schema") != "personal-system/v1"
                    or not isinstance(saved.get("name"), str) or not saved["name"].strip()):
                raise ValueError("Unrecognized profile. Choose a new directory.")
            if name is not None and name.strip() != saved["name"]:
                raise ValueError("This directory belongs to another profile.")
            prepare_vault(home)
            return False

    if not name or not name.strip():
        raise ValueError("Enter a nonempty name.")
    data = dict(schema="personal-system/v1", name=name.strip(), role=role.strip(),
                goal=goal.strip(), preferences=preferences.strip())
    # An exclusive create also prevents concurrent runs from replacing a profile.
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_path(home, stat.S_ISDIR)
    descriptor = os.open(profile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    prepare_vault(home)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home() / ".personal-system",
                        help="Dedicated private folder (default ~/.personal-system)")
    for field in ("name", "role", "goal", "preferences"):
        parser.add_argument("--" + field)
    args = parser.parse_args()
    try:
        args.home = destination(args.home)
        if args.name is None and not (args.home / "profile.json").exists():
            print(f"Local setup in {args.home}. Answers are stored as plain text. Skip secrets.")
            args.name = input("What should I call you? ")
            args.role = args.role or input("What do you do? (optional) ")
            args.goal = args.goal or input("What are you working toward? (optional) ")
            args.preferences = args.preferences or input("How do you prefer to work? (optional) ")
        created = initialize(args.home, args.name, args.role or "", args.goal or "",
                             args.preferences or "")
    except (EOFError, ValueError, OSError) as error:
        parser.exit(1, f"Setup stopped. {error}\n")
    print("Created profile." if created else "Kept existing profile unchanged.")
    print(f"Vault ready at {args.home / 'vault'}")


if __name__ == "__main__":
    sys.exit(main())
