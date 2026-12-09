#!/usr/bin/env bash
# Refuse to test against anything but trove-staging and the staging resolver.
#   require_staging.sh                   one account: TROVE_TEST_EMAIL, TROVE_TEST_PASSWORD
#   require_staging.sh --no-account      the URLs only (build jobs)
#   require_staging.sh --pool "4 5 6"    the accounts TROVE_TEST_EMAIL_<n> / TROVE_TEST_PASSWORD_<n> for each n:
#                                        all set, all different, and each signs in to trove-staging
# Prints names and counts, never a value.
set -euo pipefail
mode="${1:-}"
for n in SUPABASE_URL SUPABASE_ANON_KEY RESOLVER_BASE_URL; do
  [ -n "${!n:-}" ] || { echo "Missing $n in trove-device-tests"; exit 1; }
done
case "$SUPABASE_URL" in
  https://kcmldknrfijrhacnqwjx.supabase.co|https://kcmldknrfijrhacnqwjx.supabase.co/) ;;
  *) echo "SUPABASE_URL is not trove-staging; refusing to run tests."; exit 1 ;;
esac
case "$RESOLVER_BASE_URL" in
  https://trove-video-resolver-staging.up.railway.app|https://trove-video-resolver-staging.up.railway.app/) ;;
  *) echo "RESOLVER_BASE_URL is not the staging resolver; refusing to run tests."; exit 1 ;;
esac
case "$mode" in
  --no-account) ;;
  --pool)
    seen=""
    for i in ${2:?--pool needs the account numbers}; do
      [[ "$i" =~ ^[1-6]$ ]] || { echo "Account number $i is not 1-6"; exit 1; }
      e="TROVE_TEST_EMAIL_$i"; p="TROVE_TEST_PASSWORD_$i"
      [ -n "${!e:-}" ] || { echo "Missing $e in trove-device-tests"; exit 1; }
      [ -n "${!p:-}" ] || { echo "Missing $p in trove-device-tests"; exit 1; }
      case " $seen " in *" ${!e} "*) echo "$e is the same account as another in the pool"; exit 1 ;; esac
      seen="$seen ${!e}"
      EMAIL_VAR="$e" PASSWORD_VAR="$p" python3 -I - <<'PY' || { echo "Account $i cannot sign in to trove-staging."; exit 1; }
import json, os, urllib.request
base = os.environ["SUPABASE_URL"].rstrip("/")
body = json.dumps({"email": os.environ[os.environ["EMAIL_VAR"]], "password": os.environ[os.environ["PASSWORD_VAR"]]}).encode()
req = urllib.request.Request(base + "/auth/v1/token?grant_type=password", data=body, method="POST",
                             headers={"apikey": os.environ["SUPABASE_ANON_KEY"], "Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=30).close()
PY
    done
    echo "Backend: trove-staging and the staging resolver; accounts ${2} are set, different and sign in." ;;
  "")
    for n in TROVE_TEST_EMAIL TROVE_TEST_PASSWORD; do
      [ -n "${!n:-}" ] || { echo "Missing $n in trove-device-tests"; exit 1; }
    done ;;
  *) echo "require_staging.sh: unknown option"; exit 2 ;;
esac
echo "Backend: trove-staging and the staging resolver."
