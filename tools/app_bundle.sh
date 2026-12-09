#!/usr/bin/env bash
# Pass the built app from the build job to the shard jobs of device-tests.yml.
#   app_bundle.sh seal <app file or folder> <encrypted file>
#   app_bundle.sh open <encrypted file> <folder to unpack into>
# This repository is public, so its artifacts are readable by any GitHub user, and the app is built from the
# private source against staging: it is encrypted first. The key is an HMAC of this run's id under a secret
# every job of the run already holds (BUNDLE_SECRET, the trove-kitchen-ci app key); nothing is printed.
# The run id, not the attempt, so "re-run failed jobs" still opens the build's artifact.
set -euo pipefail
mode="${1:-}"; src="${2:-}"; dest="${3:-}"
[ -n "$src" ] && [ -n "$dest" ] || { sed -n 2,4p "$0"; exit 2; }
: "${BUNDLE_SECRET:?BUNDLE_SECRET is not set}" "${GITHUB_RUN_ID:?GITHUB_RUN_ID is not set}"
BUNDLE_KEY="$(python3 -I -c 'import hashlib, hmac, os
print(hmac.new(os.environ["BUNDLE_SECRET"].encode(), ("trove-device-tests-app:" + os.environ["GITHUB_RUN_ID"]).encode(), hashlib.sha256).hexdigest())')"
export BUNDLE_KEY
# Homebrew's OpenSSL 3 when the runner has it (macOS ships LibreSSL), else the first on the PATH.
ossl="$(command -v /opt/homebrew/opt/openssl@3/bin/openssl || command -v openssl)"
enc=("$ossl" enc -aes-256-cbc -pbkdf2 -iter 10000 -md sha256 -pass env:BUNDLE_KEY)
case "$mode" in
  seal) tar -C "$(dirname "$src")" -cf - "$(basename "$src")" | gzip -1 | "${enc[@]}" -salt -out "$dest" ;;
  open) mkdir -p "$dest"; "${enc[@]}" -d -in "$src" | gzip -d | tar -C "$dest" -xf - ;;
  *) echo "app_bundle.sh: seal or open"; exit 2 ;;
esac
