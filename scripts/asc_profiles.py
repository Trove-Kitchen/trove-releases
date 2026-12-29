#!/usr/bin/env python3
"""Fetch, or create when none is valid, the App Store provisioning profile for each bundle id,
through the App Store Connect API (ios-testflight.yml).

Why: a capability change on an App ID (App Attest on ade-studios.Munch-RKCK) invalidates every
profile for it, and the profiles stored as repository secrets can't be refreshed from a run. So
each run asks Apple for an ACTIVE App Store profile that includes the installed distribution
certificate and expires more than 7 days out, and creates one if there is none.

Usage: asc_profiles.py OUT_DIR CERT_SHA1 KIND=bundle.id [KIND=bundle.id ...]
Env:   KEY_ID, ISSUER_ID, APPLE_KEY_PATH (the API key the workflow already writes).
Writes OUT_DIR/KIND.mobileprovision for each bundle id it could serve. Any failure for a bundle
id leaves no file, and the workflow falls back to that bundle's stored profile. Prints names,
states and HTTP statuses only: never the key, the token or profile contents.
"""
import base64, datetime, hashlib, json, os, sys, time, urllib.error, urllib.request

import jwt  # PyJWT (with cryptography), installed by the workflow step

API = "https://api.appstoreconnect.apple.com/v1"


def token():
    with open(os.environ["APPLE_KEY_PATH"], "rb") as f:
        key = f.read()
    now = int(time.time())
    return jwt.encode({"iss": os.environ["ISSUER_ID"], "iat": now, "exp": now + 900, "aud": "appstoreconnect-v1"},
                      key, algorithm="ES256", headers={"kid": os.environ["KEY_ID"], "typ": "JWT"})


TOKEN = None


def call(method, path, body=None):
    url = path if path.startswith("https://") else API + path
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            errs = json.loads(e.read()).get("errors", [])
            detail = "; ".join(f"{x.get('code')}: {x.get('detail', '')[:160]}" for x in errs)
        except Exception:
            pass
        raise RuntimeError(f"{method} {path.split('?')[0]} -> HTTP {e.code} {detail}") from None


def pages(path):
    while path:
        page = call("GET", path)
        yield from page.get("data", [])
        path = page.get("links", {}).get("next")


def main():
    global TOKEN
    out, cert_sha1, pairs = sys.argv[1], sys.argv[2].lower(), sys.argv[3:]
    os.makedirs(out, exist_ok=True)
    TOKEN = token()
    certs = [c for c in pages("/certificates?filter[certificateType]=DISTRIBUTION,IOS_DISTRIBUTION&limit=200")
             if hashlib.sha1(base64.b64decode(c["attributes"].get("certificateContent") or "")).hexdigest() == cert_sha1]
    if not certs:
        print("The installed distribution certificate is not in App Store Connect; using the stored profiles.")
        return
    cert_id = certs[0]["id"]
    soon = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)
    for pair in pairs:
        kind, bundle = pair.split("=", 1)
        try:
            ids = [b for b in pages(f"/bundleIds?filter[identifier]={bundle}&filter[platform]=IOS&limit=200")
                   if b["attributes"]["identifier"] == bundle]
            if not ids:
                print(f"{kind}: no bundle id {bundle} in the portal; using the stored profile.")
                continue
            bundle_id = ids[0]["id"]
            chosen = None
            for p in pages(f"/bundleIds/{bundle_id}/profiles?limit=200"):
                a = p["attributes"]
                if a.get("profileType") != "IOS_APP_STORE" or a.get("profileState") != "ACTIVE":
                    continue
                expires = datetime.datetime.fromisoformat(a["expirationDate"].replace("Z", "+00:00"))
                if expires < soon:
                    continue
                if cert_id not in [c["id"] for c in pages(f"/profiles/{p['id']}/certificates?limit=200")]:
                    continue
                chosen = p
                break
            if chosen is None:
                name = f"Trove CI {bundle} {datetime.datetime.now(datetime.timezone.utc):%Y%m%d%H%M}"
                chosen = call("POST", "/profiles", {"data": {
                    "type": "profiles",
                    "attributes": {"name": name, "profileType": "IOS_APP_STORE"},
                    "relationships": {
                        "bundleId": {"data": {"type": "bundleIds", "id": bundle_id}},
                        "certificates": {"data": [{"type": "certificates", "id": cert_id}]},
                    }}})["data"]
                print(f"{kind}: created App Store profile '{name}'.")
            else:
                print(f"{kind}: using active App Store profile '{chosen['attributes']['name']}'.")
            with open(os.path.join(out, f"{kind}.mobileprovision"), "wb") as f:
                f.write(base64.b64decode(chosen["attributes"]["profileContent"]))
        except Exception as e:  # noqa: BLE001 — any failure falls back to the stored profile
            print(f"{kind}: {e}; using the stored profile.")


if __name__ == "__main__":
    main()
