#!/usr/bin/env bash
set -euo pipefail

# One-time setup of the rclone remote "r2-admin" for Erawan: an
# account-wide Cloudflare R2 Admin Read & Write token, needed only to check
# bucket versioning and lifecycle rules (a bucket-scoped token cannot).
# Automates everything in docs/SETUP-r2-admin.md except minting the token in
# the Cloudflare dashboard; that one step is printed with its click path.
# Safe to re-run: a remote that already lists buckets is left alone.
#
# Usage:
#   bash scripts/setup-r2-admin.sh                   # interactive; two hidden key prompts
#   bash scripts/setup-r2-admin.sh --force           # reconfigure even if r2-admin already works
#   bash scripts/setup-r2-admin.sh --yes             # skip the confirm gate (keys still prompted)
#   bash scripts/setup-r2-admin.sh --bucket NAME     # bucket used for the access check
#   bash scripts/setup-r2-admin.sh --remote NAME     # rclone remote to write (default: r2-admin)
#
# Env var overrides (skip the matching prompt or flag; useful for re-runs):
#   R2_BUCKET                           bucket for the access check (or --bucket)
#   R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY
#   CLOUDFLARE_ACCOUNT_ID               default: read from the endpoint of the
#                                       existing "r2" remote, else prompted
#   RCLONE_CONFIG                       nondefault rclone config file
#   SETUP_LOG_DIR                       default: .setup-logs next to this script's repo
#
# See docs/SETUP-r2-admin.md for the narrative version of each step.

usage() {
  awk '
    /^[^#]/ && started { exit }
    /^#( |$)/ {
      started = 1
      sub(/^# ?/, "")
      print
    }
  ' "$0"
  exit 0
}

case "${1:-}" in
  -h|--help) usage ;;
esac

FORCE=0
AUTO_YES=0
BUCKET="${R2_BUCKET:-}"
REMOTE="r2-admin"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --force) FORCE=1 ;;
    --yes) AUTO_YES=1 ;;
    --bucket) BUCKET="${2:?--bucket needs a value}"; shift ;;
    --bucket=*) BUCKET="${1#*=}" ;;
    --remote) REMOTE="${2:?--remote needs a value}"; shift ;;
    --remote=*) REMOTE="${1#*=}" ;;
    *) echo "unknown argument: $1 (see -h)" >&2; exit 2 ;;
  esac
  shift
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"
umask 077

# Capture a persistent log of every run, so a failure never needs a pasted
# terminal. Nothing sensitive reaches it: the keys are read by hidden
# prompts (or the environment) inside erawan and are never printed.
LOG_DIR="${SETUP_LOG_DIR:-$ROOT_DIR/.setup-logs}"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/setup-r2-admin-$(date -u +%Y%m%dT%H%M%SZ).log"
exec > >(tee "$LOG_FILE") 2>&1
ln -sf "$(basename "$LOG_FILE")" "$LOG_DIR/latest.log"
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) setup-r2-admin: logging this run to $LOG_FILE"

log() { printf '\033[1;36m▸\033[0m %s\n' "$1"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$1" >&2; }
die()  { printf '\033[1;31m✗ %s\033[0m\n' "$1" >&2; exit 1; }

need() { command -v "$1" >/dev/null 2>&1 || die "missing required tool: $1"; }
need rclone
need python3

confirm() {
  local prompt="$1"
  [[ "$AUTO_YES" == 1 ]] && { ok "auto-confirmed (--yes): $prompt"; return 0; }
  local reply; read -r -p "$prompt [y/N] " reply
  [[ "$reply" == "y" || "$reply" == "Y" ]]
}

# ListBuckets is allowed for an Admin token and denied (403) for a
# bucket-scoped one, so a successful listing proves the remote is account-wide.
remote_is_admin() {
  rclone listremotes | grep -qx "$REMOTE:" \
    && rclone lsd "$REMOTE:" --contimeout 15s --timeout 30s >/dev/null 2>&1
}

# The account ID is the 32-hex host label of any existing R2 endpoint.
account_id() {
  if [[ -n "${CLOUDFLARE_ACCOUNT_ID:-}" ]]; then
    printf '%s' "$CLOUDFLARE_ACCOUNT_ID"
    return
  fi
  rclone config show r2 2>/dev/null \
    | sed -n 's#^endpoint = https://\([0-9a-f]\{32\}\)\..*#\1#p' | head -n1 || true
}

phase_remote() {
  log "Phase 1: rclone remote $REMOTE (account-wide R2 Admin Read & Write token)"
  if [[ "$FORCE" != 1 ]] && remote_is_admin; then
    ok "$REMOTE already configured and lists buckets — skipping."
    return
  fi
  [[ -n "$BUCKET" ]] || die "bucket required: pass --bucket NAME or set R2_BUCKET"

  local account; account="$(account_id)"
  echo ""
  echo "  This will write the rclone remote:"
  echo "    remote:   $REMOTE  (type s3, provider Cloudflare)"
  echo "    account:  ${account:-(you will be asked)}"
  echo "    bucket:   $BUCKET  (checked with a listing)"
  echo "    config:   ${RCLONE_CONFIG:-$HOME/.config/rclone/rclone.conf}  (mode 600)"
  echo ""
  confirm "Configure $REMOTE now?" || die "Aborted — nothing changed."

  # erawan prints the numbered token steps, then reads the two keys with
  # hidden prompts (or R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY).
  local args=(--bucket "$BUCKET" --remote "$REMOTE" --admin)
  [[ -z "$account" ]] || args+=(--account-id "$account")
  "$ROOT_DIR/bin/erawan" r2 configure "${args[@]}"

  if remote_is_admin; then
    ok "$REMOTE can list buckets — the token is account-wide."
  else
    die "$REMOTE saved, but listing buckets was denied. The pasted keys look bucket-scoped; create an Admin Read & Write token and re-run with --force."
  fi
}

main() {
  phase_remote
  ok "Setup complete."
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) setup-r2-admin: done"
}
main
