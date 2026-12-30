# Trove Social

Prepare a vertical video master for editing or review. The handoff contains the original MP4 and a manifest with its dimensions, frame rate, audio and video codecs, duration, and SHA-256 checksum.

```sh
python3 tools/trove-social/social.py prepare /path/to/reel.mp4 /path/to/new-handoff
```

On an Apple Silicon Mac, open the official Edits app for the final editing pass.

```sh
python3 tools/trove-social/social.py open-edits --app /Applications/Edits.app
```

The macOS integration job tests the launch helper against the Edits installer from Meta and validates a handoff containing a synthetic reel. It records the app version and whether the process stays running. Edits uses short-lived codes and QR codes to sign in, so inspect that screen on a user-controlled device.

The automation probe checks whether Edits exports an AppleScript dictionary and whether the runner can read its accessibility windows or post input events. It runs against the signed-out app and records capability results in the job log.
