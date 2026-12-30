"""Fetch the official Edits disk image for the macOS integration test."""
from html.parser import HTMLParser
from pathlib import Path
import shutil
import sys
from urllib.parse import urlsplit
from urllib.request import urlopen


class DownloadLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.disk_images = []

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href") or ""
        if tag == "a" and official_cdn(href) and urlsplit(href).path.endswith(".dmg"):
            self.disk_images.append(href)


def official_cdn(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").endswith(".fbcdn.net")


def main(destination):
    links = DownloadLinks()
    with urlopen("https://edits.instagram.com/", timeout=30) as page:
        links.feed(page.read(2_000_000).decode("utf-8"))
    if not links.disk_images:
        raise SystemExit("Meta's Edits site did not expose a Mac download.")
    with urlopen(links.disk_images[0], timeout=45) as download:
        if not official_cdn(download.geturl()):
            raise SystemExit("The Edits download redirected outside Meta's CDN.")
        with destination.open("wb") as output:
            shutil.copyfileobj(download, output)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
