"""Tests for tools/plan_flows.py and the shard merge in tools/renders.py: python3 -I -m unittest discover -s tools"""
import argparse
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plan_flows as pf  # noqa: E402
import renders  # noqa: E402

FILES = ["01-sign-in.yaml", "02-import-and-collect.yaml", "03-view-recipe.yaml", "04-add-to-meal-plan.yaml",
         "05-stock-grocery-item.yaml", "05b-notification-settings.yaml", "05c-notifications-screen.yaml",
         "05d-save-stays-on-recipe.yaml", "05e-step-photos.yaml", "05f-filters.yaml", "06-plates.yaml",
         "06-google-sign-in.yaml"]
FILES = [f[:-5] for f in FILES]
INFO = pf.load_info()
TABLE = pf.load_map(INFO)


def plan(platform, flows="affected", changed=None, pool=True, files=FILES):
    args = argparse.Namespace(flows=flows, pool=pool, lane=2, max_shards=3 if pool else 1, min_gain=120)
    return pf.plan_platform(platform, args, files, INFO, TABLE, changed)


def owned(result):
    return sorted(k for s in result["shards"] for k in s["owned"])


class Selection(unittest.TestCase):
    def test_all_runs_every_flow_once(self):
        for p in pf.PLATFORMS:
            r = plan(p, "all")
            self.assertEqual(owned(r), sorted(pf.key_of(f) for f in FILES))

    def test_recording_flows_run_only_by_name(self):
        files = FILES + ["90-rec-kaia-import"]
        every = sorted(pf.key_of(f) for f in FILES)
        self.assertEqual(owned(plan("ios", "all", files=files)), every)
        self.assertEqual(owned(plan("ios", changed=["flows/90-rec-kaia-import.yaml"], files=files)), every)
        r = plan("ios", "rec-kaia-import", files=files)
        self.assertEqual(owned(r), ["rec-kaia-import"])
        self.assertEqual(r["shards"][0]["run"], ["sign-in", "rec-kaia-import"])

    def test_prerequisites_run_first_and_are_not_reported(self):
        r = plan("ios", changed=["Munch/PlateViews.swift"])
        self.assertEqual(owned(r), ["plates"])
        self.assertEqual(r["shards"][0]["run"], ["sign-in", "import-and-collect", "add-to-meal-plan", "plates"])
        self.assertEqual(r["shards"][0]["setup"], ["sign-in", "import-and-collect", "add-to-meal-plan"])

    def test_android_change_skips_ios(self):
        self.assertEqual(plan("ios", changed=["android/app/src/main/java/com/x/Plates.kt"])["shards"], [])
        self.assertEqual(owned(plan("android", changed=["android/app/src/main/java/com/x/Plates.kt"])), ["plates"])

    def test_shared_and_unmapped_run_everything(self):
        every = sorted(pf.key_of(f) for f in FILES)
        for path in ["flows/01-sign-in.yaml", "Munch/AuthService.swift", "Munch.xcodeproj/project.pbxproj",
                     "docs/design/tokens.json", "Munch/SomethingNew.swift", "supabase/migrations/1.sql", "README.md.bak"]:
            self.assertEqual(owned(plan("ios", changed=[path])), every, path)

    def test_unrelated_files_run_nothing(self):
        for changed in (["docs/a/b.png", "README.md", "web/src/app/page.tsx", "services/video-resolver/app/x.py"], []):
            self.assertEqual(plan("ios", changed=changed)["shards"], [])
            self.assertEqual(plan("android", changed=changed)["shards"], [])

    def test_no_diff_runs_everything(self):
        self.assertEqual(len(owned(plan("ios", changed=None))), len(FILES))

    def test_explicit_names(self):
        self.assertEqual(owned(plan("ios", "plates, filters")), ["filters", "plates"])
        with self.assertRaises(SystemExit):
            plan("ios", "nope")

    def test_renamed_flow_keeps_its_key(self):
        files = [f.replace("06-plates", "05g-plates") for f in FILES]
        self.assertIn("plates", owned(plan("ios", "all", files=files)))

    def test_unknown_flow_needs_a_recipe(self):
        r = plan("ios", "all", files=FILES + ["05z-brand-new"])
        self.assertEqual(r["unknown"], ["brand-new"])
        shard = next(s for s in r["shards"] if "brand-new" in s["owned"])
        self.assertIn("import-and-collect", shard["run"])


CURRENT = ["00-onboarding-first-screen", "01-sign-in", "02-import-and-collect", "03-view-recipe", "04-add-to-meal-plan",
           "05-stock-grocery-item", "05b-notification-settings", "05c-notifications-screen", "05d-save-stays-on-recipe",
           "05e-step-photos", "05f-filters", "05g-browse-by-cuisine", "05g-import-card", "05g-import-loading",
           "05g-plates", "05g-review-photo", "05h-share-to-trove", "05i-tap-to-rate", "05j-composer-photos",
           "05k-push-opens-recipe", "07-onboarding", "08-first-screen", "99-google-sign-in"]  # trove-app, Dec 9


class CurrentFlows(unittest.TestCase):
    def test_every_current_flow_has_a_row_and_runs_once(self):
        for p in pf.PLATFORMS:
            r = plan(p, "all", files=CURRENT)
            self.assertEqual(r["unknown"], [])
            self.assertEqual(owned(r), sorted(pf.key_of(f) for f in CURRENT))

    def test_sign_out_flows_run_last(self):
        for p in pf.PLATFORMS:
            for s in plan(p, "all", files=CURRENT)["shards"]:
                lasts = [k for k in s["run"] if INFO[k].last]
                self.assertEqual(s["run"][len(s["run"]) - len(lasts):], lasts)


class Shards(unittest.TestCase):
    def test_order_respects_needs_and_signs_out_last(self):
        for p in pf.PLATFORMS:
            for s in plan(p, "all")["shards"]:
                run = s["run"]
                for k in run:
                    for need in INFO[k].needs[p]:
                        self.assertLess(run.index(need), run.index(k), (p, k))
                if "google-sign-in" in run:
                    self.assertEqual(run[-1], "google-sign-in")

    def test_balanced_and_three_accounts_of_the_lane(self):
        r = plan("ios", "all")
        self.assertEqual([s["account"] for s in r["shards"]], [4, 5, 6])
        secs = [s["secs"] for s in r["shards"]]
        self.assertLess(max(secs) - min(secs), 150)
        self.assertLess(max(secs), 1000)

    def test_fallback_is_one_shard_on_the_single_account(self):
        r = plan("ios", "all", pool=False)
        self.assertEqual(len(r["shards"]), 1)
        self.assertEqual((r["shards"][0]["account"], r["shards"][0]["label"], r["shards"][0]["setup"]), (0, "", []))
        self.assertEqual(r["shards"][0]["flows"].split(), FILES[:10] + ["06-plates", "06-google-sign-in"])

    def test_small_selection_stays_on_one_shard(self):
        self.assertEqual(len(plan("ios", changed=["Munch/PlateViews.swift"])["shards"]), 1)

    def test_lane_accounts(self):
        args = argparse.Namespace(flows="all", pool=True, lane=1, max_shards=3, min_gain=120)
        r = pf.plan_platform("android", args, FILES, INFO, TABLE, None)
        self.assertTrue(all(1 <= s["account"] <= 3 for s in r["shards"]))


class Tables(unittest.TestCase):
    def test_globs(self):
        m = lambda g, p: bool(pf.glob_regex(g).match(p))
        self.assertTrue(m("android/**/Plate*.kt", "android/app/src/main/java/a/b/PlateSheet.kt"))
        self.assertTrue(m("**/*.md", "README.md"))
        self.assertTrue(m("**/*.md", "a/b/c.md"))
        self.assertFalse(m("Munch/*.swift", "Munch/a/b.swift"))
        self.assertTrue(m("docs/**", "docs/a/b.png"))

    def test_every_row_reaches_a_known_flow_or_everything(self):
        self.assertTrue(TABLE)  # load_map exits on a flow with no row


class Merge(unittest.TestCase):
    def test_shards_of_a_platform_become_one_report_in_file_order(self):
        a = {"platform": "ios", "flows": [{"flow": "Plates", "result": "passed", "file": "06-plates"}]}
        b = {"platform": "ios", "flows": [{"flow": "Sign in", "result": "passed", "file": "01-sign-in"}]}
        c = {"platform": "android", "flows": [{"flow": "Sign in", "result": "failed", "file": "01-sign-in"}]}
        merged = renders.merge_shards([a, b, c])
        self.assertEqual([m["platform"] for m in merged], ["android", "ios"])
        self.assertEqual([f["flow"] for f in merged[1]["flows"]], ["Sign in", "Plates"])


if __name__ == "__main__":
    unittest.main()
