"""The next unused build number for Trove on a store (release-cut.yml).

    store_numbers.py ios       highest CFBundleVersion App Store Connect has for the version in
                               VERSION (e.g. 1.2), plus one. Apple wants build numbers unique and
                               rising within a version; an older version's numbers don't count
    store_numbers.py android   highest versionCode Play has seen (any bundle, APK or track), plus one

Read-only: the Play edit it opens is deleted unused. Prints the numbers only and writes
`next=<n>` to GITHUB_OUTPUT. Keys come from the environment (trove-testflight: KEY_ID,
ISSUER_ID, KEY_P8; trove-android: TROVE_PLAY_SERVICE_ACCOUNT_JSON) and are never printed.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BUNDLE_ID = "ade-studios.Munch-RKCK"
PACKAGE = "com.adestudios.trove"


def ios() -> int:
    import jwt  # PyJWT with cryptography

    def call(path: str, query: dict) -> dict:
        now = int(time.time())
        token = jwt.encode({"iss": os.environ["ISSUER_ID"], "iat": now, "exp": now + 600,
                            "aud": "appstoreconnect-v1"}, os.environ["KEY_P8"], algorithm="ES256",
                           headers={"kid": os.environ["KEY_ID"], "typ": "JWT"})
        url = "https://api.appstoreconnect.apple.com" + path + "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            sys.exit(f"App Store Connect {path.split('/')[2]}: {e.code}")

    apps = call("/v1/apps", {"filter[bundleId]": BUNDLE_ID})["data"]
    if not apps:
        sys.exit("No App Store Connect app with Trove's bundle id")
    version = os.environ.get("VERSION", "")
    if not version.replace(".", "").isdigit():
        sys.exit("VERSION must be the marketing version, e.g. 1.2")
    builds = call("/v1/builds", {"filter[app]": apps[0]["id"], "filter[preReleaseVersion.version]": version,
                                 "sort": "-uploadedDate", "limit": "200", "fields[builds]": "version"})["data"]
    numbers = [int(b["attributes"]["version"]) for b in builds if b["attributes"]["version"].isdigit()]
    return max(numbers, default=0)


def android() -> int:
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_info(
        json.loads(os.environ["TROVE_PLAY_SERVICE_ACCOUNT_JSON"]),
        scopes=["https://www.googleapis.com/auth/androidpublisher"])
    play = AuthorizedSession(creds)
    api = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{PACKAGE}"

    def get(path: str) -> dict:
        r = play.get(f"{api}/edits/{edit}/{path}", timeout=60)
        if r.status_code >= 300:
            sys.exit(f"Play refused listing {path} ({r.status_code})")
        return r.json()

    r = play.post(f"{api}/edits", json={}, timeout=60)
    if r.status_code >= 300:
        sys.exit(f"Play refused opening an edit ({r.status_code})")
    edit = r.json()["id"]
    try:
        codes = [int(b["versionCode"]) for b in get("bundles").get("bundles", [])]
        codes += [int(a["versionCode"]) for a in get("apks").get("apks", [])]
        for track in get("tracks").get("tracks", []):
            for release in track.get("releases", []):
                codes += [int(c) for c in release.get("versionCodes", [])]
    finally:
        play.delete(f"{api}/edits/{edit}", timeout=60)
    return max(codes, default=0)


if __name__ == "__main__":
    store = sys.argv[1] if len(sys.argv) == 2 else ""
    if store not in ("ios", "android"):
        sys.exit(__doc__)
    highest = ios() if store == "ios" else android()
    what = f"build number on App Store Connect for {os.environ['VERSION']}" if store == "ios" else "version code on Play"
    print(f"Highest {what}: {highest}")
    print(f"Next: {highest + 1}")
    with open(os.environ.get("GITHUB_OUTPUT", "/dev/stdout"), "a", encoding="utf-8") as f:
        f.write(f"next={highest + 1}\n")
