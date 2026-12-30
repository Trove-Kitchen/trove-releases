"""Prepare a Trove reel for handoff and open Edits on a supported Mac."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time


EDITS_ID = "com.burbn.basel.mac"


def inspect_reel(path):
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(path),
    ]))
    streams = probe["streams"]
    videos = [stream for stream in streams if stream["codec_type"] == "video"]
    audios = [stream for stream in streams if stream["codec_type"] == "audio"]
    if len(videos) != 1 or len(audios) != 1:
        raise ValueError("Expected one picture track and one sound track.")

    video, audio = videos[0], audios[0]
    width, height = video["width"], video["height"]
    if width * 16 != height * 9 or video.get("sample_aspect_ratio", "1:1") != "1:1":
        raise ValueError("Expected a square-pixel 9:16 video.")
    if video["codec_name"] != "h264" or audio["codec_name"] != "aac":
        raise ValueError("Expected H.264 picture with AAC sound.")
    duration = float(probe["format"]["duration"])
    if duration <= 0:
        raise ValueError("The clip has no playable duration.")
    return {
        "dimensions": [width, height],
        "frame_rate": video["avg_frame_rate"],
        "duration_seconds": duration,
        "picture_codec": video["codec_name"],
        "sound_codec": audio["codec_name"],
    }


def prepare_handoff(source, destination):
    if source.suffix.lower() != ".mp4":
        raise ValueError("The handoff master must be an MP4.")
    if destination.exists():
        raise ValueError(f"Handoff destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="trove-social-", dir=destination.parent) as work:
        staged = Path(work) / "handoff"
        staged.mkdir()
        copy = staged / source.name
        shutil.copyfile(source, copy)
        manifest = inspect_reel(copy)
        with copy.open("rb") as stream:
            manifest["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        manifest["file"] = copy.name
        (staged / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        staged.rename(destination)
    return manifest


def open_edits(app):
    if sys.platform != "darwin":
        raise ValueError("Edits must be opened on a Mac.")
    with (app / "Contents" / "Info.plist").open("rb") as stream:
        bundle = plistlib.load(stream)
    if bundle.get("CFBundleIdentifier") != EDITS_ID:
        raise ValueError("The bundle is not Meta Edits.")
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    subprocess.run([
        "codesign", "--verify", "--strict",
        "-R", f'=anchor apple generic and identifier "{EDITS_ID}"', str(app),
    ], check=True)
    subprocess.run(["open", "-a", str(app)], check=True)

    time.sleep(10)
    query = subprocess.run(
        ["pgrep", "-x", bundle["CFBundleExecutable"]], capture_output=True, text=True,
    )
    if query.returncode != 0:
        raise ValueError("macOS accepted the launch, but Edits was not running after 10 seconds.")
    return {
        "bundle_id": EDITS_ID,
        "version": bundle["CFBundleShortVersionString"],
        "process_alive_after_seconds": 10,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="Validate and package a vertical master.")
    prepare.add_argument("source", type=Path)
    prepare.add_argument("destination", type=Path)
    edits = commands.add_parser("open-edits", help="Verify and launch an Edits installation.")
    edits.add_argument("--app", type=Path, default=Path("/Applications/Edits.app"))
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            result = prepare_handoff(args.source, args.destination)
        else:
            result = open_edits(args.app.resolve())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
