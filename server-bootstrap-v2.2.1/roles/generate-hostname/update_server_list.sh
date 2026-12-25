#!/usr/bin/env bash
set -euo pipefail

FILE_PATH="${SERVER_PREPARATION_FILE:?Missing SERVER_PREPARATION_FILE}"
# Keep the lock in Git metadata for a checkout, not in the tracked working tree.
if GIT_META=$(git -C "$(dirname "$FILE_PATH")" rev-parse --absolute-git-dir 2>/dev/null); then
    LOCK_FILE="$GIT_META/server-preparation.lock"
else
    LOCK_FILE="${FILE_PATH}.lock"
fi

# Input parameters
NEW_IP="${1:-}"
OWNER="${2:-}"
DESCRIPTION="${3:-}"

if [[ -z "$NEW_IP" || -z "$OWNER" || -z "$DESCRIPTION" ]]; then
    echo "ERROR: Missing required arguments" >&2
    exit 1
fi

if [[ "$NEW_IP$OWNER$DESCRIPTION" == *$'\n'* || "$NEW_IP$OWNER$DESCRIPTION" == *$'\r'* || "$NEW_IP$OWNER$DESCRIPTION" == *'|'* ]]; then
    echo "ERROR: Invalid record delimiter" >&2
    exit 1
fi

if [[ ! -f "$FILE_PATH" ]]; then
    echo "ERROR: File not found: $FILE_PATH" >&2
    exit 1
fi

# Prevent concurrent AWX jobs from generating same hostname
exec 200>"$LOCK_FILE"

flock -x -w 60 200 || {
    echo "ERROR: Could not acquire file lock" >&2
    exit 1
}

# Reuse a unique existing IP-to-hostname allocation. Reject ambiguity.
if awk -F'|' -v ip="$NEW_IP" 'function trim(v){gsub(/^[[:space:]]+|[[:space:]]+$/, "", v);return v} trim($3)==ip && trim($2)!~/^plva[0-9]+$/ {bad=1} END{exit !bad}' "$FILE_PATH"; then
    echo "ERROR: Existing IP has malformed hostname record" >&2
    exit 1
fi
MATCHES=$(awk -F'|' -v ip="$NEW_IP" 'function trim(v){gsub(/^[[:space:]]+|[[:space:]]+$/, "", v);return v} trim($3)==ip {print trim($2)}' "$FILE_PATH" | sort -u)
if [[ -n "$MATCHES" ]]; then
    if [[ ! "$MATCHES" =~ ^plva[0-9]+$ ]]; then
        echo "ERROR: Existing IP has invalid or multiple hostnames" >&2
        exit 1
    fi
    if awk -F'|' -v ip="$NEW_IP" -v host="$MATCHES" 'function trim(v){gsub(/^[[:space:]]+|[[:space:]]+$/, "", v);return v} trim($2)==host && trim($3)!=ip {found=1} END{exit !found}' "$FILE_PATH"; then
        echo "ERROR: Existing hostname also belongs to another IP" >&2
        exit 1
    fi
    printf 'inventory_hostname=%s\nallocation_status=REUSED\n' "$MATCHES"
    exit 0
fi

# Read only the last line
LAST_LINE=$(tail -n 1 "$FILE_PATH")

LAST_ID=$(echo "$LAST_LINE" | cut -d'|' -f1 | tr -d '[:space:]')
LAST_HOST=$(echo "$LAST_LINE" | cut -d'|' -f2 | tr -d '[:space:]')

# Validate last record
if [[ ! "$LAST_ID" =~ ^[0-9]+$ ]]; then
    echo "ERROR: Invalid ID in last line: $LAST_ID" >&2
    exit 1
fi

if [[ ! "$LAST_HOST" =~ ^plva[0-9]+$ ]]; then
    echo "ERROR: Invalid hostname in last line: $LAST_HOST" >&2
    exit 1
fi

# Generate next ID
ID_LENGTH=${#LAST_ID}
NEW_ID=$(printf "%0${ID_LENGTH}d" "$((10#$LAST_ID + 1))")

# Generate next hostname
LAST_NUMBER="${LAST_HOST#plva}"
NEW_NUMBER=$((10#$LAST_NUMBER + 1))
NEW_HOSTNAME="plva${NEW_NUMBER}"
if awk -F'|' -v host="$NEW_HOSTNAME" 'function trim(v){gsub(/^[[:space:]]+|[[:space:]]+$/, "", v);return v} trim($2)==host {found=1} END{exit !found}' "$FILE_PATH"; then
    echo "ERROR: Next hostname already allocated; review registry" >&2
    exit 1
fi

# Check whether file ends with newline
# tail -c 1 returns the last byte of the file
LAST_CHAR_HEX=$(tail -c 1 "$FILE_PATH" | od -An -tx1 | tr -d '[:space:]')

# Add missing newline before appending new record
if [[ "$LAST_CHAR_HEX" != "0a" ]]; then
    printf '\n' >> "$FILE_PATH"
fi

# Append new record
printf '%s | %s | %s | %s | %s\n' \
    "$NEW_ID" \
    "$NEW_HOSTNAME" \
    "$NEW_IP" \
    "$OWNER" \
    "$DESCRIPTION" >> "$FILE_PATH"

# Output for AWX
printf 'inventory_hostname=%s\nallocation_status=CREATED\n' "$NEW_HOSTNAME"
