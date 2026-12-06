#!/usr/bin/env bash
# Zoho Campaigns (US data center) helper for .github/workflows/zoho-campaigns.yml.
# Usage: tools/zoho_campaigns.sh lists|draft|test|send
# Reads its inputs from environment variables set by the workflow. Never prints
# the access token, contact lists, or the campaign's HTML; the log is public.
set -euo pipefail
shopt -s inherit_errexit  # stop at the first failure inside $(...), e.g. createCampaign refusing the sender

ACCOUNTS=https://accounts.zoho.com/oauth/v2/token
API=https://campaigns.zoho.com/api/v1.1
task="${1:?task}"

fail() { echo "::error::$*" >&2; exit 1; }  # stderr: api() runs inside $(...), which would swallow stdout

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
  # resfmt=JSON exactly once, in the query string. In a POST body Zoho ignores it and replies in
  # XML (why the Dec 3 draft failed); given twice it also replies in XML. GET calls pass it with -G.
  local url="$API/$ep"
  [ "$method" = GET ] || url="$url?resfmt=JSON"
  out="$(curl -sS -X "$method" -H "Authorization: Zoho-oauthtoken $ACCESS" "$url" "$@")" \
    || fail "Request to $ep failed."
  jq -e . >/dev/null 2>&1 <<<"$out" || fail "$ep did not return JSON (starts: $(head -c 60 <<<"$out" | tr -d '\n' | sed 's/[^A-Za-z0-9 <>=\/:._-]//g'))."
  local code status
  code="$(jq -r '.code // empty' <<<"$out")"
  status="$(jq -r '.status // empty' <<<"$out")"
  # Success is code 0 or 200 or status "success". Anything else, including a reply
  # with neither a code nor a status, is an error.
  case "$code:$status" in
    0:*|200:*|*:success) ;;
    *) fail "$ep returned code ${code:-?}: $(jq -r '.message // .status // "no message"' <<<"$out" | cut -c1-300)" ;;
  esac
  printf '%s' "$out"
}

need() { [ -n "${!1:-}" ] || fail "Input $2 is required for task $task."; }
valid_key() { [[ "$1" =~ ^[A-Za-z0-9]{6,80}$ ]] || fail "$2 doesn't look like a Zoho key."; }
valid_email() { [[ "$1" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || fail "$2 is not a single email address."; }

# Zoho only accepts campaign content as a URL it fetches itself, so the HTML and its
# images must already be published at a public https URL (e.g. on the Trove web app).
check_content_url() {
  need CONTENT_URL content_url
  [[ "$CONTENT_URL" =~ ^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~%/+-]*)?$ ]] || fail "content_url must be a plain https URL."
}

# create_campaign NAME SUBJECT LISTKEY  -> prints the campaign key
create_campaign() {
  local name="$1" subject="$2" listkey="$3" out ld
  need FROM_EMAIL from_email; valid_email "$FROM_EMAIL" from_email
  need FROM_NAME from_name
  valid_key "$listkey" list_key
  check_content_url
  local extra=()
  [ -z "${TOPIC_ID:-}" ] || extra=(--data-urlencode "topicId=$TOPIC_ID")
  ld="$(jq -nc --arg k "$listkey" '{($k): []}')"
  out="$(api POST createCampaign \
    --data-urlencode "campaignname=$name" \
    --data-urlencode "from_email=$FROM_EMAIL" \
    --data-urlencode "from_name=$FROM_NAME" \
    --data-urlencode "subject=$subject" \
    --data-urlencode "content_url=$CONTENT_URL" \
    --data-urlencode "list_details=$ld" \
    "${extra[@]}")"
  local key
  key="$(jq -r '[.. | objects | (.campaignKey? // .campaign_key? // .campaignkey?) | select(type == "string" and length > 0)][0] // empty' <<<"$out")"
  # Not found: show the reply's shape (keys and Zoho's message only, no values) so the field can be fixed.
  [ -n "$key" ] || echo "createCampaign reply (${#out} chars, $(jq -r type <<<"$out" 2>&1 | head -1)): $(head -c 300 <<<"$out" | tr -d '\n' | sed 's/[^A-Za-z0-9 {}":,._-]//g')" >&2
  printf '%s' "$key"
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
    check_content_url
    # The recipient comes from the repository secret TROVE_ZOHO_TEST_EMAIL (the workflow passes it
    # when the test_email input is empty), so the address never appears in public inputs or logs.
    need TEST_EMAIL "test_email (or the secret TROVE_ZOHO_TEST_EMAIL)"; valid_email "$TEST_EMAIL" test_email
    need TEST_LIST_KEY test_list_key; valid_key "$TEST_LIST_KEY" test_list_key
    [ "${TEST_LIST_KEY}" != "${LIST_KEY:-}" ] || fail "test_list_key must not be the audience list."
    info="$(jq -nc --arg e "$TEST_EMAIL" '{"Contact Email": $e}')"
    api POST json/listsubscribe \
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
    api POST sendcampaign --data-urlencode "campaignkey=$key" >/dev/null
    echo "Test campaign $key sent to the single test address. The audience list was not touched."
    echo "Note: if the test list is double opt-in, Zoho may hold the address as unconfirmed and the test won't arrive until it is confirmed. Use a single opt-in list for tests."
    ;;

  send)
    need CAMPAIGN_KEY campaign_key; valid_key "$CAMPAIGN_KEY" campaign_key
    need LIST_KEY list_key; valid_key "$LIST_KEY" list_key
    det="$(api GET campaigndetails -G --data-urlencode resfmt=JSON --data-urlencode "campaignkey=$CAMPAIGN_KEY")"
    st="$(jq -r '(.["campaign-details"] // .campaign_details // .) | (.campaign_status // empty)' <<<"$det" | head -1)"
    echo "Campaign status before send: ${st:-unknown}"
    [ -n "$st" ] || fail "Zoho didn't report the campaign's status. Refusing to send."
    [ "${st,,}" = draft ] || fail "Campaign is '$st', not Draft. Refusing to send."
    # sendcampaign takes only the campaign key: the audience was fixed when the draft was created.
    # Require the stated list to be among those attached, so the approver sees what will happen.
    attached="$(jq -r '[.. | objects | select(has("listkey")) | .listkey] | join(" ")' <<<"$det")"
    case " $attached " in
      *" $LIST_KEY "*) ;;
      *) fail "Campaign's lists (${attached:-none reported}) don't include list_key. Refusing to send." ;;
    esac
    out="$(api POST sendcampaign --data-urlencode "campaignkey=$CAMPAIGN_KEY")"
    echo "Sent. Zoho says: $(jq -r '.campaign_status // .message // "ok"' <<<"$out")"
    ;;

  *) fail "unknown task" ;;
esac
