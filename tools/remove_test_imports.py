"""Before a device run: remove the staging test account's earlier imports of the
flows' recipe link, and the plan rows that point at them, so each run imports
into the same library instead of adding another copy, and every meal plan row
and every public copy (community_recipes) and import record (import_attempts, the
Profile import cards) older than three hours, and turn off the account's notices about other people's saves. Only rows older than three hours go: the iPhone, Android and web runs can overlap, and none may delete
a copy another run is still using.

Staging only (checks the project ref). Prints counts, never values.
Reads SUPABASE_URL, SUPABASE_ANON_KEY, TROVE_TEST_EMAIL, TROVE_TEST_PASSWORD,
and RECIPE_URL (default: the flows' default link).
"""
import datetime
import json
import os
import sys
import urllib.parse
import urllib.request

STAGING_HOST = 'kcmldknrfijrhacnqwjx.supabase.co'
DEFAULT_LINK = 'https://www.bbcgoodfood.com/recipes/easy-pancakes'


def call(method, url, key, token=None, body=None, prefer=None):
    headers = {'apikey': key, 'Authorization': f'Bearer {token or key}', 'Content-Type': 'application/json'}
    if prefer:
        headers['Prefer'] = prefer
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=30) as r:
        text = r.read().decode()
        return json.loads(text) if text else None


def main():
    base = os.environ.get('SUPABASE_URL', '').rstrip('/')
    key = os.environ.get('SUPABASE_ANON_KEY', '')
    if urllib.parse.urlsplit(base)[:2] != ('https', STAGING_HOST) or not key:
        print('cleanup: not trove-staging; skipped')
        return 0
    link = os.environ.get('RECIPE_URL') or DEFAULT_LINK
    session = call('POST', f'{base}/auth/v1/token?grant_type=password', key,
                   body={'email': os.environ['TROVE_TEST_EMAIL'], 'password': os.environ['TROVE_TEST_PASSWORD']})
    token = session['access_token']
    owner = urllib.parse.quote(session['user']['id'], safe='')
    cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=3)).isoformat(timespec='seconds')
    rows = call('GET', f'{base}/rest/v1/recipes?select=id&owner=eq.{owner}&source_url=eq.{urllib.parse.quote(link, safe="")}'
                       f'&created_at=lt.{urllib.parse.quote(cutoff, safe="")}', key, token) or []
    ids = [r['id'] for r in rows]
    if ids:
        listed = urllib.parse.quote('(' + ','.join(f'"{i}"' for i in ids) + ')', safe='')
        call('DELETE', f'{base}/rest/v1/meal_plan_items?owner=eq.{owner}&recipe_id=in.{listed}', key, token)
        call('DELETE', f'{base}/rest/v1/recipes?owner=eq.{owner}&id=in.{listed}', key, token)
    print(f'cleanup: removed {len(ids)} earlier import(s) of the test link')
    # The account exists for these runs only. Every run plans the test recipe again, and plan
    # rows that point at other copies (a community card, a cook-from copy) outlived the step
    # above, so the plan and grocery list kept growing until the iPhone's main thread stalled
    # after sign-in (trove-app #453, Nov 3). Rows older than three hours go, whatever they point at.
    old = call('GET', f'{base}/rest/v1/meal_plan_items?select=id&owner=eq.{owner}'
                      f'&created_at=lt.{urllib.parse.quote(cutoff, safe="")}', key, token) or []
    if old:
        call('DELETE', f'{base}/rest/v1/meal_plan_items?owner=eq.{owner}'
                       f'&created_at=lt.{urllib.parse.quote(cutoff, safe="")}', key, token)
    print(f'cleanup: removed {len(old)} earlier meal plan row(s)')
    # Saving an import publishes a public copy in community_recipes, and the removal of the
    # private recipe above doesn't touch it. 242 copies of one recipe piled up on staging by
    # Dec 7 and filled the phones' 250-newest community window, hiding every cuisine shelf.
    # The owner-delete policy lets the account delete its own public rows. As above, only rows
    # older than three hours, and only this account's: a run's own copy stays for the flows using it.
    public = call('GET', f'{base}/rest/v1/community_recipes?select=id&owner=eq.{owner}'
                         f'&created_at=lt.{urllib.parse.quote(cutoff, safe="")}', key, token) or []
    if public:
        call('DELETE', f'{base}/rest/v1/community_recipes?owner=eq.{owner}'
                       f'&created_at=lt.{urllib.parse.quote(cutoff, safe="")}', key, token)
    print(f'cleanup: removed {len(public)} earlier public copy(ies) of the test account')
    # Every import a flow starts leaves an import record, and a record that was never saved shows as
    # a "Ready to review" or "Reading…" card at the top of Profile. Dozens piled up by Dec 9 and pushed
    # the saved test recipe past the iPhone flows' 30 s scroll (05g-plates on trove-app #719). The
    # owner-all policy lets the account delete its own records; as above, only those older than three hours.
    attempts = call('GET', f'{base}/rest/v1/import_attempts?select=id&owner=eq.{owner}'
                           f'&started_at=lt.{urllib.parse.quote(cutoff, safe="")}', key, token) or []
    if attempts:
        call('DELETE', f'{base}/rest/v1/import_attempts?owner=eq.{owner}'
                       f'&started_at=lt.{urllib.parse.quote(cutoff, safe="")}', key, token)
    print(f'cleanup: removed {len(attempts)} earlier import record(s) of the test account')
    # Shards run at once on the pool accounts, and one account saving the shared recipe sent the
    # others a "… saved Easy pancakes" push mid-flow; a tap on its banner opened Recipe activity and
    # failed 05g-plates (trove-app #747, Dec 9). These accounts only test, so the two notices about
    # other people's saves stay off. No flow checks their values; reminders and imports are untouched.
    call('POST', f'{base}/rest/v1/notice_prefs?on_conflict=user_id', key, token,
         body={'user_id': session['user']['id'], 'your_save': 'off', 'friends': 'off'},
         prefer='resolution=merge-duplicates,return=minimal')
    print('cleanup: save and friends notices off for the test account')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:  # never block the run on cleanup
        print(f'cleanup: skipped ({type(error).__name__})')
        sys.exit(0)
