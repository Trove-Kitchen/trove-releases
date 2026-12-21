"""Tests for tools/report.py screens and plan_flows.pr_flows: python3 -I -m unittest discover -s tools"""
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plan_flows as pf  # noqa: E402
import report  # noqa: E402

COMMIT = "a" * 40
RUN = "device-tests/2026-12-19-aabbe5e7231d"
FLOWS = {"Sign in": "01-sign-in", "View a recipe": "03-view-recipe", "Sort and filter": "05f-filters"}


def listing(per_flow: dict[str, int], platforms=("android", "ios")) -> dict:
    shots = [{"platform": p, "path": f"{RUN}/{p}/maestro/2026-12-19_103047/{name}/takeScreenshot/{i:02d}-shot.png"}
             for name, n in per_flow.items() for p in platforms for i in range(n)]
    return {"commit": COMMIT, "shots": shots, "flows": {p: FLOWS for p in platforms}}


def run(data: dict, *affected: str) -> str:
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d, "screens.json"), Path(d, "screens.md")
        src.write_text(json.dumps(data))
        with redirect_stdout(io.StringIO()):
            report.screens(str(src), str(out), *affected)
        return out.read_text()


def images(md: str) -> int:
    return md.count("<img ")


class Screens(unittest.TestCase):
    def test_only_the_pull_requests_flows_are_inlined(self):
        md = run(listing({"Sign in": 2, "View a recipe": 3, "Sort and filter": 1}), "view-recipe")
        self.assertEqual(images(md), 6)
        self.assertIn("**View a recipe** (`view-recipe`)", md)
        self.assertNotIn("Sign%20in", md)
        self.assertIn(f"[6 more screenshots from other flows](https://github.com/Trove-Kitchen/trove-renders/tree/{COMMIT}/{RUN})", md)

    def test_cap_links_the_rest(self):
        md = run(listing({"Sign in": 10, "View a recipe": 10, "Sort and filter": 10}), "sign-in,view-recipe filters")
        self.assertEqual(images(md), report.MAX_INLINE)
        self.assertIn("[30 more screenshots from this pull request's flows]", md)
        self.assertIn("over the 30-image limit", md)
        self.assertNotIn("from other flows", md)

    def test_no_affected_flow_is_one_link(self):
        md = run(listing({"Sign in": 2, "View a recipe": 1}), "")
        self.assertEqual(images(md), 0)
        self.assertIn(f"affects none of this run's flows: [6 screenshots from other flows](https://github.com/Trove-Kitchen/trove-renders/tree/{COMMIT}/{RUN}).", md)

    def test_unknown_flows_count_every_flow_capped(self):
        md = run(listing({"Sign in": 20, "View a recipe": 1}))
        self.assertEqual(images(md), report.MAX_INLINE)
        self.assertIn("[12 more screenshots from this pull request's flows]", md)

    def test_name_without_a_stem_falls_back_to_its_slug(self):
        data = listing({"Sign in": 1})
        data["flows"] = {}
        self.assertEqual(images(run(data, "sign-in")), 2)

    def test_unsafe_paths_and_keys_are_dropped(self):
        data = listing({"Sign in": 1})
        data["shots"].append({"platform": "ios", "path": f"{RUN}/ios/maestro/x/Sign in/takeScreenshot/a\"b.png"})
        data["shots"].append({"platform": "ios", "path": f"{RUN}/../ios/maestro/x/Sign in/takeScreenshot/c.png"})
        md = run(data, "sign-in $(x)")
        self.assertEqual(images(md), 2)
        self.assertNotIn('a"b', md)
        self.assertNotIn("..", md)

    def test_image_urls_are_raw_blobs_of_the_commit(self):
        md = run(listing({"Sign in": 1}), "sign-in")
        for url in re.findall(r'src="([^"]+)"', md):
            self.assertTrue(url.startswith(f"https://github.com/Trove-Kitchen/trove-renders/blob/{COMMIT}/{RUN}/"))
            self.assertTrue(url.endswith("?raw=true"))

    def test_no_commit_posts_nothing(self):
        data = listing({"Sign in": 1})
        data["commit"] = "main"
        self.assertEqual(run(data, "sign-in"), "")


class PullRequestFlows(unittest.TestCase):
    FILES = ["01-sign-in", "02-import-and-collect", "03-view-recipe", "05f-filters"]

    def setUp(self):
        self.info = pf.load_info()
        self.table = pf.load_map(self.info)

    def test_without_a_diff_it_is_unknown(self):
        self.assertIsNone(pf.pr_flows("both", self.FILES, self.info, self.table, None))

    def test_a_shared_change_is_every_flow(self):
        self.assertEqual(pf.pr_flows("both", self.FILES, self.info, self.table, ["flows/01-sign-in.yaml"]),
                         sorted(pf.key_of(f) for f in self.FILES))

    def test_no_changes_is_no_flow(self):
        self.assertEqual(pf.pr_flows("both", self.FILES, self.info, self.table, []), [])


if __name__ == "__main__":
    unittest.main()
