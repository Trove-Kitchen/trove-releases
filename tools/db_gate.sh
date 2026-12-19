#!/usr/bin/env bash
# Decides where a db-ops run goes (Samuel, Dec 4: dry runs and additive migrations don't wait for him).
#   staging                          -> trove-staging, no guard
#   production dry run               -> trove-production-db (no reviewer); the guard reports
#   production, reviewed: true       -> trove-production (Samuel approves), dry run or apply; the guard reports
#   production apply, not reviewed   -> trove-production-db, the guard ENFORCES, and only if every file is
#                                       a migration that is on trove-app main and was applied, unchanged, on
#                                       staging by a successful db-ops run. Otherwise it stops and says why.
# Every non-SQL task (mirror-covers, mirror-blocked-covers, backfill-google-photos, backfill-tiktok-links, catalog-steps)
# changes data, so a production apply of any of them stops here until it is dispatched with reviewed: true.
# Needs: TARGET TASK FILES APPLY REVIEWED SHA; APP_TOKEN (trove-app read) and RUNS_TOKEN (this repo's
# actions: read) only for an unreviewed production apply. Prints environment= and guard= for GITHUB_OUTPUT.
set -euo pipefail
say() { echo "$*" >&2; }
out() { echo "environment=$1"; echo "guard=$2"; }
sql=false; [[ "$TASK" == migration || "$TASK" == batch || "$TASK" == content ]] && sql=true
if [[ "$TARGET" == staging ]]; then out trove-staging off; exit 0; fi
if [[ "$REVIEWED" == true ]]; then
  say "Production run sent for Samuel's approval (reviewed: true)."
  $sql && out trove-production report || out trove-production off; exit 0
fi
if [[ "$APPLY" != true ]]; then
  say "Production dry run: nothing is kept, so it runs without approval."
  $sql && out trove-production-db report || out trove-production-db off; exit 0
fi
stop() { say "$1"; say "Dispatch again with reviewed: true to send it to Samuel."; exit 1; }
[[ "$TASK" == migration || "$TASK" == batch ]] || stop "Only migrations apply without approval; $TASK changes data."
[[ -z "$SHA" || "$SHA" =~ ^[0-9a-f]{40}$ ]] || stop "sha must be a full 40-character commit."
ref="${SHA:-main}"
if [[ -n "$SHA" ]]; then
  st=$(GH_TOKEN="$APP_TOKEN" gh api "repos/Trove-Kitchen/trove-app/compare/$SHA...main" --jq .status)
  [[ "$st" == ahead || "$st" == identical ]] || stop "$SHA is not on trove-app main ($st)."
fi
runs=$(GH_TOKEN="$RUNS_TOKEN" gh api "repos/$GITHUB_REPOSITORY/actions/workflows/db-ops.yml/runs?status=success&per_page=100" \
  --jq '.workflow_runs[] | [.display_title, .created_at] | @tsv')
for f in $FILES; do
  [[ "$f" =~ ^supabase/migrations/[0-9]{4}_[a-z0-9_]+\.sql$ ]] || stop "$f is not a migration."
  want=$(GH_TOKEN="$APP_TOKEN" gh api "repos/Trove-Kitchen/trove-app/contents/$f?ref=$ref" --jq .sha) || stop "$f is not in trove-app at $ref."
  ok=false
  while IFS=$'\t' read -r title created; do
    [[ "$title" == "Trove database ops: "*" on staging (apply)"* && " $title " == *" $f "* ]] || continue
    if [[ "$title" =~ \ at\ ([0-9a-f]{40})$ ]]; then at="${BASH_REMATCH[1]}"
    else at=$(GH_TOKEN="$APP_TOKEN" gh api "repos/Trove-Kitchen/trove-app/commits?sha=main&until=$created&per_page=1" --jq '.[0].sha'); fi
    got=$(GH_TOKEN="$APP_TOKEN" gh api "repos/Trove-Kitchen/trove-app/contents/$f?ref=$at" --jq .sha 2>/dev/null || true)
    [[ "$got" == "$want" ]] && { ok=true; break; }
  done <<< "$runs"
  $ok || stop "$f was not applied on staging in this form (no successful staging apply of the same file)."
  say "$f: on main and applied on staging unchanged."
done
say "Applying without approval: the guard rolls everything back if any existing column, row, view, function or policy changes."
out trove-production-db enforce
