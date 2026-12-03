import ast
import copy
import json
import unittest
from pathlib import Path

import vendor_onboarding as engine


def _load_app_helpers():
    src = Path(__file__).resolve().parent.parent / "app.py"
    tree = ast.parse(src.read_text(encoding="utf-8"), filename=str(src))
    wanted = {"CHECKS", "KEYS", "rule_of", "digest", "chain_ok"}
    ns = {"json": json, "hashlib": __import__("hashlib")}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(src), "exec"), ns)
        elif isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if any(name in wanted for name in targets):
                exec(compile(ast.Module(body=[node], type_ignores=[]), str(src), "exec"), ns)
    return ns


class VendorOnboardingTests(unittest.TestCase):
    def setUp(self):
        self._orig_bank = copy.deepcopy(engine.REGISTRY["bank"])
        self._orig_tax = copy.deepcopy(engine.REGISTRY["tax"])
        engine.HISTORY.clear()
        engine.AUDIT.clear()

    def tearDown(self):
        engine.REGISTRY["bank"] = self._orig_bank
        engine.REGISTRY["tax"] = self._orig_tax
        engine.HISTORY.clear()
        engine.AUDIT.clear()

    def test_happy_path_approved(self):
        res = engine.process(engine.base())
        self.assertEqual(res["status"], "APPROVED")
        codes = {i["code"] for i in res["reasons"]}
        self.assertEqual(codes, {"NAME_MATCH"})
        self.assertIn("approved", res["vendor_message"].lower())

    def test_invalid_email_flagged(self):
        res = engine.process(engine.base(contact_email="not-an-email"))
        self.assertEqual(res["status"], "PENDING")
        codes = {i["code"] for i in res["reasons"]}
        self.assertIn("INVALID_EMAIL", codes)

    def test_unsupported_country_routes_to_review(self):
        res = engine.process(
            engine.base(
                country="SG",
                tax_country="SG",
                tax_id="201912345K",
                bank=dict(
                    account_holder="Acme Pvt. Ltd.",
                    account_number="737500192837",
                    bank_code="DBSSSGSG",
                    bank_country="SG",
                ),
            )
        )
        self.assertEqual(res["status"], "PENDING")
        codes = {i["code"] for i in res["reasons"]}
        self.assertIn("UNSUPPORTED_COUNTRY", codes)

    def test_iban_checksum_validation(self):
        self.assertTrue(engine.iban_ok("DE89370400440532013000"))
        self.assertTrue(engine.iban_ok("GB29NWBK60161331926819"))
        self.assertFalse(engine.iban_ok("DE00370400440532013000"))
        self.assertFalse(engine.iban_ok("INVALID"))

    def test_name_normalization_and_third_party(self):
        self.assertGreaterEqual(engine.name_score("Acme Pvt. Ltd.", "ACME PRIVATE LIMITED"), 0.95)
        self.assertLess(engine.name_score("Northwind Traders Pvt Ltd", "Rajesh Kumar"), 0.6)

    def test_bank_collision_blocks_submission(self):
        sub = engine.base(
            legal_name="Zenith Supplies Pvt Ltd",
            bank=dict(
                account_holder="Zenith Supplies Pvt Ltd",
                account_number="50100234567890",
                bank_code="HDFC0001234",
                bank_country="IN",
            ),
        )
        res = engine.process(sub)
        self.assertEqual(res["status"], "REJECTED")
        codes = {i["code"] for i in res["reasons"]}
        self.assertIn("BANK_ACCOUNT_COLLISION", codes)
        score, band = engine.risk([i for i in res["reasons"] if i["severity"] != "INFO"])
        self.assertEqual(band, "High")
        self.assertGreaterEqual(score, 70)

    def test_resubmission_bank_change_flagged(self):
        first = engine.base(submission_id="VC-RESUB-1")
        engine.process(first)
        second = engine.base(
            submission_id="VC-RESUB-1",
            bank=dict(
                account_holder="ACME PRIVATE LIMITED",
                account_number="50100777666555",
                bank_code="HDFC0001234",
                bank_country="IN",
            ),
        )
        res = engine.process(second)
        self.assertEqual(res["status"], "PENDING")
        self.assertTrue(res["resubmission"])
        codes = {i["code"] for i in res["reasons"]}
        self.assertIn("BANK_CHANGED_ON_RESUBMIT", codes)

    def test_document_content_mismatch(self):
        sub = engine.base(
            doc_text={
                "business_registration": "Certificate for Acme Pvt. Ltd.",
                "bank_proof": "Account number: 999999999999",
                "tax_certificate": "Registration number 29ZZZZZ9999Z1Z9",
            }
        )
        res = engine.process(sub)
        codes = {i["code"] for i in res["reasons"]}
        self.assertIn("DOC_BANK_MISMATCH", codes)
        self.assertIn("DOC_TAXID_MISMATCH", codes)


class StageTests(unittest.TestCase):
    def test_run_stages_yields_every_stage_in_order(self):
        keys = [key for key, *_ in engine.run_stages(engine.base(), None)]
        self.assertEqual(keys, [key for key, *_ in engine.STAGES])

    def test_stage_issues_match_check(self):
        sub = engine.base(tax_id="BAD", contact_email="nope")
        staged = [i for *_, new, _ in engine.run_stages(sub, None) for i in new]
        self.assertEqual(staged, engine.check(sub, None))

    def test_stages_emit_notes(self):
        for key, _label, _desc, _issues, notes in engine.run_stages(engine.base(), None):
            self.assertTrue(notes, f"stage {key} produced no notes")

    def test_cross_border_tax_flagged_without_tax_id(self):
        codes = {i["code"] for i in engine.check(engine.base(tax_id="", tax_country="DE"), None)}
        self.assertIn("TAX_COUNTRY_MISMATCH", codes)


class AuditChainTests(unittest.TestCase):
    def test_hash_chain_digest_and_tamper_detection(self):
        app = _load_app_helpers()
        digest = app["digest"]
        chain_ok = app["chain_ok"]

        e1 = dict(ts="2026-12-03T12:00:00", sub="V-1", actor="Vendor", action="Submitted", detail="Init", prev="0" * 64)
        e1["hash"] = digest("0" * 64, e1)
        e2 = dict(ts="2026-12-03T12:00:01", sub="V-1", actor="System", action="Validated", detail="APPROVED", prev=e1["hash"])
        e2["hash"] = digest(e1["hash"], e2)

        db = {"audit": [e1, e2]}
        self.assertIsNone(chain_ok(db))
        tampered = {"audit": [copy.deepcopy(e1), copy.deepcopy(e2)]}
        tampered["audit"][0]["detail"] = "Altered"
        self.assertEqual(chain_ok(tampered), 0)

    def test_app_rule_and_stage_mappings(self):
        app = _load_app_helpers()
        self.assertEqual(app["rule_of"]("INVALID_EMAIL"), "A1")
        self.assertEqual(app["rule_of"]("TAX_ID_COLLISION"), "D1")
        self.assertEqual(engine.stage_of("INVALID_EMAIL"), "completeness")
        self.assertEqual(engine.stage_of("TAX_ID_COLLISION"), "duplicates")

    def test_every_rule_code_maps_to_a_stage_and_check(self):
        codes = set(engine.STAGE_OF)
        app = _load_app_helpers()
        for code in codes - {"NAME_MATCH"}:
            self.assertNotEqual(app["rule_of"](code), "—", code)


if __name__ == "__main__":
    unittest.main()
