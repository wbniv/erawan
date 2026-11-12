# Standalone Erawan repository

On 12 November 2026, Will confirmed Erawan as the name of the visual backup, comparison, and consolidation project previously developed as Keepspan under `rclone-live-backup/`. The official logo remains undecided.

- [x] Create a fresh project-only Git history without home-repository history.
- [x] Rename the executable, manual, environment variables, default state paths, temporary names, and documentation to Erawan.
- [x] Create the private repository at https://github.com/wbniv/erawan.
- [x] Add the MIT license and a Python test workflow.
- [ ] Complete tests, push, and verify a fresh clone.
- [ ] Update private home-workspace shortcuts and remove the old tracked project copy.
- [ ] Select a usable logo.

The repository contains code, tests, user documentation, manual pages, and screenshots. Historical personal-workspace plans and benchmark records remain in the home archive. Screenshots may retain the former CLI name. Credentials, setup logs, local state, editor history, and Python caches are excluded from the repository.

The home workspace uses a separate checkout rather than a Git submodule. Its Task shortcuts call the Erawan executable directly. No Task installation is needed to use this project.

This is an unreleased rename with no compatibility aliases or state migration. Existing Keepspan jobs and remote quarantine folders must be managed with the old tool; the home workspace retains its prior checkout privately for that purpose.

AI assistance for this extraction: Codex 0.167.2, model `gpt-6.1-sol`, reasoning effort `medium`, verified from session metadata.
