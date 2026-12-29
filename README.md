# trove-releases

The release pipeline for **Trove**. This repository holds workflows and credentials. **It holds no app source.**

Source lives in two private repositories, Trove-Kitchen/trove-app and Trove-Kitchen/trove-commerce. Every token for them comes from the **`trove-kitchen-ci`** GitHub App, installed on those two repositories only (contents: read, pull requests: write), minted by `actions/create-github-app-token` from `TROVE_CI_APP_ID` and `TROVE_CI_APP_PRIVATE_KEY`.

Each token is short-lived, minted for one purpose, and asks only for what that purpose needs. No step holds two credentials.

| Token | Scope | Used by |
| --- | --- | --- |
| Source | `contents: read` | Cloning the source; the schedule reading branches and comparisons |
| Comment | `pull_requests: write` on trove-app | Posting a check's details on the pull request. Minted only when `pr_number` is given |
| Pull-request read | `pull_requests: read` on trove-app | The schedule finding a branch's open pull request |

## Why this repo is public

GitHub bills macOS runners at **10× the Linux rate** on private repositories — about **$0.062 a minute**, and a Trove build runs 20–40 minutes, so roughly **$1.24–$2.48 per build**. Public repositories get macOS minutes free.

Being public costs nothing here because there is no source and no readable secret: GitHub encrypts secrets, and a pull request from a fork never receives them.

## Workflows

| Workflow | Runner | Environment | What it proves |
| --- | --- | --- | --- |
| **Trove iOS** (`ios-testflight.yml`) | macOS | `trove-ios` | Archive, sign, validate with Apple; upload to TestFlight when `dry_run` is off |
| **Trove iOS compile** (`ios-compile.yml`) | macOS | none | The app compiles for the simulator and the MunchMatching tests pass, with no signing |
| **Trove Android unit tests** (`android-unit.yml`) | Linux | none | `:app:testDebugUnitTest` passes |
| **Trove web tests** (`web-tests.yml`) | Linux | none | The web site's design tokens are current and pass contrast, its unit tests pass, it builds on fixture data, and its Playwright e2e tests pass in Chromium |
| **Trove video resolver container** (`resolver-container.yml`) | Linux | none | The resolver's production image builds, starts offline, and passes its mocked API and extraction tests with no network |
| **Trove checks on a schedule** (`check-schedule.yml`) | Linux | none | Every 15 minutes, dispatches the web tests and the video resolver container for trove-app heads that changed their paths and haven't been checked |
| **Trove Zoho Campaigns** (`zoho-campaigns.yml`) | Linux | none; `trove-public` for `send` | Lists Zoho Campaigns mailing lists, drafts a campaign from a public URL, tests it to one address, and sends it after Samuel approves |
| **Trove device tests** (`device-tests.yml`) | Linux + macOS | `trove-device-tests` | trove-app's Maestro flows pass on an Android emulator and an iPhone simulator against trove-staging; recordings go to trove-renders |
| **Trove web flows** (`web-flows.yml`) | Linux | `trove-device-tests` | trove-app's Playwright flows pass in Chromium (phone and desktop) against trove-staging; videos go to trove-renders |
| **Trove Android** (`android-play.yml`) | Linux | `trove-android` for the release job | `bundleRelease` builds and meets Play's 16 KB page rule; signs and sends to the Play **internal** track when `dry_run` is off |
| **Trove database ops** (`db-ops.yml`) | Linux | `trove-staging`, or `trove-production` (approval required) | Runs one trove-app migration, content script or the expired-photo repair against staging or production. Dry run by default |
| **Trove import eval** (`import-eval.yml`) | Linux | `trove-evals` | Compares the import gate and step check with TypeSafe's Jev on the trove-dev-sessions training set; counts, latencies and cost only. `dry` needs no key |
| **Trove release cut** (`release-cut.yml`) | Linux | `trove-testflight` and `trove-android` (read store numbers only) | The Friday cut: tags `v<version>` on trove-app main, creates the GitHub release, opens the notes pull request and starts TestFlight and Play internal builds. Dry run by default; see below |

The check workflows (iOS compile, Android unit tests, web tests, video resolver container) take a trove-app `ref` and, optionally, a trove-app `pr_number`. They are built for agents that have no Mac: dispatch one at a branch and read the result. A pull request that changes a check workflow, `fetch-source` or `tools/report.py` runs that check once against trove-app `main`.

### Checks on a schedule

trove-app runs no Actions of its own. `check-schedule.yml` runs every 15 minutes (and by hand) and dispatches `web-tests.yml` and `resolver-container.yml` for trove-app heads, with `tools/check_schedule.py`:

- **Which heads.** main, and every branch with a commit in the last 3 days. A branch counts when `main...head` changes the check's paths. For main, it's the range since the newest commit that check already ran on.
- **Which paths.** Web tests: `web/`, `scripts/design-tokens/`, `docs/design/tokens.json`. Resolver: `services/video-resolver/`.
- **How work is found.** Heads come from branches and comparisons, read with the contents-only token, so a branch with no pull request is checked too.
- **When a head is skipped.** A commit runs once per check: a run named with that SHA in the last 5 days skips it. At most 3 checks are dispatched per run.
- **Pull request numbers.** A pull-request read token from trove-kitchen-ci finds each pick's open pull request, which is passed as `pr_number`, so the details are posted there.
- **Dry runs.** A pull request that changes the schedule runs its unit tests (`tools/test_check_schedule.py`) and a dry run that dispatches nothing.

The two scheduled checks take an optional `sha` as well as `ref`. Their run names and logs show only the SHA and the pull request number, never a trove-app branch name; a `ref` is read from the event and resolved to its commit before anything prints it.

### Trove release cut

Friday 5 p.m. Eastern (both `0 21` and `0 22` UTC crons fire; the gate keeps the one that is 5 p.m. in New York), or by hand. **`dry_run` defaults to `true`**, and the schedule only dry-runs until the repository variable `TROVE_RELEASE_CUT_LIVE` is `true`.

- **Version.** The cut ships trove-app main's `MARKETING_VERSION` (for example 1.2) and tags `v1.2`. Its notes pull request moves main to 1.3, so it has to merge before the next Friday; the cut refuses to run while the tag exists and main still says 1.2.
- **Numbers.** One above the highest build number App Store Connect has for the version being cut (Apple only needs them rising within a version) and the highest version code Play has seen (`tools/store_numbers.py`, read-only), unless `build_number` or `version_code` is given.
- **Notes.** Pull requests merged since the last `v1.x` tag (the last 7 days for the first cut), from main's squash and merge commits. They go in the GitHub release and in trove-app's `docs/releases.md` through the pull request, never in this log.
- **Writes.** The publish job mints a trove-kitchen-ci token with `contents: write` and `pull_requests: write` on trove-app only, so the app's installation needs **Contents: read and write** on trove-app. Builds are dispatched with this repository's `GITHUB_TOKEN` (`actions: write`, that job only).
- **Manual.** App Store submission, Play beyond internal and web production are printed in the run summary for Samuel.
- **Pull requests** that change it run `tools/release_cut.py test` and a plan with no store reads (the environments are main-only).

### Trove database ops

The cloud lane holds no database credentials. To change the database it dispatches `db-ops.yml`:

| Input | Meaning |
| --- | --- |
| `target` | `staging` (runs straight away) or `production` (waits for a required reviewer in `trove-production`) |
| `task` | `migration` (`supabase/migrations/NNNN_*.sql`), `content` (`docs/content/featured-collections/*.sql`, not `preview-*`) or `mirror-covers` |
| `path` | The file, for `migration` and `content` |
| `apply` | **Default `false`.** A SQL dry run executes the file in a transaction and rolls it back; a mirror-covers dry run writes nothing |
| `sha` | A full trove-app commit to take the file from instead of main, e.g. a migration whose pull request waits on it |
| `after` | mirror-covers only: resume after this row id |

Each environment holds `TROVE_DB_URL` (the session pooler URL), `TROVE_SUPABASE_URL`, `TROVE_SUPABASE_SERVICE_ROLE_KEY` and, optionally, `TROVE_RESOLVER_BASE_URL` with `TROVE_RESOLVER_SERVICE_TOKEN` (the resolver's `/preview`-only service token, the same value as `RESOLVER_SERVICE_TOKEN` on that resolver) or `TROVE_RESOLVER_ACCESS_TOKEN` (a user session, which expires). mirror-covers needs one of them to replace expired Instagram/TikTok photos, because Instagram's oEmbed doesn't answer from GitHub's runners. The job checks they belong to the project the target names before it runs anything. The log shows the outcome, psql's `ERROR` lines and the repair's totals, never query results or recipe titles.

Example: `gh workflow run db-ops.yml -R Trove-Kitchen/trove-releases -f target=production -f task=content -f path=docs/content/featured-collections/<name>.sql -f apply=true`

### Trove Zoho Campaigns

**Actions → Trove Zoho Campaigns → Run workflow.** Zoho US data center. Repository secrets `TROVE_ZOHO_CAMPAIGNS_CLIENT_ID`, `TROVE_ZOHO_CAMPAIGNS_CLIENT_SECRET`, `TROVE_ZOHO_CAMPAIGNS_REFRESH_TOKEN` (scopes `ZohoCampaigns.campaign.ALL`, `ZohoCampaigns.contact.ALL`). The access token is masked and never printed.

| `task` | What it does |
| --- | --- |
| `lists` | Prints mailing list names and keys. No contacts. |
| `draft` | Creates a draft campaign from `content_url` (required, https), with `campaign_name`, `subject`, `from_name`, `from_email`, addressed to `list_key`, plus optional `topic_id`. Prints the campaign key. Sends nothing. |
| `test` | Zoho has no test-send call, so this mails a throwaway `[TEST]` campaign to `test_list_key`, after adding `test_email` and refusing if anyone else is on that list. Use a single opt-in list made only for this: on a double opt-in list the address may sit unconfirmed and get nothing. |
| `send` | Sends the draft `campaign_key` (must still be a draft and attached to `list_key`). Runs in the **`trove-public`** environment: configure Samuel as required reviewer there, so nothing reaches real subscribers without his approval. |

Zoho only takes campaign content as a URL it fetches, so **publish the email HTML and its images at a public https URL first** (on the Trove web app, e.g. `https://usetrove.tech/email/<slug>/index.html`). This workflow reads no trove-app source. **Run `lists` first** to get the list keys and prove the credentials.

### Nothing from trove-app is printed here

This repository is public and trove-app is private. Workflows keep build and test logs on the runner and print pass/fail and counts. The check workflows post the details (path:line and the compiler's or test's message, never source) only as a comment on the trove-app pull request (`tools/report.py`). No bundle, APK or IPA is uploaded as an artifact. Private source, logs and products are deleted at the end of every job.

### Trove Android

| Input | Meaning |
| --- | --- |
| `dry_run` | **Default `true`.** Builds an unsigned bundle and runs the 16 KB check. Sends nothing to Play. |
| `version_code` | `versionCode` for this build. It must be higher than any on Play. |
| `version_name` | `versionName`. Defaults to `1.0.0`. |
| `ref` | trove-app ref. Defaults to `main`. |
| `backend` | `production` or `staging` Supabase. |
| `validate_with_play` | On a dry run, also run the release job: sign, upload into a Play edit, ask Play to validate it, then delete the edit. Needs the `trove-android` approval. |

The `check` job needs no secrets or approval. It builds `:app:bundleRelease` and `:app:assembleRelease` unsigned, then runs two checks: `tools/check_16kb.py` confirms every arm64-v8a and x86_64 `.so` has 16 KB-aligned ELF LOAD segments, and `zipalign -c -P 16` checks the APK's zip offsets. zipalign alone isn't enough, because it doesn't look inside the libraries.

The `release` job runs in `trove-android`. While the upload-key secrets are empty, it skips signing and upload with a notice. Otherwise it signs with the upload key (Play App Signing re-signs for devices) and uses one Play edit, either to validate an internal release or to commit it. It never touches any track except **internal**.

## Running it

### Trove iOS

**Actions → Trove iOS → Run workflow.**

| Input | Meaning |
| --- | --- |
| `dry_run` | **Default `true`.** Builds, signs, and asks Apple to validate. Publishes nothing. |
| `build_number` | `CFBundleVersion` for this build. Must not already exist in App Store Connect. |
| `backend` | `production` or `staging`. |
| `ref` | Which trove-app ref to build. Defaults to `main`. |

A dry run proves the whole chain — the source token, Apple credentials, automatic signing, and Apple's own upload validation — **without anything reaching TestFlight or a tester**.

## How it signs

There is no certificate or provisioning profile stored anywhere. `xcodebuild -allowProvisioningUpdates` with an App Store Connect API key makes Xcode mint them per build.

Android can't work this way: Play has no equivalent, so the upload keystore lives in `trove-android`, and Play App Signing holds the app signing key.

## Credentials

`trove-ios` environment:

- `APP_STORE_CONNECT_API_KEY_ID` — key `3HHV69YS9L`, named `trove-releases` in App Store Connect
- `APP_STORE_CONNECT_ISSUER_ID`
- `APP_STORE_CONNECT_API_KEY_P8`

Optional, and only needed before a real upload — without them the app builds and signs but reaches no backend:

- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `RESOLVER_BASE_URL`

The key is dedicated to this pipeline, so it can be revoked without disturbing the `GitHub TestFlight` key used by the workflow in trove-app.

Repository secrets (every workflow):

- `TROVE_CI_APP_ID`, `TROVE_CI_APP_PRIVATE_KEY` — the `trove-kitchen-ci` app. It mints the source, comment and pull-request read tokens; no personal token is used.

`trove-device-tests` environment (no reviewer; staging only):

- `TROVE_TEST_EMAIL`, `TROVE_TEST_PASSWORD` — the staging test account (the fallback when the pool below is empty or incomplete for the run's lane)
- `TROVE_TEST_EMAIL_1`..`6`, `TROVE_TEST_PASSWORD_1`..`6` — the device-test account pool: six staging accounts in two lanes (1-3 and 4-6). Device tests split a run across shards, one account each; a run takes lane `pr_number % 2 + 1`
- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `RESOLVER_BASE_URL` — **staging** values. `tools/require_staging.sh` refuses to run if they point anywhere else.
- `TROVE_RENDERS_AGE_KEY` — the age private key, used only by the publish jobs to decrypt reports before committing them to trove-renders. Without it, only verdicts are committed.
- `TROVE_RENDERS_APP_ID`, `TROVE_RENDERS_APP_PRIVATE_KEY` — the `trove-kitchen-renders` app (here or as repository secrets)

Repository variable `TROVE_RENDERS_AGE_RECIPIENT` — the age public key. Test jobs encrypt everything except flow names and verdicts to it before it leaves the runner. Recordings are never committed: they're encrypted assets of a trove-renders release (`device-tests-<date>-<sha>`, `web-flows-<date>-<sha>`), and the newest 10 of each are kept.

`trove-android` environment (Samuel's review):

- `TROVE_ANDROID_UPLOAD_KEYSTORE_B64` (the upload keystore, base64), `TROVE_ANDROID_UPLOAD_STORE_PASSWORD`, `TROVE_ANDROID_UPLOAD_KEY_ALIAS`, `TROVE_ANDROID_UPLOAD_KEY_PASSWORD`
- `TROVE_PLAY_SERVICE_ACCOUNT_JSON` — a service account with release access to `com.adestudios.trove`
- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `STAGING_SUPABASE_URL`, `STAGING_SUPABASE_ANON_KEY` for `backend: staging`

### Device tests: shards and affected flows

`device-tests.yml` builds the app once per platform, passes it on as an encrypted artifact (`tools/app_bundle.sh`; this repository is public), then runs a matrix of shard jobs per platform, each on its own simulator or emulator and its own pool account. One report and one pull request comment cover all shards.

- **Which flows** (`flows` input). `affected` (the default) maps the pull request's changed files to flows with `tools/flow_map.tsv` (path glob, platform, flows; the first matching row wins). Shared code (sign-in, navigation, design system, project files, `flows/`), and any file no row names, run every flow. A change under `android/` never starts the iPhone run, and one under `Munch/` never starts the Android run. `all` forces the full suite; flow keys such as `plates,filters` run just those. The log names globs, flows and counts, never a changed file. Without a `pr_number`, `affected` means every flow.
- **Prerequisites.** Flows leave their state in the app and the account for the next one. `tools/flow_info.tsv` lists what each needs (sign-in, the imported recipe, its meal plan row) and how long it takes. A shard runs the prerequisites of the flows it owns first, as setup, and reports only the flows it owns; a failed setup flow is reported as failed.
- **Shards.** `tools/plan_flows.py` splits the selected flows across up to 3 shards, balanced by the estimated seconds including the setup each shard repeats, and adds a shard only when it saves two minutes. Edit the seconds in `flow_info.tsv` when flows change.
- **Lanes.** A run takes lane `pr_number % 2 + 1` and its accounts (1-3 or 4-6). With the pool empty or incomplete for the lane, the run uses the single account and one shard per platform. Each lane is a first-in-first-out queue: the run's first job (`lane`, `tools/device_queue.py wait`) waits until every older run of its lane has completed, so two pull requests run at once and no run is dropped. The concurrency group is one per pull request (`trove-device-tests-pr-<n>`), so a newer run of a pull request replaces only that pull request's own pending run. (Until Dec 29 the group was one per lane, and GitHub's one-pending-run-per-group rule cancelled every other pull request's waiting run.) Re-dispatch rather than "Re-run failed jobs": a re-run skips the queue.
- **Retries.** When GitHub cancels macOS jobs that never got a runner ("not acquired by Runner ... even after multiple attempts"), `device-tests-retry.yml` dispatches one new run of the same commit and pull request with only the platform build or the shards' flows that never ran (`tools/device_queue.py retry`), at most twice, and not when the pull request has a newer run.

## Guard rails

- `dry_run` defaults to `true` on both stores; uploading is a deliberate choice.
- Android only ever goes to the Play **internal** track. Promoting a build is done in Play Console.
- Apple credentials are checked with `altool --list-apps` **before** a 30-minute build.
- `altool` can print a failure and still exit `0`, so both the validate and upload steps read the log text rather than trusting the exit code.
