# Trove Social

Prepare a vertical video master for editing or review. The handoff contains the original MP4 and a manifest with its dimensions, frame rate, audio and video codecs, duration, and SHA-256 checksum.

```sh
python3 tools/trove-social/social.py prepare /path/to/reel.mp4 /path/to/new-handoff
```

On an Apple Silicon Mac, open the official Edits app for the final editing pass.

```sh
python3 tools/trove-social/social.py open-edits --app /Applications/Edits.app
```

The macOS integration job builds a synthetic reel, validates its handoff, then downloads Edits from Meta and tests the launch helper. The job captures the initial window when the runner permits screen capture. Treat a running process as a launch check. The sign-in screen requires visual verification and account sign-in happens on a user-controlled device.
