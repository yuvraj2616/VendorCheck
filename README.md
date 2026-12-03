# VendorCheck

VendorCheck is a Streamlit workspace for supplier onboarding and risk review. It collects vendor, tax, banking, and supporting-document details; runs automated consistency and fraud checks; and presents an auditable approval workflow for procurement and compliance teams.

## What it does

- Creates and reviews vendor onboarding submissions.
- Validates email, country, tax ID, bank-account/IBAN, and company-name fields.
- Extracts text from uploaded PDFs and checks documents against submitted details.
- Detects duplicate tax IDs, bank-account collisions, resubmission bank changes, expired documents, and cross-country inconsistencies.
- Classifies submissions as `APPROVED`, `PENDING`, or `REJECTED` with a risk score and actionable reasons.
- Provides a vendor message for each decision and records an append-only, hash-chained audit trail.
- Includes a vendor master registry, submission queue, demo cases, CSV export, and audit views.

## Requirements

- Python 3.10+
- Streamlit 1.36 or later (below 2.0)
- pypdf 4.x or 5.x

## Run locally

Create and activate a virtual environment, then install the dependencies:

```bash
python -m venv .venv

# macOS/Linux
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

Start the application from the repository root:

```bash
streamlit run app.py
```

Open the local URL shown by Streamlit. Use **Load demo vendors (5 cases)** in the submission queue to explore approval, correction, review, and rejection paths without entering data manually.

## Main workflow

1. Create a new vendor submission and enter the legal entity, country, contact, tax, and settlement details.
2. Optionally attach PDFs for business registration, bank proof, and tax registration.
3. Run the automated checks.
4. Resolve vendor-owned fixes or route reviewer-owned risks to compliance.
5. Inspect the decision detail, vendor communication, audit events, and vendor-master conflicts.
6. Resubmit corrected information when required.

## Command-line decision engine

The validation engine can also process a JSON submission without starting Streamlit:

```bash
python vendor_onboarding.py path/to/submission.json
```

Without an input file, it runs the built-in happy-path example:

```bash
python vendor_onboarding.py
```

## Tests

Run the unit tests with:

```bash
python -m unittest discover -s tests -p "test_*.py"
```

The tests cover decision outcomes, email and IBAN validation, name matching, duplicate-account blocking, resubmission checks, document mismatches, rule mappings, and audit-chain tamper detection.

## Local data and configuration

- `vendorcheck_db.json` stores local submissions, vendor-master data, and audit events.
- `vendorcheck_state.json` stores local UI state.
- `uploads/` contains uploaded documents.
- `.streamlit/config.toml` contains the local theme configuration.

These files are intended for local/demo use. The application does not provide authentication, encryption at rest, multi-user concurrency controls, or production database isolation. Do not use real vendor personal, tax, or banking information in an unprotected development environment.

## Project structure

```text
app.py                 Streamlit user interface and local persistence
vendor_onboarding.py   Validation, decision, risk, and vendor-message engine
tests/                 Unit tests
requirements.txt       Python dependencies
.streamlit/config.toml Streamlit theme settings
```
