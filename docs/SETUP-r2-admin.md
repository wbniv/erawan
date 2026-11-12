# Set up the r2-admin remote

**Run `bash scripts/setup-r2-admin.sh`.** This page is the fallback and the reference for what that command does and why.

Erawan's normal R2 remote uses a bucket-scoped Object Read & Write token. That token cannot list buckets or edit bucket settings (Cloudflare answers `403 AccessDenied`), so checking versioning and lifecycle rules needs a second, account-wide remote, `r2-admin`. Keep it only as long as the check takes.

## 1. Mint the token (the one manual step)

1. Open [R2 API Tokens](https://dash.cloudflare.com/?to=/:account/r2/api-tokens) and choose **Create API token**.
2. Token name: `erawan-r2-admin`.
3. Permissions: **Admin Read & Write**. Leave it unrestricted; do not pick a bucket.
4. Create. The confirmation page shows three values, once only:

| Value | Use |
|---|---|
| Token value (starts `cfat_`) | Not used. The command refuses it. |
| Access Key ID | Paste at the first hidden prompt. |
| Secret Access Key (the long one) | Paste at the second hidden prompt. |

If you close the page before copying the secret, create the token again.

## 2. Configure the remote

`bash scripts/setup-r2-admin.sh` prints these steps, shows the remote it will write, and asks before writing anything:

- Skips itself when `r2-admin` already exists and can list buckets. `--force` redoes it.
- Reads the account ID from the endpoint of the existing `r2` remote (or `CLOUDFLARE_ACCOUNT_ID`).
- Reads the keys from hidden prompts, or from `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` for a re-run. Keys never appear on a command line.
- Writes the remote to the private rclone config (mode `0600`) and checks the bucket with a listing.
- Lists buckets as a last check. If that is denied, the pasted keys are bucket-scoped: create the Admin token and re-run with `--force`.

Every run is logged to `.setup-logs/` (`latest.log` points at the newest). The log holds no keys.

## 3. Revoke the token

When the versioning and lifecycle check is finished, delete the token on the same [R2 API Tokens](https://dash.cloudflare.com/?to=/:account/r2/api-tokens) page, then remove the remote with `rclone config delete r2-admin`.
