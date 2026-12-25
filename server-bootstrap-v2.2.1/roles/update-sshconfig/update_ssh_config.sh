#!/usr/bin/env bash
set -Eeuo pipefail

SERVER_DESCRIPTION="${1:?Missing description}"
TARGET_IP="${2:?Missing IP}"
SSH_USER="root"

PROJECT_ID=17
GIT_DIR="${LINUX_TEAM_GIT_DIR:?Missing LINUX_TEAM_GIT_DIR (writable Git clone)}"
FILE="$GIT_DIR/ssh-config/config"
LOCK_FILE="${LINUX_TEAM_LOCK_FILE:-/tmp/awx-linux-team-ssh-config.lock}"

AWX_API_URL="${AWX_API_URL:?Missing AWX_API_URL}"
AWX_API_TOKEN="${AWX_API_TOKEN:?Missing AWX_API_TOKEN}"

HOST_ALIAS="${SERVER_DESCRIPTION}"

# Lock the entire sync/edit/push operation
exec 200>"$LOCK_FILE"
flock -x -w 300 200 || {
    echo "ERROR: Lock timeout" >&2
    exit 1
}

api() {
    curl --fail --silent --show-error \
        --connect-timeout 10 \
        --max-time 30 \
        -H "Authorization: Bearer $AWX_API_TOKEN" \
        -H "Content-Type: application/json" \
        "$@"
}

echo "Starting AWX project sync: $PROJECT_ID"

# Trigger project sync
RESPONSE=$(api -X POST \
    "$AWX_API_URL/api/v2/projects/$PROJECT_ID/update/" \
    -d '{}')

UPDATE_ID=$(printf '%s' "$RESPONSE" |
    python3 -c '
import json,sys
data=json.load(sys.stdin)
print(data.get("id", ""))
')

if [[ ! "$UPDATE_ID" =~ ^[0-9]+$ ]]; then
    echo "ERROR: Project sync did not return update ID" >&2
    exit 1
fi

# Wait for sync completion
SYNC_STATUS=""

for ((i=0; i<120; i++)); do
    STATUS_JSON=$(api \
        "$AWX_API_URL/api/v2/project_updates/$UPDATE_ID/")

    SYNC_STATUS=$(printf '%s' "$STATUS_JSON" |
        python3 -c '
import json,sys
print(json.load(sys.stdin).get("status", "unknown"))
')

    case "$SYNC_STATUS" in
        successful)
            echo "Project sync completed"
            break
            ;;
        failed|error|canceled)
            echo "ERROR: Project sync $SYNC_STATUS" >&2
            exit 1
            ;;
    esac

    sleep 5
done

if [[ "$SYNC_STATUS" != "successful" ]]; then
    echo "ERROR: Project sync timeout" >&2
    exit 1
fi

# Check synced file
if [[ ! -f "$FILE" ]]; then
    echo "ERROR: SSH config not found: $FILE" >&2
    exit 1
fi

# Validate input to avoid corrupt SSH entries
if [[ "$SERVER_DESCRIPTION" == *$'\n'* ||
      "$SERVER_DESCRIPTION" == *$'\r'* ||
      "$TARGET_IP" == *$'\n'* ||
      "$SSH_USER" == *$'\n'* ]]; then
    echo "ERROR: Invalid input" >&2
    exit 1
fi

# Check exact SSH Host alias
if awk -v host="$HOST_ALIAS" '
    $1 == "Host" && $2 == host && NF == 2 {
        found=1
    }
    END { exit !found }
' "$FILE"; then
    echo "SSH_CONFIG_EXISTS: $HOST_ALIAS"
    exit 0
fi

# Verify that this directory supports Git operations
if ! git -C "$GIT_DIR" rev-parse \
    --is-inside-work-tree >/dev/null 2>&1; then
    echo "ERROR: AWX project directory is not a Git working tree" >&2
    echo "A separate writable Git clone is required for commit/push" >&2
    exit 1
fi

cd "$GIT_DIR"

# Require clean working tree before modifying file
if [[ -n "$(git status --porcelain)" ]]; then
    echo "ERROR: Git working tree is not clean" >&2
    exit 1
fi

# Ensure final newline
if [[ -s "$FILE" ]]; then
    LAST_BYTE=$(tail -c 1 "$FILE" |
        od -An -tx1 | tr -d '[:space:]')

    if [[ "$LAST_BYTE" != "0a" ]]; then
        printf '\n' >> "$FILE"
    fi
fi

# Append new entry
printf '\nHost %s\nHostName %s\nUser %s\nPort 22\n' \
    "$HOST_ALIAS" \
    "$TARGET_IP" \
    "$SSH_USER" >> "$FILE"

git add -- ssh-config/config

git commit -m "Add SSH config for $HOST_ALIAS"

git push

echo "SSH_CONFIG_ADDED: $HOST_ALIAS"