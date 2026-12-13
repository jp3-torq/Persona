# Persona
A system that works with you

## V1

A local command-line starter for keeping a profile, notes and commitments. Use Python 3.9 or newer with SQLite. No third-party dependencies or account required. Run these commands from the extracted folder in a macOS or Linux terminal.

## First run

```sh
python3 initialize.py
python3 tasks.py init
python3 today.py
```

Enter a name. Role, goal and working preferences are optional. Repeat setup preserves your saved profile. Your profile, vault folders and task database live in `~/.personal-system`. Back up that folder separately. The files are unencrypted. Avoid secrets and sensitive material in shell history. Use separate OS accounts for different people. Scope filters organize tasks and provide no access control.

## Try a commitment

```sh
python3 tasks.py add --request-id garden-1 --title "Plant herbs" \
  --objective "Start a kitchen garden" --scope personal \
  --source manual --next-action "Choose two herbs"
python3 today.py
python3 tasks.py list --unfinished --scope personal
```

Use a new request ID for each distinct task. Copy the task ID and current version from the listing to record completion. Replace the sample values with your actual result and evidence.

```sh
python3 tasks.py update TASK_ID --expected-version 1 --state done \
  --result "Planted herbs" --evidence "Basil and mint in window pots"
python3 tasks.py events --scope personal
```

The daily view reads one scope and suggests a note path. Create the Markdown note yourself if useful. No background jobs run. To use a separate data folder, pass the same absolute directory to initialize.py and today.py with --home, and use `tasks.py --db /path/to/folder/tasks.sqlite3 init` with that same --db option before each task command.

Run checks with `python3 -B -m unittest discover` from this folder.
