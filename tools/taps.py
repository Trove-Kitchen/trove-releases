"""The taps and swipes of a recording flow (90-rec-*.yaml), as times into its recording and points on the screen.

Editors who add a hand or a finger to a recording need to know where and when each touch landed, and the
simulator draws no touch markers. Maestro logs each touch it makes ("Tapping at (x, y)", "Swiping DOWN from
point: Point(x=.., y=..)", "Swiping UP on element: ... bounds=Bounds(...)") with the time of day, and logs
"Starting screen recording" when a recording starts. This reads that log and writes JSON:

  {"screen": {"width": 402, "height": 874, "unit": "pt"}, "recordings": [{"start": "hh:mm:ss.mmm",
   "touches": [{"time_s": 3.42, "kind": "tap", "x": 201, "y": 660, "fx": 0.5, "fy": 0.7551}, ...]}]}

Only numbers leave the log: Maestro's log also quotes screen text and typed text, so it stays private on the
runner. Times are from the log line, so they lead the touch by the few milliseconds Maestro takes to send it,
and the recorder starts a fraction of a second after its log line.

Run on the device runner: python3 -I tools/taps.py <maestro.log> <screen width> <screen height> > taps.json
"""
import json
import re
import sys

LINE = re.compile(r"^(\d\d):(\d\d):(\d\d)\.(\d{3}) ")
START = re.compile(r"Starting screen recording$")
STOP = re.compile(r"Stopping screen recording$")
TAP = re.compile(r"(?:Tapping|Try tapping) at \((-?\d+), (-?\d+)\)")
SWIPE_POINT = re.compile(r"Swiping ([A-Z]+) from point: Point\(x=(-?\d+), y=(-?\d+)\)")
SWIPE_ELEMENT = re.compile(r"Swiping ([A-Z]+) on element: .*bounds=Bounds\(x=(-?\d+), y=(-?\d+), width=(\d+), height=(\d+)\)\)\s*$")
SWIPE_CENTER = re.compile(r"Swiping ([A-Z]+) from center")


def seconds(m: re.Match) -> float:
    h, mi, s, ms = (int(g) for g in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000


def touches(lines, width: int, height: int) -> list[dict]:
    recordings, current, start = [], None, 0.0
    for line in lines:
        stamp = LINE.match(line)
        if not stamp:
            continue
        t = seconds(stamp)
        if START.search(line):
            if current is None:  # Maestro logs the start twice
                start = t
                current = {"start": line[:12], "touches": []}
                recordings.append(current)
            continue
        if STOP.search(line):
            current = None
            continue
        if current is None:
            continue
        point = kind = direction = None
        if m := TAP.search(line):
            kind, point = "tap", (int(m[1]), int(m[2]))
        elif m := SWIPE_POINT.search(line):
            kind, direction, point = "swipe", m[1], (int(m[2]), int(m[3]))
        elif m := SWIPE_ELEMENT.search(line):
            x, y, w, h = (int(g) for g in m.groups()[1:])
            kind, direction, point = "swipe", m[1], (x + w // 2, y + h // 2)
        elif m := SWIPE_CENTER.search(line):
            kind, direction, point = "swipe", m[1], (width // 2, height // 2)
        if kind is None:
            continue
        elapsed = t - start if t >= start else t + 86400 - start  # past midnight
        touch = {"time_s": round(elapsed, 3), "kind": kind, "x": point[0], "y": point[1],
                 "fx": round(point[0] / width, 4), "fy": round(point[1] / height, 4)}
        if direction:
            touch["direction"] = direction.lower()
        current["touches"].append(touch)
    return recordings


def main(argv: list[str]) -> None:
    if len(argv) != 4:
        sys.exit(__doc__)
    width, height = int(argv[2]), int(argv[3])
    with open(argv[1], errors="replace") as f:
        found = touches(f, width, height)
    json.dump({"screen": {"width": width, "height": height, "unit": "pt"},
               "timing": "approximate: times come from the test log, which can run several seconds ahead of the video; check against the frames",
               "recordings": found}, sys.stdout, indent=1)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main(sys.argv)
