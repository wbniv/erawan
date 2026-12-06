# Standalone Erawan repository

On 12 November 2026, Will confirmed Erawan as the name of the visual backup, comparison, and consolidation project previously developed as Keepspan under `rclone-live-backup/`. The official logo remains undecided.

- [x] Create a fresh project-only Git history without home-repository history.
- [x] Rename the executable, manual, environment variables, default state paths, temporary names, and documentation to Erawan.
- [x] Create the standalone repository at https://github.com/wbniv/erawan (initially private).
- [x] Make the MIT-licensed repository public (2026-12-05).
- [x] Add the MIT license and a Python test workflow.
- [x] Complete local tests, push, and verify a fresh clone.
- [x] Update private home-workspace shortcuts and remove the old tracked project copy.
- [ ] Select a usable logo.

The repository contains code, tests, user documentation, manual pages, and screenshots. Historical personal-workspace plans and benchmark records remain in the home archive. Screenshots may retain the former CLI name. Credentials, setup logs, local state, editor history, and Python caches are excluded from the repository.

The home workspace uses a separate checkout rather than a Git submodule. Its Task shortcuts call the Erawan executable directly. No Task installation is needed to use this project.

This is an unreleased rename with no compatibility aliases or state migration. Existing Keepspan jobs and remote quarantine folders must be managed with the old tool; the home workspace retains its prior checkout privately for that purpose.

AI assistance for this extraction: Codex 0.167.2, model `gpt-6.1-sol`, reasoning effort `medium`, verified from session metadata.

## Validation

The initial full run collected 374 tests: 367 passed, three opt-in tests were skipped, and four assertions failed. Two refusal-message assertions also failed in the preserved original checkout. One setup-help assertion needed to follow the direct script command, and one wizard assertion assumed tests always run from the project directory.

After correcting those assertions, all three affected test files passed together: **67 tests and 14 subtests passed**. Combined with the unchanged passing coverage in the full run, all 371 enabled tests are covered successfully. CLI help, local backup and consolidation previews, local documentation links, and a fresh GitHub clone's CLI/setup tests also passed.

GitHub Actions could not start a runner because the account reported failed recent payments or an insufficient spending limit. See the [CI run](https://github.com/wbniv/erawan/actions/runs/43184136059). No billing settings were changed.
