# Quick Start

The tool has two main workflows: back up one source to a dedicated destination, or compare selected directories and consolidate them into one KEEP location. Start with the workflow you need. Both leave source files in place by default. A third, read-only route finds identical files anywhere under the directories you name; see [Find duplicate files](#find-duplicate-files).

## Before you start

Use Linux with Python 3.10 or newer and the `erawan` command on `PATH`. Rclone destinations need `rclone`; an `ssh://` destination needs local `rsync`, `ssh`, `ssh-keyscan`, and `ssh-keygen`, plus `rsync` on the Linux peer. Set `TOOL` to the installed command before using the examples:

```sh
TOOL=erawan
```

For a backup, prepare a writable mounted drive, a configured rclone destination, or a Linux SSH peer. Give each backup its own destination directory or remote prefix. See the [README requirements](../README.md#requirements) and the [user guide](user-guide.md) for setup details, including R2, S3, SFTP, Docker, and [SSH rsync](user-guide.md#rsync-over-ssh).

These screen captures come from the running program against small disposable local directories. Your paths, counts, and destination choices will differ.

![The running wizard offers backup first and directory comparison second.](images/quick-start/wizard-choice.png)

## Back up one source

1. Run `"$TOOL" wizard` and choose **Back up one source**. Select the source and a dedicated destination. The wizard checks the choices and prints a read-only `backup plan` command and a separate `backup run` command. It does not start a backup.
2. Run the printed `backup plan` command. Review the selected paths, verification mode, and any proposed destination deletions. Then run the printed `backup run` command when the plan is right.
3. In another terminal, run `"$TOOL" backup watch` to see live progress. After completion, use `"$TOOL" backup status --job JOB` with the job name printed by the wizard or runner.

The read-only backup plan shows the chosen source and destination, selected files, verification mode, and any proposed deletions. This capture used two tiny example files.

![Actual backup plan output for a disposable local source and destination.](images/quick-start/backup-plan.png)

Every run performs a small destination restore probe before copying or pruning. If it pauses because an attribute could not be preserved or verified, inspect `"$TOOL" backup fidelity --job JOB` before deciding whether to rerun with a one-run override. Source deletion is off unless you explicitly request it. See the user guide for [fidelity results](user-guide.md#filesystem-fidelity-preflight), [exclusions while copying](user-guide.md#edit-exclusions-while-copying), [catalog revisions](user-guide.md#catalog-revisions), and [restoring files](user-guide.md#completion-and-restore).

## Compare and consolidate directories

Choose at least two directories. The examples below use one KEEP directory and two FROM directories; replace the paths with your own. Comparison and the default consolidation command are read-only.

```sh
"$TOOL" directories compare /data/photos /mnt/disk-a/photos /mnt/disk-b/photos
"$TOOL" directories consolidate --keep /data/photos --from /mnt/disk-a/photos --from /mnt/disk-b/photos
```

Review the KEEP/FROM plan and resolve any conflicts you want to keep under a fresh path. The read-only result looks like this for two disposable FROM directories:

![Actual read-only consolidation plan with two FROM directories.](images/quick-start/consolidation-plan.png)

When ready, add `--apply` to copy missing entries and verify retained content:

```sh
"$TOOL" directories consolidate --keep /data/photos --from /mnt/disk-a/photos --from /mnt/disk-b/photos --apply
```

Apply prints a **Run ID** and **Journal** path, even if some entries are blocked. Source removal remains off. Request it separately with `--delete-sources-after-verify` only after reviewing the plan and removal rules in the [user guide](user-guide.md#compare-and-consolidate-selected-directories).

Use the printed journal path to generate either outcome format. Replace the example value below with the actual `Journal:` path from apply:

```sh
JOURNAL='/path/printed/by/apply/journal.json'
"$TOOL" directories report --journal "$JOURNAL" --format html
"$TOOL" directories report --journal "$JOURNAL" --format json
```

Each command prints the new report file's path. **Complete** means the selected apply attempt finished without blockers; **partial** lists blockers, and **interrupted** means there is no recorded finish. The report describes what was verified at apply time, not the current state of KEEP. `--run ID` selects an earlier attempt from the same journal. The `--json FILE` option on `directories consolidate` exports its **plan**, while `directories report --format json` exports the **observed outcome**. See the [full directory workflow](user-guide.md#compare-and-consolidate-selected-directories) for conflict resolution, backend limits, and recovery.

![Actual HTML outcome report for the disposable two-source consolidation.](images/quick-start/consolidation-report.png)

## Find duplicate files

To see which files exist more than once anywhere under a directory, name one or more roots. The scan reads only files that still match after size and sample checks, proves every reported group with a complete SHA-256 read, and changes nothing.

```sh
"$TOOL" directories duplicates ~ --text --limit 20
"$TOOL" directories duplicates ~ --json /tmp/home-duplicates.json
```

Without `--text`, the command opens an interactive review with a map of reclaimable bytes by directory; `k` changes a group's kept copy, `w` writes the reviewed JSON, and `c` prints a consolidation command. Files under 1 MiB are ignored unless you pass a smaller `--min-size`, such as `64K`. The report ends with the pair of sibling directories that share the most verified bytes and the `directories consolidate` command that would review them. See [Find duplicate files](user-guide.md#find-duplicate-files) for the keeper policy and the JSON fields.

To reclaim the space, mark groups in the review: `L` marks every `store` group (git objects, Terraform providers, package caches) for link, and `a` cycles the selected group through link, delete and none (unavailable actions are skipped). Write the report with `w`, then preview and apply it:

```sh
"$TOOL" directories duplicates --apply /tmp/dups.json --dry-run
"$TOOL" directories duplicates --apply /tmp/dups.json
```

Each copy marked for link becomes a hard link to its kept copy; copies marked for delete are removed. Both actions recheck identity and complete SHA-256. Deletion refuses Git object stores, tracked files, container storage and copies with hard links outside the group. The keeper is preserved. Linked files are read-only, so a plain `cp` onto one fails instead of changing every copy. The summary prints the run ID and the `--undo JOURNAL --run RUN_ID` command that makes them separate files again. See [Link reviewed copies](user-guide.md#link-reviewed-copies).
