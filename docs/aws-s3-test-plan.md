# AWS S3 example and smoke test plan

## Goal

Show how to use an existing AWS CLI profile with Erawan, then prove that a small backup can upload, react to an exclusion added during the job, verify content, and remove only its test objects.

## Steps

- [x] Confirm that AWS CLI and rclone are installed and an existing named AWS profile authenticates. Keep credential values out of documentation and logs.
- [x] Select an existing S3 bucket with an isolated, previously unused test prefix and confirm its region and versioning state.
- [x] Create a temporary rclone S3 remote with `env_auth = true`, `provider = AWS`, the named AWS profile, and the bucket's region. Do not copy access keys into rclone's config.
- [x] Create a tiny synthetic source outside the repository, plus a temporary exclusion file and job state. Start a backup to the isolated prefix.
- [x] Confirm the initial exclusion is absent from S3. Add a second exclusion after its file uploads and confirm the runner deletes that remote object while retaining the local file.
- [x] Let the final copy and remote hash check complete. Independently download and compare the one retained test file byte for byte.
- [x] Delete only the objects under the dedicated test prefix and verify that the prefix is empty. Remove local test files and the temporary rclone config.
- [x] Add a general AWS S3 configuration example to the user guide and README, using placeholders instead of this account's names.

## Boundaries

The test uses only small generated text files. It does not modify existing S3 objects or create a bucket. The backup runner may delete objects inside its dedicated test prefix when exclusions change; that prefix must be empty before the run. The final cleanup is restricted to the same prefix. AWS may charge for the small number of S3 requests and brief storage used by the test.

## Evidence

The test used three generated text files. The initially excluded file stayed local. The other two reached S3; after a rule was added during the job, the matching remote object disappeared and the retained object remained. The runner reached `complete` after its final copy and hash check. An independent S3 download of the retained object compared byte for byte with the local source. Cleanup left zero object versions and zero delete markers under the test prefix, and the temporary local files and rclone config were removed.

The first batch exposed an rclone setup issue: without `no_check_bucket = true`, rclone attempted a `CreateBucket` request for the existing regional bucket and failed before uploading. The temporary remote was corrected with `no_check_bucket = true` and the matching `location_constraint`, then the same job succeeded. The published AWS example includes both settings.
