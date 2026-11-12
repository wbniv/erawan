# Erawan development

Erawan is an unreleased Python CLI for visual backups, directory comparison, and reviewed consolidation.

- Prefer clean implementations without legacy compatibility unless there is a concrete need.
- Run `python3 -m pytest -q tests` and CLI help smoke checks after changes.
- Live backend tests require explicit opt-in. Never run them against real user data.
- Keep credentials, local job state, setup logs, and home-workspace history out of Git.
- The distributed CLI does not require Task.
- Record AI-assisted contributions with verified tool version, model, and reasoning effort in commit metadata.
