"""Headless smoke tests for the Streamlit UI (streamlit.testing.AppTest).

Each test points the app at a temporary data directory so real data is untouched.
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


class AppUITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["VENDORCHECK_DATA_DIR"] = self.tmp
        self.at = AppTest.from_file(APP, default_timeout=60)
        self.at.session_state["speed"] = "Instant"

    def tearDown(self):
        os.environ.pop("VENDORCHECK_DATA_DIR", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def db(self):
        return json.loads((Path(self.tmp) / "vendorcheck_db.json").read_text(encoding="utf-8"))

    def button(self, label):
        return next(b for b in self.at.button if label in b.label)

    def test_start_screen_renders(self):
        self.at.run()
        self.assertFalse(self.at.exception)
        self.assertTrue(any("Watch a live run" in m.value for m in self.at.markdown))

    def test_live_run_of_sample_persists_and_shows_every_step(self):
        self.at.run()
        self.at.selectbox(key="home_sample").select("Duplicate bank account collision (fraud block)").run()
        self.button("Run this scenario live").click().run()
        self.assertFalse(self.at.exception)
        live = self.at.session_state["live"]
        self.assertTrue(live["done"])
        self.assertEqual(len(live["steps"]), 12)
        self.assertEqual(live["out"]["status"], "REJECTED")
        db = self.db()
        self.assertEqual(len(db["subs"]), 1)
        self.assertEqual(len(db["audit"]), 3)
        # Re-rendering the finished run must not file it again.
        self.at.run()
        self.assertEqual(len(self.db()["audit"]), 3)

    def test_form_submission_queue_detail_and_override(self):
        self.at.run()
        self.button("Start a new submission").click().run()
        self.at.selectbox(key="sample").select("Clean vendor (auto-approved)").run()
        self.button("Run validation").click().run()
        self.assertFalse(self.at.exception)
        self.assertEqual(self.at.session_state["live"]["out"]["status"], "APPROVED")
        sid = self.at.session_state["live"]["out"]["sid"]
        self.assertEqual(len(self.db()["registry"]["bank"]), 1)

        self.button("Open full review").click().run()
        self.assertFalse(self.at.exception)
        self.at.text_area(key=f"ov_why_{sid}").input("Sanctions screening hit found manually").run()
        self.at.selectbox(key=f"ov_status_{sid}").select("REJECTED").run()
        self.at.button(key=f"ov_apply_{sid}").click().run()
        self.assertFalse(self.at.exception)
        db = self.db()
        self.assertEqual(db["subs"][sid]["status"], "REJECTED")
        self.assertEqual(db["registry"]["bank"], {}, "overriding away from APPROVED must unregister the vendor")

    def test_resubmitting_an_approved_vendor_does_not_flag_itself(self):
        self.at.run()
        self.button("Start a new submission").click().run()
        self.at.selectbox(key="sample").select("Clean vendor (auto-approved)").run()
        self.at.text_input(key="new_id").input("VC-TEST-1").run()
        self.button("Run validation").click().run()
        self.button("Open full review").click().run()
        self.button("Edit & resubmit").click().run()
        self.at.text_input(key="new_address").input("99 New Road, Bengaluru").run()
        self.button("Run validation").click().run()
        self.assertFalse(self.at.exception)
        out = self.at.session_state["live"]["out"]
        self.assertEqual(out["n"], 2)
        self.assertEqual(out["status"], "APPROVED", [i["code"] for i in out["issues"]])

    def test_demo_seed_and_all_views_render(self):
        self.at.run()
        self.button("Load 5 demo vendors").click().run()
        self.assertFalse(self.at.exception)
        self.assertEqual(len(self.db()["subs"]), 5)
        for view in ("Queue", "Master", "Audit", "New", "Live", "Home"):
            self.at.session_state["view"] = view
            self.at.run()
            self.assertFalse(self.at.exception, view)

    def test_replay_is_a_dry_run(self):
        self.at.run()
        self.button("Load 5 demo vendors").click().run()
        before = len(self.db()["audit"])
        self.at.session_state["open_id"] = "VC-2026-0412"
        self.at.run()
        self.button("Replay live").click().run()
        self.assertFalse(self.at.exception)
        live = self.at.session_state["live"]
        self.assertTrue(live["done"])
        self.assertEqual([s["state"] for s in live["steps"][-2:]], ["skip", "skip"])
        self.assertEqual(len(self.db()["audit"]), before)


if __name__ == "__main__":
    unittest.main()
