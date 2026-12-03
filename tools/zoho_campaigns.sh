#!/usr/bin/env bash
# Zoho Campaigns (US data center) helper for .github/workflows/zoho-campaigns.yml.
# Usage: tools/zoho_campaigns.sh lists|draft|test|send
# Reads its inputs from environment variables set by the workflow. Never prints
# the access token, contact lists, or the campaign's HTML; the log is public.
set -euo pipefail

ACCOUNTS=https://accounts.zoho.com/oauth/v2/token
API=https://campaigns.zoho.com/api/v1.1
task="${1:?task}"

fail() { echo "::error::$*"; exit 1; }

for v in ZOHO_CLIENT_ID ZOHO_CLIENT_SECRET ZOHO_REFRESH_TOKEN; do
  [ -n "${!v:-}" ] || fail "Missing secret TROVE_ZOHO_CAMPAIGNS_${v#ZOHO_} (repository secret; the local lane adds it)."
done

# --- access token (masked before it is held anywhere) ---
resp="$(curl -sS -X POST "$ACCOUNTS" \
  --data-urlencode grant_type=refresh_token \
  --data-urlencode "client_id=$ZOHO_CLIENT_ID" \
  --data-urlencode "client_secret=$ZOHO_CLIENT_SECRET" \
  --data-urlencode "refresh_token=$ZOHO_REFRESH_TOKEN")" || fail "Could not reach accounts.zoho.com."
ACCESS="$(jq -r '.access_token // empty' <<<"$resp")"
if [ -z "$ACCESS" ]; then
  fail "Zoho refused the refresh token: $(jq -r '.error // "no error given"' <<<"$resp" | cut -c1-100). Check the three secrets and that they are for the US data center."
fi
echo "::add-mask::$ACCESS"
unset resp

# api METHOD ENDPOINT [curl args...]  -> prints the JSON body; fails on HTTP or Zoho error
api() {
  local method="$1" ep="$2"; shift 2
  local out
  out="$(curl -sS -X "$method" -H "Authorization: Zoho-oauthtoken $ACCESS" "$API/$ep" "$@")" \
    || fail "Request to $ep failed."
  jq -e . >/dev/null 2>&1 <<<"$out" || fail "$ep did not return JSON."
  local code status
  code="$(jq -r '.code // empty' <<<"$out")"
  status="$(jq -r '.status // empty' <<<"$out")"
  # Success is code 0 or 200 or status "success"; anything else is an error.
  case "$code:$status" in
    0:*|200:*|*:success|"":"") ;;
    *) fail "$ep returned code ${code:-?}: $(jq -r '.message // .status // "no message"' <<<"$out" | cut -c1-300)" ;;
  esac
  printf '%s' "$out"
}

need() { [ -n "${!1:-}" ] || fail "Input $2 is required for task $task."; }
valid_key() { [[ "$1" =~ ^[A-Za-z0-9]{6,80}$ ]] || fail "$2 doesn't look like a Zoho key."; }
valid_email() { [[ "$1" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || fail "$2 is not a single email address."; }

# Serves the one HTML file from the checked-out trove-app source on a short-lived
# public URL, because Zoho only accepts campaign content as a URL it fetches itself.
# Sets CONTENT_URL. Stops in cleanup.
serve_content() {
  if [ -n "${CONTENT_URL_INPUT:-}" ]; then
    [[ "$CONTENT_URL_INPUT" =~ ^https:// ]] || fail "content_url must be https."
    CONTENT_URL="$CONTENT_URL_INPUT"; return
  fi
  need SOURCE_DIR "path (or content_url)"
  need HTML_PATH path
  [[ "$HTML_PATH" =~ ^[A-Za-z0-9._/-]+\.html?$ && "$HTML_PATH" != *..* && "$HTML_PATH" != /* ]] \
    || fail "path must be a relative .html file in trove-app."
  [ -f "$SOURCE_DIR/$HTML_PATH" ] || fail "$HTML_PATH is not in trove-app at that ref."
  local www="$RUNNER_TEMP/zoho-www"
  rm -rf "$www"; mkdir -p "$www"
  cp "$SOURCE_DIR/$HTML_PATH" "$www/email.html"
  # The email's images must already be public (absolute URLs); only this one file is served.
  python3 -m http.server 8765 --bind 127.0.0.1 --directory "$www" >/dev/null 2>&1 &
  echo $! > "$RUNNER_TEMP/zoho-http.pid"
  curl -sSL -o "$RUNNER_TEMP/cloudflared" \
    "https://github.com/cloudflare/cloudflared/releases/download/2025.11.1/cloudflared-linux-amd64"
  chmod +x "$RUNNER_TEMP/cloudflared"
  "$RUNNER_TEMP/cloudflared" tunnel --no-autoupdate --url http://127.0.0.1:8765 \
    > "$RUNNER_TEMP/cloudflared.log" 2>&1 &
  echo $! > "$RUNNER_TEMP/zoho-tunnel.pid"
  local base=""
  for _ in $(seq 1 30); do
    base="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$RUNNER_TEMP/cloudflared.log" | head -1 || true)"
    [ -n "$base" ] && break; sleep 2
  done
  [ -n "$base" ] || fail "The temporary tunnel for the email HTML didn't start."
  sleep 3
  CONTENT_URL="$base/email.html"
}

cleanup() {
  for f in zoho-http.pid zoho-tunnel.pid; do
    [ -f "$RUNNER_TEMP/$f" ] && kill "$(cat "$RUNNER_TEMP/$f")" 2>/dev/null || true
  done
  rm -rf "$RUNNER_TEMP/zoho-www" "$RUNNER_TEMP/cloudflared" "$RUNNER_TEMP/cloudflared.log" "$RUNNER_TEMP"/zoho-*.pid
}
trap cleanup EXIT

# create_campaign NAME SUBJECT LISTKEY  -> prints the campaign key
create_campaign() {
  local name="$1" subject="$2" listkey="$3" out ld
  need FROM_EMAIL from_email; valid_email "$FROM_EMAIL" from_email
  need FROM_NAME from_name
  valid_key "$listkey" list_key
  serve_content
  ld="$(jq -nc --arg k "$listkey" '{($k): []}')"
  out="$(api POST createCampaign \
    --data-urlencode resfmt=JSON \
    --data-urlencode "campaignname=$name" \
    --data-urlencode "from_email=$FROM_EMAIL" \
    --data-urlencode "from_name=$FROM_NAME" \
    --data-urlencode "subject=$subject" \
    --data-urlencode "content_url=$CONTENT_URL" \
    --data-urlencode "list_details=$ld")"
  jq -r '.campaignKey // empty' <<<"$out"
}

case "$task" in
  lists)
    out="$(api GET getmailinglists -G --data-urlencode resfmt=JSON --data-urlencode fromindex=1 --data-urlencode range=100)"
    echo "Mailing lists (name -> key). No contacts are read."
    jq -r '(.list_of_details // [])[] | "\(.listname) -> \(.listkey)"' <<<"$out"
    ;;

  draft)
    need CAMPAIGN_NAME campaign_name; need SUBJECT subject; need LIST_KEY list_key
    key="$(create_campaign "$CAMPAIGN_NAME" "$SUBJECT" "$LIST_KEY")"
    [ -n "$key" ] || fail "Zoho created no campaign key."
    echo "Draft created. Nothing was sent."
    echo "campaign key: $key"
    { echo "### Zoho draft"; echo "Campaign key: \`$key\` (draft, not sent)"; } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
    ;;

  test)
    # Zoho's v1.1 API has no "send test email" call. A test is a throwaway campaign,
    # sent to a dedicated test list that must contain nobody but the given address.
    need CAMPAIGN_NAME campaign_name; need SUBJECT subject
    need TEST_EMAIL test_email; valid_email "$TEST_EMAIL" test_email
    need TEST_LIST_KEY test_list_key; valid_key "$TEST_LIST_KEY" test_list_key
    [ "${TEST_LIST_KEY}" != "${LIST_KEY:-}" ] || fail "test_list_key must not be the audience list."
    info="$(jq -nc --arg e "$TEST_EMAIL" '{"Contact Email": $e}')"
    api POST json/listsubscribe \
      --data-urlencode resfmt=JSON \
      --data-urlencode "listkey=$TEST_LIST_KEY" \
      --data-urlencode "contactinfo=$info" >/dev/null
    # Everyone on the test list, active or not, must be this address.
    for st in active unsub bounce recent; do
      subs="$(api GET getlistsubscribers -G --data-urlencode resfmt=JSON \
        --data-urlencode "listkey=$TEST_LIST_KEY" --data-urlencode "status=$st" \
        --data-urlencode fromindex=1 --data-urlencode range=100)"
      others="$(jq -r --arg e "$TEST_EMAIL" '[(.list_of_details // [])[] | select((.contact_email|ascii_downcase) != ($e|ascii_downcase))] | length' <<<"$subs")"
      [ "$others" = 0 ] || fail "The test list has $others other contact(s) ($st). Refusing to send; use a list that holds only the test address."
    done
    key="$(create_campaign "[TEST] $CAMPAIGN_NAME" "[TEST] $SUBJECT" "$TEST_LIST_KEY")"
    [ -n "$key" ] || fail "Zoho created no test campaign key."
    api POST sendcampaign --data-urlencode resfmt=JSON --data-urlencode "campaignkey=$key" >/dev/null
    echo "Test campaign $key sent to the single address given. The audience list was not touched."
    ;;

  send)
    need CAMPAIGN_KEY campaign_key; valid_key "$CAMPAIGN_KEY" campaign_key
    need LIST_KEY list_key; valid_key "$LIST_KEY" list_key
    det="$(api GET campaigndetails -G --data-urlencode resfmt=JSON --data-urlencode "campaignkey=$CAMPAIGN_KEY")"
    st="$(jq -r '(.["campaign-details"] // .campaign_details // .) | (.campaign_status // empty)' <<<"$det" | head -1)"
    echo "Campaign status before send: ${st:-unknown}"
    [ -z "$st" ] || [ "${st,,}" = draft ] || fail "Campaign is '$st', not Draft. Refusing to send."
    # sendcampaign takes only the campaign key: the audience was fixed when the draft was created.
    # Require the stated list to be among those attached, so the approver sees what will happen.
    attached="$(jq -r '[.. | objects | select(has("listkey")) | .listkey] | join(" ")' <<<"$det")"
    case " $attached " in
      *" $LIST_KEY "*) ;;
      *) fail "Campaign's lists (${attached:-none reported}) don't include list_key. Refusing to send." ;;
    esac
    out="$(api POST sendcampaign --data-urlencode resfmt=JSON --data-urlencode "campaignkey=$CAMPAIGN_KEY")"
    echo "Sent. Zoho says: $(jq -r '.campaign_status // .message // "ok"' <<<"$out")"
    ;;

  *) fail "unknown task" ;;
esac
