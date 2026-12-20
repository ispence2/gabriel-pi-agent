#!/usr/bin/env bash
# Google Drive -> BlackPi2 sync for Gabriel (v2.3: Isaac's whole Drive, not just Lore Bibles).
# Pulls everything under gdrive: into /mnt/usbdata/files/GoogleDrive (visible in Files -> USB Files -> GoogleDrive),
# then asks Gabriel to re-index its knowledge base so Auto-RAG and kb_search can use the files.
# One-time setup:  ~/.local/bin/rclone config   (create a remote named "gdrive", type "drive", scope "drive.readonly")
# Optional config: ~/.config/gabriel/lore-sync.env
#   DRIVE_SRC (default gdrive:)   DRIVE_DEST (default /mnt/usbdata/files/GoogleDrive)
#   DRIVE_EXPORT_FORMATS (default docx,csv,pdf)   DRIVE_MAX_SIZE (default 50M)
# Usage: sync_lore_rclone.sh [--dry-run]
set -uo pipefail
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
CONF="$HOME/.config/gabriel/lore-sync.env"
[ -f "$CONF" ] && . "$CONF"
DRIVE_SRC="${DRIVE_SRC:-gdrive:}"                                  # whole Drive by default (v2.3)
DRIVE_DEST="${DRIVE_DEST:-/mnt/usbdata/files/GoogleDrive}"
DRIVE_EXPORT_FORMATS="${DRIVE_EXPORT_FORMATS:-docx,csv,pdf}"       # Docs->.docx, Sheets->.csv, Slides/Drawings->.pdf (all indexable)
DRIVE_MAX_SIZE="${DRIVE_MAX_SIZE:-50M}"                            # skip huge videos/archives; docs, PDFs, notes sync
GABRIEL="${GABRIEL_URL:-http://127.0.0.1:8888}"
DRY=""
[ "${1:-}" = "--dry-run" ] && DRY="--dry-run"
log(){ echo "[$(date '+%F %T')] $*"; }

mkdir -p "$DRIVE_DEST" 2>/dev/null || true

if ! command -v rclone >/dev/null 2>&1; then
  echo "rclone is not installed - put the ARM64 binary at ~/.local/bin/rclone (see https://rclone.org/install/)."
  exit 0
fi
REMOTE="${DRIVE_SRC%%:*}"
if ! rclone listremotes 2>/dev/null | grep -qx "${REMOTE}:"; then
  echo "Google Drive sync not set up yet: run '~/.local/bin/rclone config' once on BlackPi2 to add a Google Drive remote named '${REMOTE}' (type drive, read-only scope), then re-run this script."
  exit 0
fi

exec 9>/tmp/gabriel-lore-sync.lock
flock -n 9 || { log "another Drive sync is already running - skipped"; exit 0; }
log "syncing '$DRIVE_SRC' -> '$DRIVE_DEST' ${DRY:+(dry run)}"
# copy (not sync): never deletes anything already on the Pi
if ! rclone copy "$DRIVE_SRC" "$DRIVE_DEST" $DRY --update --drive-export-formats "$DRIVE_EXPORT_FORMATS" \
      --max-size "$DRIVE_MAX_SIZE" \
      --exclude ".DS_Store" --exclude "Thumbs.db" --exclude "desktop.ini" --exclude ".*" --exclude ".*/**" \
      --exclude "Previous USB contents*/**" --exclude "*.tmp" \
      --transfers 2 --checkers 4 --stats-one-line -v 2>&1 | tail -n 5; then
  log "rclone copy failed"; exit 1
fi
if [ -n "$DRY" ]; then log "dry run done - knowledge base not re-indexed"; exit 0; fi
OUT=$(curl -fsS -m 600 -X POST "$GABRIEL/api/knowledge/index") || { log "Gabriel re-index failed (is gabriel.service up?)"; exit 1; }
log "re-index: $(echo "$OUT" | python3 -c 'import sys,json;d=json.load(sys.stdin);print("indexed %s, updated %s, unchanged %s, removed %s, total %s docs" % (d["indexed"], d["updated"], d["unchanged"], d.get("removed", 0), d["kb"]["total"]))')"
