#!/usr/bin/env bash
# Run trove-app's Maestro flows on the one booted simulator or emulator.
#   run_flows.sh <ios|android> <app file>
# FLOWS (optional): the flow file names to run, in order, e.g. "01-sign-in 02-import-and-collect"; unset runs every
# flow in file order. SETUP_FLOWS (optional): those of FLOWS that only get the account and app ready for the others
# (a shard of a split run): they run first, their reports and recordings are dropped, and only a failure is
# recorded, as a failed flow named "<flow> (setup)". SHARD (optional): the shard's label, e.g. s2.
# Maestro echoes typed text, so its console stays in the private log; the
# junit report, screenshots and recordings land in $RUNNER_TEMP/flows-out/<platform>.
# Always exits 0: renders.py verdict decides pass or fail after sealing.
set -uo pipefail
platform="$1"; app="$2"
tools="$(cd "$(dirname "$0")" && pwd)"
src="$RUNNER_TEMP/trove-source"
out="$RUNNER_TEMP/flows-out/$platform"
setup_out="$RUNNER_TEMP/flows-setup/$platform"
mkdir -p "$out" "$setup_out" "$RUNNER_TEMP/private"
shard="${SHARD:-}"
# iPhone screenshots get Apple's clean status bar (9:41, full signal and battery), so a device-test
# screenshot can be used as it is (store assets, social slides). Display only; the app can't tell.
status_bar() {
  xcrun simctl status_bar booted override --time 9:41 --dataNetwork wifi --wifiMode active --wifiBars 3 \
    --cellularMode active --cellularBars 4 --batteryState charged --batteryLevel 100 > /dev/null 2>&1 || true
}
if [ "$platform" = android ]; then
  app_id=com.adestudios.trove
  adb install -r "$app" > "$RUNNER_TEMP/private/install.log" 2>&1 || { echo "android: install failed"; exit 0; }
  # A freshly booted emulator's launcher often raises "isn't responding" over the app.
  adb shell settings put global hide_error_dialogs 1 > /dev/null 2>&1 || true
  # Never echo the last typed character of a password field.
  adb shell settings put system show_password 0 > /dev/null 2>&1 || true
else
  app_id=ade-studios.Munch-RKCK
  xcrun simctl install booted "$app" > "$RUNNER_TEMP/private/install.log" 2>&1 || { echo "ios: install failed"; exit 0; }
  status_bar
fi
# Same library every run: drop the test account's earlier imports of the test link.
python3 -I "$tools/remove_test_imports.py" || true
# On request (device-tests input long_plan): a long meal plan, to check sign-in with one.
python3 -I "$tools/seed_long_plan.py" || true
cd "$out" || exit 0
echo "$platform: setup before the first flow took $SECONDS s"
# One Maestro run per flow, in file order (01-, 02-, ...), each capped at $flow_limit seconds: Maestro's iOS driver
# sometimes hangs (often while stopping a recording), and a hang should cost one attempt, not the whole job.
# A healthy flow takes 1-5 minutes, driver startup included.
flow_limit=600
# Runner failures (below) are retried on a fresh device: up to 2 retries for one flow, 4 for the whole run.
# Flow failures (a report with a failed step) are never retried.
flow_retries=2; run_retries=4
run_flow() {  # <flow file> <folder for its report, screenshots and recordings>
  local name dest; name="$(basename "$1" .yaml)"; dest="$2"
  cd "$dest" || return 127
  # The timeout runs Maestro in its own process group and stops the whole group, so no xcodebuild, XCTest
  # runner or recorder outlives a hung attempt and holds the driver for the next one. Exit 142 means timed out.
  # The iOS driver (an XCTest runner) can be slow to come up on a busy runner: give it five minutes
  # (three was not enough on Nov 8: IOSDriverTimeoutException three times in a row on two runs).
  MAESTRO_DRIVER_STARTUP_TIMEOUT=300000 perl -e '
    my $limit = shift; my $pid = fork // die "fork: $!";
    if (!$pid) { setpgrp(0, 0); exec @ARGV or exit 127 }
    $SIG{ALRM} = sub {
      kill "TERM", -$pid;
      for (1 .. 15) { last if waitpid($pid, 1) > 0; sleep 1 }  # 1 = WNOHANG
      kill "KILL", -$pid; waitpid $pid, 0; exit 142 };
    alarm $limit; waitpid $pid, 0; alarm 0;
    exit($? & 127 ? 128 + ($? & 127) : $? >> 8)' "$flow_limit" maestro test "$1" \
    --format junit --output "$dest/report-$name.xml" --test-output-dir "$dest/maestro" \
    -e APP_ID="$app_id" \
    -e TROVE_TEST_EMAIL="$TROVE_TEST_EMAIL" -e TROVE_TEST_PASSWORD="$TROVE_TEST_PASSWORD" \
    >> "$RUNNER_TEMP/private/maestro-$platform.log" 2>&1
}
# The runner, not the app, failed: Maestro timed out (142), wrote no report, or lost the device (its driver died).
runner_failed() {  # <report> <maestro status>
  [ "$2" -eq 142 ] || [ ! -s "$1" ] || grep -q "DeviceUnreachableException\|Device became unreachable" "$1"
}
# Why a runner failure happened, without leaking anything from the app or the account: only the exception
# class names this attempt wrote to Maestro's private log (its messages can quote screen text, so they stay there).
: >> "$RUNNER_TEMP/private/maestro-$platform.log"
log_lines() { wc -l < "$RUNNER_TEMP/private/maestro-$platform.log" | tr -d ' '; }
runner_reason() {  # <maestro status> <log line the attempt started after>
  local classes
  classes="$(tail -n +"$(($2 + 1))" "$RUNNER_TEMP/private/maestro-$platform.log" \
    | grep -oE '([a-z][a-z0-9_]*\.)+[A-Z][A-Za-z0-9_$]*(Exception|Error|Timeout)' | sort -u | head -n 5 | paste -sd, - | sed 's/,/, /g')"
  if [ "$1" -eq 142 ]; then printf 'timed out after %s s' "$flow_limit"; else printf 'maestro exited %s' "$1"; fi
  [ -n "$classes" ] && printf '; %s' "$classes"
  return 0
}
fresh_device() {
  if [ "$platform" = ios ]; then
    # Anything left from the failed attempt: Maestro, its xcodebuild-run XCTest driver, a video recorder.
    pkill -f 'maestro\.cli' > /dev/null 2>&1 || true
    pkill -f 'xcodebuild.*maestro' > /dev/null 2>&1 || true
    pkill -f 'simctl io .*recordVideo' > /dev/null 2>&1 || true
    # A dead XCTest driver survives in a running simulator: restart it, drop the driver so Maestro
    # installs a fresh one, and reinstall the app.
    xcrun simctl shutdown trove-flows > /dev/null 2>&1 || true
    xcrun simctl boot trove-flows > /dev/null 2>&1 || true
    xcrun simctl bootstatus trove-flows -b > /dev/null 2>&1 || true
    xcrun simctl uninstall booted dev.mobile.maestro-driver-iosUITests.xctrunner > /dev/null 2>&1 || true
    xcrun simctl install booted "$app" >> "$RUNNER_TEMP/private/install.log" 2>&1 || true
    status_bar
    local i; for i in $(seq 1 30); do
      xcrun simctl get_app_container booted "$app_id" > /dev/null 2>&1 && return 0; sleep 2
    done
    echo "$platform: the app is not installed on the restarted simulator"
  else
    adb reconnect > /dev/null 2>&1 || true
    adb wait-for-device > /dev/null 2>&1 || true
  fi
}
# Android: the app's log for each flow (its process, plus the crash buffer), with the test account's email and
# password masked. It is sealed with the rest and published only to the private trove-renders.
logcat_start() { [ "$platform" = android ] && adb logcat -c > /dev/null 2>&1; return 0; }
logcat_save() {  # <flow name> <output dir>
  [ "$platform" = android ] || return 0
  local pid; pid="$(adb shell pidof "$app_id" 2> /dev/null | tr -d '\r' | awk '{print $1}')"
  {
    echo "--- crash buffer"; adb logcat -d -b crash -v threadtime 2> /dev/null
    if [ -n "$pid" ]; then echo "--- app (pid $pid)"; adb logcat -d -v threadtime --pid="$pid" 2> /dev/null
    else echo "--- app not running at the end of the flow"; fi
  } | TE="${TROVE_TEST_EMAIL:-}" TP="${TROVE_TEST_PASSWORD:-}" perl -pe '
      BEGIN { @s = grep { length } ($ENV{TE}, $ENV{TP}) }
      for my $x (@s) { s/\Q$x\E/[masked]/g }' | tail -c 2000000 > "$2/logcat-$1.log"
  return 0
}
# Failed flow report for a setup flow: a shard whose setup fails ran none of its own flows, and says so.
fail_report() {  # <flow stem> <report file>
  printf '<testsuite name="setup" tests="1" failures="1"><testcase name="%s (setup)"><failure message="setup failed"/></testcase></testsuite>\n' "$1" > "$2"
}
# A flow with no verdict (out of retries, or never reached because an earlier flow failed) is counted as skipped,
# so "N of M" covers every flow the shard was given, not only those that ran.
skip_report() {  # <flow stem> <why> <report file>
  printf '<testsuite name="skipped" tests="1" skipped="1"><testcase name="%s (%s)"><skipped message="%s"/></testcase></testsuite>\n' "$1" "$2" "$2" > "$3"
}
if [ -n "${FLOWS:-}" ]; then
  read -r -a names <<< "$FLOWS"
else
  names=(); for flow in "$src"/flows/[0-9]*.yaml; do names+=("$(basename "$flow" .yaml)"); done
fi
is_setup() { case " ${SETUP_FLOWS:-} " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
# iPhone: the first Maestro run on a newly booted simulator often hangs while its XCTest driver comes up
# (Dec 9: 01-sign-in timed out at 600 s on 2 of 3 shards on trove-app #747, and at 1200 s on both shards of
# trove-releases #68's check, then passed on a fresh device in 3-4 minutes). Take that first run on a flow
# that only opens the app, with a short limit; if it hangs, swap the device as a retry would. Not a result.
if [ "$platform" = ios ]; then
  warm="$RUNNER_TEMP/warmup"; mkdir -p "$warm/out"
  printf 'appId: %s\n---\n- launchApp\n' "$app_id" > "$warm/00-warmup.yaml"
  touch "$RUNNER_TEMP/private/maestro-$platform.log"
  began=$SECONDS; logged=$(log_lines); keep_limit=$flow_limit; flow_limit=240
  run_flow "$warm/00-warmup.yaml" "$warm/out"; warmed=$?
  if [ "$warmed" -eq 0 ]; then echo "$platform: driver warm-up passed ($((SECONDS - began)) s)"
  else echo "$platform: driver warm-up: $(runner_reason "$warmed" "$logged") after $((SECONDS - began)) s; using a fresh device"; fresh_device; fi
  flow_limit=$keep_limit
  cd "$out" || exit 0
fi
status=0; retried=0; reached=0
for name in "${names[@]}"; do
  reached=$((reached + 1))
  flow="$src/flows/$name.yaml"
  if is_setup "$name"; then dest="$setup_out"; else dest="$out"; fi
  if ! [[ "$name" =~ ^[0-9][A-Za-z0-9-]*$ ]] || [ ! -f "$flow" ]; then
    echo "$platform: $name: no such flow in this commit"; status=1
    [[ "$name" =~ ^[0-9][A-Za-z0-9-]*$ ]] && fail_report "$name" "$out/report-missing-$name.xml"
    break
  fi
  attempt=1
  while :; do
    began=$SECONDS; logged=$(log_lines)
    logcat_start
    run_flow "$flow" "$dest"; status=$?
    logcat_save "$name" "$dest"
    took=$((SECONDS - began))
    if ! runner_failed "$dest/report-$name.xml" "$status"; then
      if [ "$status" -eq 0 ]; then echo "$platform: $name: passed (attempt $attempt, $took s)"
      else echo "$platform: $name: flow failure (attempt $attempt, $took s, maestro exited $status): a step failed; see the report"; fi
      break
    fi
    # A timed-out attempt may leave a partial report; it is no verdict on the app.
    rm -f "$dest/report-$name.xml"
    if [ "$attempt" -gt "$flow_retries" ] || [ "$retried" -ge "$run_retries" ]; then
      echo "$platform: $name: runner failure (attempt $attempt, $took s, $(runner_reason "$status" "$logged")); no retries left, so this flow has no result"
      is_setup "$name" || skip_report "$name" "no result: the runner kept failing" "$out/report-noresult-$name.xml"
      break
    fi
    echo "$platform: $name: runner failure (attempt $attempt, $took s, $(runner_reason "$status" "$logged")); retrying on a fresh device"
    fresh_device
    attempt=$((attempt + 1)); retried=$((retried + 1))
  done
  if is_setup "$name"; then
    # Setup is no result of its own: drop it, but a failed one is recorded, since the shard's flows cannot run.
    if [ "$status" -ne 0 ]; then
      fail_report "$name" "$out/report-setup-$name.xml"; echo "$platform: setup flow $name failed, so the rest of this shard did not run"
      # Publish the failed setup's screenshots (the same flow's screenshots publish when it runs as a test),
      # so the failure can be read; its commands and logs stay private.
      (cd "$setup_out" && find maestro -type f -name '*.png' -exec cp --parents {} "$out/" \;) || true
    fi
    rm -f "$setup_out/report-$name.xml"
  fi
  # A flow that really failed, or a runner that kept failing, stops the run, as Maestro's continueOnFailure: false did.
  if [ "$status" -ne 0 ]; then break; fi
done
if [ "$status" -ne 0 ]; then
  for name in "${names[@]:$reached}"; do
    is_setup "$name" && continue
    [[ "$name" =~ ^[0-9][A-Za-z0-9-]*$ ]] || continue
    skip_report "$name" "not run: an earlier flow in this shard failed" "$out/report-notrun-$name.xml"
  done
fi
echo "$platform: maestro exited $status"
# Flow names only (each flow gets a folder when it starts), so a hang shows where it stopped.
for d in "$out"/maestro/*/*/; do [ -d "$d" ] && echo "$platform: started  $(basename "$d")"; done
python3 -I "$tools/check_account_plan.py" "$platform" || true
# The recordings that never film the password being typed; only these become clear previews at publish.
python3 -I "$tools/previewable.py" "$src/flows" > "$out/previewable${shard:+-$shard}.txt" || true
# Screenshots and recordings from the flows are written to the working directory.
exit 0
