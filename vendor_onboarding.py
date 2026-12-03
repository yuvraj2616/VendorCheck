#!/usr/bin/env python3
"""Vendor onboarding decision engine used by app.py.

The engine is deliberately UI-free: it validates a submission, returns a
decision with explainable reasons, and keeps the in-memory history/audit state
used by the Streamlit workspace.
"""
import json
import re
import sys
from datetime import date, datetime
from difflib import SequenceMatcher


REGISTRY = {
    "bank": {"IN|50100234567890": "Sunrise Textiles Pvt Ltd"},
    "tax": {"29ABCDE1234F1Z5": "Sunrise Textiles Pvt Ltd"},
}
TAX_FORMATS = {
    "IN": re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"),
    "US": re.compile(r"^\d{2}-\d{7}$"),
    "GB": re.compile(r"^GB(\d{9}|\d{12})$"),
    "DE": re.compile(r"^DE\d{9}$"),
}
REQUIRED_DOCS = {"business_registration", "bank_proof", "tax_certificate"}
EXTRA_DOCS = {"US": {"w9"}}
LEGAL_NOISE = {"PVT", "LTD", "LLC", "INC", "GMBH", "CO", "CORP", "THE", "AND"}
COUNTRY_NAMES = {
    "IN": "India",
    "US": "United States",
    "GB": "United Kingdom",
    "DE": "Germany",
    "FR": "France",
    "SG": "Singapore",
    "CA": "Canada",
    "AU": "Australia",
}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DOC_LABELS = {
    "business_registration": "Business registration",
    "tax_certificate": "Tax certificate",
    "bank_proof": "Bank letter",
    "w9": "W-9 form",
}
FIELD_LABELS = {
    "legal_name": "Legal entity name",
    "country": "Country of registration",
    "address": "Registered address",
    "contact_email": "Contact email",
    "tax_id": "Tax ID",
    "bank.account_holder": "Account holder name",
    "bank.account_number": "Account number or IBAN",
    "bank.bank_country": "Bank country",
    "bank.bank_code": "Bank routing / IFSC code",
}
HISTORY = {}
AUDIT = []


def _country_label(code):
    name = COUNTRY_NAMES.get(code)
    return f"{name} ({code})" if name else (code or "Unknown")


def _doc_label(doc):
    return DOC_LABELS.get(doc, doc.replace("_", " ").capitalize())


def norm_name(s):
    s = re.sub(r"[^A-Z0-9 ]", " ", (s or "").upper())
    s = s.replace("PRIVATE", "PVT").replace("LIMITED", "LTD").replace("INCORPORATED", "INC")
    return [t for t in s.split() if t not in LEGAL_NOISE]


def name_score(a, b):
    ta, tb = norm_name(a), norm_name(b)
    if not ta or not tb:
        return 0.0
    score = SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    if set(ta) <= set(tb) or set(tb) <= set(ta):
        score = max(score, 0.85)
    return score


def iban_ok(iban):
    s = (iban or "").replace(" ", "").upper()
    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$", s):
        return False
    rotated = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in rotated)) % 97 == 1


def bank_problems(country, account, code):
    account, code = (account or "").replace(" ", "").upper(), (code or "").upper()
    if country == "IN":
        problems = []
        if not re.match(r"^[A-Z]{4}0[A-Z0-9]{6}$", code):
            problems.append("IFSC code must be 11 characters (4-letter bank code, '0', and 6-character branch code, e.g., HDFC0001234)")
        if not re.match(r"^\d{9,18}$", account):
            problems.append("Indian bank account numbers must be 9–18 digits")
        return problems
    if country == "US":
        problems = []
        if not re.match(r"^\d{9}$", code):
            problems.append("US ABA routing number must be exactly 9 digits")
        if not re.match(r"^\d{4,17}$", account):
            problems.append("US bank account numbers must be 4–17 digits")
        return problems
    if country in ("GB", "DE"):
        if not account.startswith(country) or not iban_ok(account):
            return [f"IBAN failed format or checksum validation (expected a valid {_country_label(country)} IBAN)"]
    return []


def _add_doc_content_checks(sub, issues):
    texts = sub.get("doc_text") or {}
    if not texts:
        return
    bank = sub.get("bank") or {}
    account = re.sub(r"\s+", "", bank.get("account_number", "")).upper()
    tax = re.sub(r"\s+", "", sub.get("tax_id", "")).upper()
    legal = sub.get("legal_name", "")
    for doc, text in texts.items():
        label = _doc_label(doc)
        if not text:
            issues.append(dict(code="DOC_UNREADABLE", severity="REVIEW", field=f"documents.{doc}", message=f"Could not extract text from the {label} (image or scanned copy). Assigned for manual document review."))
            continue
        upper = re.sub(r"\s+", "", text.upper())
        if doc == "tax_certificate" and tax and tax not in upper:
            issues.append(dict(code="DOC_TAXID_MISMATCH", severity="FIX", field=f"documents.{doc}", message=f"The uploaded {label.lower()} does not show tax ID '{tax}'. Confirm the tax ID or upload a matching certificate."))
        if doc == "bank_proof" and account and account not in upper:
            issues.append(dict(code="DOC_BANK_MISMATCH", severity="FIX", field=f"documents.{doc}", message=f"The uploaded {label.lower()} does not display account number '{bank.get('account_number', '')}'. Upload a bank letter showing the matching account."))
        if doc == "business_registration" and legal and name_score(legal, text) < 0.45:
            issues.append(dict(code="DOC_NAME_MISMATCH", severity="FIX", field=f"documents.{doc}", message=f"The uploaded {label.lower()} does not match the legal entity name '{legal}'. Confirm the entity name or upload the current registration document."))


def check(sub, prior):
    issues = []

    def add(code, severity, field, message):
        issues.append(dict(code=code, severity=severity, field=field, message=message))

    bank = sub.get("bank") or {}
    country = (sub.get("country") or "").upper()
    tax_country = (sub.get("tax_country") or country).upper()

    for field in ["legal_name", "country", "address", "contact_email", "tax_id"]:
        if not sub.get(field):
            add("MISSING_FIELD", "FIX", field, f"{FIELD_LABELS.get(field, field)} is required.")
    email = (sub.get("contact_email") or "").strip()
    if email and not EMAIL_RE.match(email):
        add("INVALID_EMAIL", "FIX", "contact_email", f"Contact email '{email}' is not a valid email address.")
    for field in ["account_holder", "account_number", "bank_country"]:
        if not bank.get(field):
            key = f"bank.{field}"
            add("MISSING_FIELD", "FIX", key, f"{FIELD_LABELS.get(key, key)} is required.")
    if country and country not in TAX_FORMATS:
        add("UNSUPPORTED_COUNTRY", "REVIEW", "country", f"Automated rules are not available for {_country_label(country)}. Routed for manual compliance review.")
        country = ""
    if tax_country and tax_country not in TAX_FORMATS:
        add("UNSUPPORTED_COUNTRY", "REVIEW", "tax_country", f"Automated tax rules are not available for {_country_label(tax_country)}. Routed for manual compliance review.")
        tax_country = ""

    tax = re.sub(r"\s+", "", (sub.get("tax_id") or "").upper())
    if tax and tax_country:
        if not TAX_FORMATS[tax_country].match(tax):
            hits = [code for code, pattern in TAX_FORMATS.items() if pattern.match(tax)]
            if hits:
                add("TAX_COUNTRY_MISMATCH", "FIX", "tax_id", f"Tax ID matches {_country_label(hits[0])} format, but the selected tax country is {_country_label(tax_country)}. Confirm the registration country or provide a valid {tax_country} tax ID.")
            else:
                add("TAX_FORMAT_INVALID", "FIX", "tax_id", f"Tax ID '{tax}' is not a valid {_country_label(tax_country)} format.")

    bank_country = (bank.get("bank_country") or "").upper()
    if country and bank.get("account_number"):
        for problem in bank_problems(bank_country or country, bank.get("account_number"), bank.get("bank_code")):
            add("BANK_FORMAT_INVALID", "FIX", "bank", problem[0].upper() + problem[1:] + ".")
    if country and bank_country and bank_country != country:
        add("BANK_COUNTRY_MISMATCH", "FIX", "bank.bank_country", f"Cross-border banking: bank is in {_country_label(bank_country)}, while the vendor is registered in {_country_label(country)}. Provide a signed bank letter explaining the cross-border arrangement.")
    if country and tax_country and tax_country != country:
        add("TAX_COUNTRY_MISMATCH", "FIX", "tax_country", f"Cross-border tax registration: tax country is {_country_label(tax_country)}, while the vendor is registered in {_country_label(country)}. Confirm the primary registration country.")

    if sub.get("legal_name") and bank.get("account_holder"):
        score = name_score(sub["legal_name"], bank["account_holder"])
        if score >= 0.95:
            add("NAME_MATCH", "INFO", "bank.account_holder", f"Account holder matches legal entity name after normalization ({score:.0%} similarity).")
        elif score >= 0.6:
            add("NAME_PARTIAL", "FIX", "bank.account_holder", "Account holder name differs slightly from the legal entity name. Provide an official bank letter linking the account to the legal entity.")
        else:
            add("NAME_THIRD_PARTY", "FIX", "bank.account_holder", "The bank account holder does not match the legal entity name. Provide a bank letter in the company's name or signed third-party payment authorization.")
            add("NAME_THIRD_PARTY_INTERNAL", "REVIEW", "bank.account_holder", f"Possible third-party payee: account holder '{bank['account_holder']}' vs legal entity '{sub['legal_name']}' ({score:.0%} similarity).")

    key = f"{bank_country or country}|{(bank.get('account_number') or '').replace(' ', '').upper()}"
    owner = REGISTRY["bank"].get(key)
    if owner:
        if name_score(owner, sub.get("legal_name")) >= 0.9:
            add("DUPLICATE_VENDOR", "REVIEW", "bank.account_number", f"This bank account is already registered to existing vendor '{owner}'. Route to a vendor change request rather than new onboarding.")
        else:
            add("BANK_ACCOUNT_COLLISION", "BLOCK", "bank.account_number", f"Bank account conflict: already registered to a different vendor ('{owner}'). Potential payment-redirection risk.")
    tax_owner = REGISTRY["tax"].get(tax)
    if tax_owner and name_score(tax_owner, sub.get("legal_name")) < 0.9:
        add("TAX_ID_COLLISION", "REVIEW", "tax_id", f"This tax ID is already registered to '{tax_owner}'. Verify whether this is a related subsidiary or a duplicate record.")

    docs = sub.get("documents") or {}
    need = REQUIRED_DOCS | EXTRA_DOCS.get(country, set())
    for doc in sorted(need - set(docs)):
        add("DOC_MISSING", "FIX", f"documents.{doc}", f"Missing required document: {_doc_label(doc)}.")
    for doc, meta in docs.items():
        label = _doc_label(doc)
        expiry = (meta or {}).get("expiry")
        if expiry:
            try:
                if datetime.strptime(expiry, "%Y-%m-%d").date() < date.today():
                    add("DOC_EXPIRED", "FIX", f"documents.{doc}", f"{label} expired on {expiry}. Please upload a current, unexpired copy.")
            except ValueError:
                add("DOC_EXPIRED", "FIX", f"documents.{doc}", f"{label} has an invalid expiry date. Use YYYY-MM-DD format.")
    _add_doc_content_checks(sub, issues)

    if prior:
        previous_bank = prior.get("bank") or {}
        changed = [key for key in ("account_number", "bank_code", "account_holder") if previous_bank.get(key) != bank.get(key)]
        if changed:
            changed_labels = ", ".join(FIELD_LABELS.get(f"bank.{k}", k) for k in changed)
            add("BANK_CHANGED_ON_RESUBMIT", "REVIEW", "bank", f"Banking details changed on resubmission ({changed_labels}). Complete an out-of-band callback check with a known vendor contact before approving.")
    return issues


def decide(issues):
    severity = {issue["severity"] for issue in issues}
    return "REJECTED" if "BLOCK" in severity else "PENDING" if severity & {"FIX", "REVIEW"} else "APPROVED"


def risk(issues):
    """Return a compact 0-100 risk score and a UI-friendly risk band."""
    weights = {"BLOCK": 85, "REVIEW": 38, "FIX": 24, "INFO": 0}
    score = min(99, sum(weights.get(issue.get("severity"), 0) for issue in issues))
    band = "High" if score >= 70 or any(i.get("severity") == "BLOCK" for i in issues) else "Medium" if score >= 25 else "Low"
    return score, band


def vendor_message(status, issues, ref):
    if status == "APPROVED":
        return (
            f"Hello,\n\n"
            f"Your vendor onboarding submission ({ref}) has been approved. "
            f"Your profile is now active for invoicing and payments.\n\n"
            f"Regards,\nProcurement Operations"
        )
    if status == "REJECTED":
        return (
            f"Hello,\n\n"
            f"We are unable to complete vendor onboarding for reference {ref} at this time. "
            f"Please contact your procurement representative and quote this reference number.\n\n"
            f"Regards,\nProcurement Operations"
        )
    fixes = [issue for issue in issues if issue["severity"] == "FIX"]
    if fixes:
        lines = [
            "Hello,\n",
            f"Thank you for submitting your vendor onboarding packet ({ref}). Before we can finalize approval, please update the following item(s):",
            "",
        ]
        lines += [f"  {number}. {issue['message']}" for number, issue in enumerate(fixes, 1)]
    else:
        lines = [
            "Hello,\n",
            f"Thank you for your update on vendor onboarding reference {ref}.",
        ]
    if any(issue["severity"] == "REVIEW" for issue in issues):
        lines.append("\nOur compliance team is completing an additional verification check and will follow up within 3 business days.")
    lines.append("\nRegards,\nProcurement Operations")
    return "\n".join(lines)


def process(sub):
    ref = sub.get("submission_id", "UNKNOWN")
    prior = HISTORY.get(ref)
    issues = check(sub, prior)
    status = decide(issues)
    HISTORY[ref] = json.loads(json.dumps(sub))
    result = dict(submission_id=ref, status=status, reasons=issues, vendor_message=vendor_message(status, issues, ref), resubmission=bool(prior))
    AUDIT.append(dict(ts=datetime.now().isoformat(timespec="seconds"), submission_id=ref, status=status, codes=[i["code"] for i in issues if i["severity"] != "INFO"]))
    return result


def show(title, result):
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}\nSTATUS: {result['status']}")
    for issue in result["reasons"]:
        print(f"  [{issue['severity']:6}] {issue['code']:26} {issue['message']}")
    print("\n--- message to vendor ---\n" + result["vendor_message"])


def base(**kw):
    submission = dict(submission_id="V-001", legal_name="Acme Pvt. Ltd.", country="IN", address="12 MG Road, Bengaluru", contact_email="ap@acme.in", tax_id="27AAPFU0939F1ZV",
                      bank=dict(account_holder="ACME PRIVATE LIMITED", account_number="50100999888777", bank_code="HDFC0001234", bank_country="IN"),
                      documents={"business_registration": {}, "bank_proof": {}, "tax_certificate": {"expiry": "2028-03-31"}})
    submission.update(kw)
    return submission


if __name__ == "__main__":
    if len(sys.argv) > 1:
        show("Submission", process(json.load(open(sys.argv[1], encoding="utf-8"))))
    else:
        show("Happy path", process(base()))
