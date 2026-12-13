"""Show unfinished tasks for one scope and today's note location."""
import argparse
from datetime import date
import json
from pathlib import Path
import sqlite3

from initialize import destination
from tasks import list_tasks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, default=Path.home() / '.personal-system')
    parser.add_argument('--scope', default='personal')
    args = parser.parse_args()
    try:
        home = destination(args.home)
        profile = json.loads((home / 'profile.json').read_text(encoding='utf-8'))
        path = home / 'tasks.sqlite3'
        if path.is_symlink():
            raise ValueError('Unexpected database link')
        db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        try:
            items = list_tasks(db, scope=args.scope, unfinished=True)
        finally:
            db.close()
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f'Check profile and task setup. {exc}\n')
    day = date.today().isoformat()
    print(f"{day} · {profile['name']} · {args.scope}")
    if profile.get('goal') and args.scope == 'personal':
        print('Goal:', profile['goal'])
    if not items:
        print('No unfinished tasks in this scope.')
    for item in items:
        print(f"[{item['state']}] {item['title']} — {item['next_action']}")
    if args.scope == 'personal':
        print('Daily note path:', home / 'vault' / '01_daily' / (day + '.md'))


if __name__ == '__main__':
    main()
