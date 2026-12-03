"""VendorCheck: Supplier Onboarding & Risk Review Workspace.
Requires vendor_onboarding.py in the same directory.
Run: streamlit run app.py
"""
import copy
import csv
import hashlib
import html
import io
import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
import vendor_onboarding as engine

st.set_page_config(
    page_title="VendorCheck · Supplier Onboarding",
    page_icon="✓",
    layout="wide",
    initial_sidebar_state="expanded",
)

ROOT = Path(__file__).parent
DB = ROOT / "vendorcheck_db.json"
UP = ROOT / "uploads"

CC = {
    "India": "IN",
    "United States": "US",
    "United Kingdom": "GB",
    "Germany": "DE",
    "France": "FR",
    "Singapore": "SG",
    "Canada": "CA",
    "Australia": "AU",
}
REV = {v: k for k, v in CC.items()}
TTYPE = {"IN": "GST", "US": "EIN", "GB": "VAT", "DE": "VAT", "FR": "VAT", "SG": "GST", "CA": "GST", "AU": "GST"}
DEFAULT_CUR = {"IN": "INR", "US": "USD", "GB": "GBP", "DE": "EUR", "FR": "EUR", "SG": "SGD", "CA": "CAD", "AU": "AUD"}
CURRENCIES = ["EUR", "USD", "INR", "GBP", "SGD", "CAD", "AUD"]
LBL = {
    "business_registration": "Business registration",
    "tax_certificate": "Tax certificate",
    "bank_proof": "Bank letter",
    "w9": "W-9 form",
}
STAGES = ["Completeness", "Tax ID", "Bank details", "Name match", "Duplicates", "Documents", "Resubmission"]

esc = lambda x: html.escape(str(x))
now = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
fmt_ts = lambda t: t.replace("T", " ") + " UTC"
country_name = lambda code: REV.get(code, code or "—")

CHECKS = [
    ("A1", "Completeness", "All required company, banking, and tax fields are complete and well-formed.", {"MISSING_FIELD", "INVALID_EMAIL", "UNSUPPORTED_COUNTRY"}),
    ("A2", "Completeness", "{n} of {m} required supporting documents attached and unexpired.", {"DOC_MISSING", "DOC_EXPIRED"}),
    ("B1", "Format validity", "Tax ID {tax} matches the {cc_name} registration format.", {"TAX_FORMAT_INVALID"}),
    ("B2", "Format validity", "Bank account / IBAN and routing code pass format and checksum checks.", {"BANK_FORMAT_INVALID"}),
    ("C1", "Cross-field consistency", "Account holder matches the registered legal entity name.", {"NAME_PARTIAL", "NAME_THIRD_PARTY", "NAME_THIRD_PARTY_INTERNAL"}),
    ("C2", "Cross-field consistency", "Tax and bank countries align with the vendor registration country.", {"TAX_COUNTRY_MISMATCH", "BANK_COUNTRY_MISMATCH"}),
    ("C3", "Cross-field consistency", "Uploaded document contents match the submitted form fields.", {"DOC_TAXID_MISMATCH", "DOC_BANK_MISMATCH", "DOC_NAME_MISMATCH", "DOC_UNREADABLE"}),
    ("D1", "Risk & fraud signals", "No duplicate bank account or tax ID conflicts in the vendor master.", {"DUPLICATE_VENDOR", "BANK_ACCOUNT_COLLISION", "TAX_ID_COLLISION"}),
    ("D4", "Risk & fraud signals", "{prev}", {"BANK_CHANGED_ON_RESUBMIT"}),
]
rule_of = lambda code: next((c[0] for c in CHECKS if code in c[3]), "—")

CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@500;600;700;800&family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');

:root {
    --vc-bg: #F5F7FA;
    --vc-surface: #FFFFFF;
    --vc-navy: #0F273B;
    --vc-rail: #081B2B;
    --vc-teal: #0F766E;
    --vc-teal-soft: #CCFBF1;
    --vc-teal-ink: #115E59;
    --vc-muted: #5B7083;
    --vc-border: #E5EAF0;
    --vc-shadow: 0 1px 2px rgba(15, 39, 59, 0.03), 0 4px 14px rgba(15, 39, 59, 0.03);
    --vc-ok-bg: #ECFDF5;
    --vc-ok-bd: #A7F3D0;
    --vc-ok-ink: #065F46;
    --vc-warn-bg: #FFFBEB;
    --vc-warn-bd: #FDE68A;
    --vc-warn-ink: #92400E;
    --vc-bad-bg: #FEF2F2;
    --vc-bad-bd: #FECACA;
    --vc-bad-ink: #991B1B;
}

.stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
}
.vc-page-head h1, .vc-card h3, .vc-brand-title {
    font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
}
.stApp { background: var(--vc-bg); color: var(--vc-navy); }
[data-testid="stToolbarActions"],
[data-testid="stAppDeployButton"],
[data-testid="stMainMenu"],
[data-testid="stDecoration"],
[data-testid="stStatusWidget"],
footer,
#MainMenu {
    display: none !important;
}
header[data-testid="stHeader"],
[data-testid="stToolbar"] {
    background: transparent !important;
}
[data-testid="stExpandSidebarButton"] {
    background: #FFFFFF !important;
    border: 1px solid #CBD5E1 !important;
    border-radius: 9px !important;
    box-shadow: 0 2px 6px rgba(15, 39, 59, 0.08) !important;
    color: #0F273B !important;
}
[data-testid="stExpandSidebarButton"] span,
[data-testid="stExpandSidebarButton"] button {
    color: #0F273B !important;
}
.block-container { padding: 2.25rem 2.75rem 3.5rem; max-width: 1260px; }

/* Sidebar */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #071726 0%, #0B2236 100%) !important;
    border-right: 1px solid #13314A;
}
[data-testid="stSidebar"][data-collapsed="false"] {
    min-width: 248px !important;
}
[data-testid="stSidebar"] * { color: #CBD5E1; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
    padding-top: 0.75rem;
}
[data-testid="stSidebarCollapseButton"] span,
[data-testid="stSidebarCollapseButton"] button {
    color: #E2E8F0 !important;
}

.vc-brand {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 4px 6px 18px;
    margin-bottom: 10px;
    border-bottom: 1px solid rgba(255,255,255,0.09);
}
.vc-brand-mark {
    width: 34px;
    height: 34px;
    border-radius: 10px;
    background: linear-gradient(135deg, #14B8A6 0%, #0F766E 100%);
    color: #FFFFFF !important;
    font-weight: 800;
    font-size: 16px;
    display: grid;
    place-items: center;
    box-shadow: 0 4px 12px rgba(20, 184, 166, 0.25);
}
.vc-brand-title { font-weight: 700; font-size: 15px; color: #FFFFFF !important; letter-spacing: -0.01em; line-height: 1.2; }
.vc-brand-sub { font-size: 10px; color: #94A3B8 !important; font-weight: 500; }
.vc-nav-label {
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.09em;
    text-transform: uppercase;
    color: #64748B !important;
    margin: 12px 6px 6px;
}

[data-testid="stSidebar"] .stButton > button {
    justify-content: flex-start;
    text-align: left;
    border: 1px solid transparent;
    background: transparent;
    color: #CBD5E1;
    font-size: 13px;
    font-weight: 500;
    padding: 0.55rem 0.75rem;
    border-radius: 9px;
    transition: all 0.15s ease;
}
[data-testid="stSidebar"] .stButton > button:hover {
    background: rgba(255, 255, 255, 0.07);
    color: #FFFFFF;
}
[data-testid="stSidebar"] [data-testid="stBaseButton-primary"],
[data-testid="stSidebar"] .stButton > button[kind="primary"] {
    background: linear-gradient(90deg, #0F766E 0%, #0D9488 100%) !important;
    border: 1px solid rgba(255,255,255,0.12) !important;
    color: #FFFFFF !important;
    font-weight: 600;
    box-shadow: 0 2px 8px rgba(15, 118, 110, 0.35);
}
[data-testid="stSidebar"] [data-testid="stExpander"] {
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 9px;
    background: rgba(255,255,255,0.03);
    margin-top: 6px;
}
[data-testid="stSidebar"] [data-testid="stExpander"] summary { font-size: 11px; color: #94A3B8; }
[data-testid="stSidebar"] input {
    background: rgba(255,255,255,0.08) !important;
    color: #F8FAFC !important;
    -webkit-text-fill-color: #F8FAFC !important;
}

.vc-me {
    margin-top: 18px;
    border-top: 1px solid rgba(255,255,255,0.1);
    padding-top: 14px;
    display: flex;
    gap: 10px;
    align-items: center;
    font-size: 11px;
    color: #94A3B8 !important;
}
.vc-me b { display: block; color: #FFFFFF !important; font-size: 12.5px; font-weight: 600; }
.vc-av {
    width: 32px;
    height: 32px;
    border-radius: 50%;
    background: #0F766E;
    color: #FFFFFF !important;
    display: grid;
    place-items: center;
    font-size: 11px;
    font-weight: 700;
    flex-shrink: 0;
}

/* Headings & general controls */
.vc-page-head { margin-bottom: 14px; }
.vc-page-head h1 { font-size: 25px !important; font-weight: 800 !important; letter-spacing: -0.025em; margin: 0 !important; color: var(--vc-navy) !important; }
.vc-sub { color: var(--vc-muted); font-size: 13px; margin-top: 3px; line-height: 1.45; }

.stButton > button, .stDownloadButton > button {
    border-radius: 9px;
    border: 1px solid #CBD5E1;
    font-size: 12.5px;
    font-weight: 600;
    background: #FFFFFF;
    color: var(--vc-navy);
    min-height: 2.3rem;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.stButton > button:hover, .stDownloadButton > button:hover {
    border-color: var(--vc-teal);
    color: var(--vc-teal);
}
.stButton > button[kind="primary"], [data-testid="stBaseButton-primary"] {
    background: var(--vc-teal) !important;
    border-color: var(--vc-teal) !important;
    color: #FFFFFF !important;
}
.stButton > button[kind="primary"]:hover {
    background: #0D655E !important;
    color: #FFFFFF !important;
}

[data-testid="stVerticalBlockBorderWrapper"] {
    background: var(--vc-surface);
    border: 1px solid var(--vc-border);
    border-radius: 16px;
    box-shadow: var(--vc-shadow);
}

/* Form inputs */
[data-baseweb="input"], [data-baseweb="base-input"], [data-baseweb="textarea"], [data-baseweb="select"] > div {
    background: #F8FAFC !important;
    border: 1px solid #E2E8F0 !important;
    border-radius: 9px !important;
}
[data-baseweb="input"]:focus-within, [data-baseweb="textarea"]:focus-within, [data-baseweb="select"] > div:focus-within {
    border-color: var(--vc-teal) !important;
    background: #FFFFFF !important;
    box-shadow: 0 0 0 3px rgba(15, 118, 110, 0.10) !important;
}
.stApp [data-testid="stMain"] label p {
    font-size: 11.5px !important;
    font-weight: 600;
    color: #334155;
}
[data-testid="stMain"] input, [data-testid="stMain"] textarea, [data-baseweb="select"] div {
    color: var(--vc-navy) !important;
    -webkit-text-fill-color: var(--vc-navy);
}
[data-testid="stMain"] [data-testid="stCaptionContainer"] { color: var(--vc-muted); }
[data-testid="stFileUploaderDropzone"] {
    border: 1.5px dashed #CBD5E1;
    border-radius: 10px;
    background: #F8FAFC;
    padding: 0.65rem;
}

/* Metric KPI cards */
.vc-kpi {
    background: var(--vc-surface);
    border: 1px solid var(--vc-border);
    border-top: 3px solid var(--kpi-accent, #0F766E);
    border-radius: 14px;
    padding: 16px 18px;
    box-shadow: var(--vc-shadow);
    transition: transform 0.15s ease, box-shadow 0.15s ease;
}
.vc-kpi:hover {
    transform: translateY(-1px);
    box-shadow: 0 4px 16px rgba(15, 39, 59, 0.06);
}
.vc-kpi-top { display: flex; justify-content: space-between; align-items: center; }
.vc-kpi-lbl { font-size: 11.5px; font-weight: 600; color: var(--vc-muted); }
.vc-kpi-val { font-size: 28px; font-weight: 800; color: var(--vc-navy); margin-top: 6px; line-height: 1.1; font-variant-numeric: tabular-nums; }
.vc-kpi-foot { font-size: 11px; color: #64748B; margin-top: 5px; }
.vc-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }

/* Table & Pills */
.vc-th {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: #64748B;
    padding: 8px 4px;
}
.vc-hr { height: 1px; background: #EEF2F6; margin: 4px 0; }
.vc-vn { font-weight: 700; font-size: 13.5px; color: var(--vc-navy); display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.vc-ref { display: block; font: 500 11px 'JetBrains Mono', monospace; color: #64748B; margin-top: 2px; }
.vc-cell { font-size: 12.5px; color: #334155; font-weight: 500; }
.vc-tag {
    display: inline-block;
    background: #E0F2FE;
    color: #0369A1;
    border-radius: 6px;
    font-size: 10px;
    font-weight: 700;
    padding: 2px 7px;
}
.vc-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    border-radius: 999px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
    white-space: nowrap;
}
.s-APPROVED, .r-Low { background: var(--vc-ok-bg); color: var(--vc-ok-ink); border: 1px solid var(--vc-ok-bd); }
.s-PENDING, .r-Medium { background: var(--vc-warn-bg); color: var(--vc-warn-ink); border: 1px solid var(--vc-warn-bd); }
.s-REJECTED, .r-High { background: var(--vc-bad-bg); color: var(--vc-bad-ink); border: 1px solid var(--vc-bad-bd); }

/* Form helper badges */
.vc-sec-title {
    font-size: 14.5px;
    font-weight: 700;
    color: var(--vc-navy);
    margin: 6px 0 2px;
    display: flex;
    align-items: center;
    gap: 8px;
}
.vc-step-num {
    width: 22px;
    height: 22px;
    border-radius: 6px;
    background: #E6FFFA;
    color: var(--vc-teal);
    border: 1px solid #99F6E4;
    font-size: 11.5px;
    font-weight: 700;
    display: inline-grid;
    place-items: center;
}
.vc-hint { color: var(--vc-muted); font-size: 11px; margin-top: 3px; }
.vc-ok-hint { color: var(--vc-ok-ink); font-size: 11px; font-weight: 600; margin-top: 3px; }
.vc-err-hint { color: var(--vc-bad-ink); font-size: 11px; font-weight: 600; margin-top: 3px; }
.vc-doc-status {
    font-size: 11px;
    font-weight: 600;
    border-radius: 7px;
    padding: 5px 8px;
    margin-top: 4px;
}
.vc-doc-ok { background: var(--vc-ok-bg); color: var(--vc-ok-ink); border: 1px solid var(--vc-ok-bd); }
.vc-doc-miss { background: #F1F5F9; color: #475569; border: 1px solid #E2E8F0; }

/* Detail view */
.vc-banner {
    border-radius: 14px;
    padding: 16px 20px;
    display: flex;
    align-items: center;
    gap: 16px;
    margin: 10px 0 16px;
    border: 1px solid var(--vc-warn-bd);
    background: var(--vc-warn-bg);
}
.vc-banner.ok { background: var(--vc-ok-bg); border-color: var(--vc-ok-bd); }
.vc-banner.bad { background: var(--vc-bad-bg); border-color: var(--vc-bad-bd); }
.vc-banner-ico {
    width: 36px;
    height: 36px;
    border-radius: 10px;
    display: grid;
    place-items: center;
    font-size: 16px;
    font-weight: 800;
    flex-shrink: 0;
    background: #FDE68A;
    color: var(--vc-warn-ink);
}
.vc-banner.ok .vc-banner-ico { background: #A7F3D0; color: var(--vc-ok-ink); }
.vc-banner.bad .vc-banner-ico { background: #FECACA; color: var(--vc-bad-ink); }
.vc-banner-body { flex: 1; }
.vc-banner-title { font-size: 14px; font-weight: 800; color: var(--vc-warn-ink); }
.vc-banner.ok .vc-banner-title { color: var(--vc-ok-ink); }
.vc-banner.bad .vc-banner-title { color: var(--vc-bad-ink); }
.vc-banner-desc { font-size: 12.5px; color: #334155; margin-top: 2px; line-height: 1.45; }
.vc-risk-box { text-align: right; min-width: 130px; }
.vc-risk-bar { height: 6px; background: rgba(15, 39, 59, 0.1); border-radius: 999px; overflow: hidden; margin-top: 6px; }
.vc-risk-fill { height: 100%; border-radius: 999px; }

.vc-card {
    background: var(--vc-surface);
    border: 1px solid var(--vc-border);
    border-radius: 16px;
    padding: 20px 22px;
    box-shadow: var(--vc-shadow);
}
.vc-card h3 { font-size: 15.5px; font-weight: 700; margin: 0; color: var(--vc-navy); }
.vc-card-sub { font-size: 12px; color: var(--vc-muted); margin-top: 2px; }
.vc-sec {
    color: #64748B;
    font-size: 10.5px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    font-weight: 700;
    margin: 16px 0 8px;
}
.vc-chk {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    padding: 9px 11px;
    margin: 6px 0;
    font-size: 12.5px;
    line-height: 1.45;
}
.vc-chk.warn { background: var(--vc-warn-bg); border-color: var(--vc-warn-bd); }
.vc-chk.bad { background: var(--vc-bad-bg); border-color: var(--vc-bad-bd); }
.vc-code {
    font: 600 10.5px 'JetBrains Mono', monospace;
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 2px 6px;
    color: #475569;
    flex-shrink: 0;
    margin-top: 1px;
}
.vc-ic {
    width: 18px;
    height: 18px;
    border-radius: 50%;
    display: inline-grid;
    place-items: center;
    font-size: 10px;
    font-weight: 800;
    flex-shrink: 0;
    color: #FFFFFF;
    margin-top: 1px;
}
.vc-ic.ok { background: #10B981; }
.vc-ic.warn { background: #D97706; }
.vc-ic.bad { background: #DC2626; }

.vc-kv {
    display: flex;
    justify-content: space-between;
    gap: 16px;
    padding: 8px 4px;
    border-bottom: 1px solid #F1F5F9;
    font-size: 12.5px;
}
.vc-kv span:first-child { color: var(--vc-muted); }
.vc-kv span:last-child { text-align: right; font-weight: 600; color: var(--vc-navy); word-break: break-word; }
.vc-hl {
    background: #FFFBEB;
    border: 1px solid #FCD34D;
    border-radius: 9px;
    padding: 9px 12px;
    margin: 5px 0;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    font-size: 12.5px;
}
.vc-hl.bad { background: #FEF2F2; border-color: #FCA5A5; }
.vc-hl small { display: block; color: #92400E; font-weight: 700; font-size: 10.5px; }
.vc-hl.bad small { color: #991B1B; }
.vc-chip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: #F1F5F9;
    border: 1px solid #E2E8F0;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 11.5px;
    font-weight: 500;
    margin: 4px 6px 0 0;
}

.vc-msg-head {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-bottom: 0;
    border-radius: 10px 10px 0 0;
    padding: 10px 14px;
    font-size: 12px;
    color: var(--vc-muted);
}
.vc-msg-body {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 0 0 10px 10px;
    padding: 14px 16px;
    font-size: 12.5px;
    white-space: pre-wrap;
    line-height: 1.6;
    color: var(--vc-navy);
    margin-bottom: 10px;
}

/* Audit timeline */
.vc-tl { border-left: 2px solid #CBD5E1; margin: 8px 0 0 10px; padding-left: 22px; }
.vc-ev {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 11px;
    padding: 12px 14px;
    margin: 0 0 12px;
    font-size: 12.5px;
    position: relative;
}
.vc-ev:before {
    content: '';
    position: absolute;
    left: -29px;
    top: 16px;
    width: 11px;
    height: 11px;
    border-radius: 50%;
    background: #FFFFFF;
    border: 2.5px solid var(--vc-teal);
}
.vc-ev-top { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 4px; }
.vc-ev-ts { font: 500 11px 'JetBrains Mono', monospace; color: #64748B; }
.vc-etag {
    font-size: 10.5px;
    font-weight: 700;
    border-radius: 5px;
    padding: 2px 8px;
    margin-right: 6px;
    background: #E2E8F0;
    color: #334155;
}
.e-Validated { background: #DCFCE7; color: #166534; }
.e-Resubmitted { background: #E0F2FE; color: #0369A1; }
.e-Status { background: #FEF3C7; color: #92400E; }
.e-Override { background: #FEE2E2; color: #991B1B; }
.e-Submitted, .e-Message { background: #E2E8F0; color: #334155; }
.vc-diff {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 8px 10px;
    margin-top: 8px;
    font: 11px 'JetBrains Mono', monospace;
}
.vc-diff-title { font-weight: 700; font-size: 10px; color: #64748B; letter-spacing: 0.06em; margin-bottom: 4px; }
.vc-diff s { color: #B91C1C; }
</style>"""
st.markdown(CSS, unsafe_allow_html=True)


# ---------- storage, vendor-master sync, hash-chained audit ----------
def load():
    try:
        return json.loads(DB.read_text(encoding="utf-8"))
    except Exception:
        return {"subs": {}, "audit": [], "registry": {"bank": {}, "tax": {}}}


def save(db):
    DB.write_text(json.dumps(db), encoding="utf-8")


@st.cache_resource
def seed():
    return copy.deepcopy(engine.REGISTRY)


def sync(db):
    sd = seed()
    engine.REGISTRY["bank"] = {**sd["bank"], **db["registry"]["bank"]}
    engine.REGISTRY["tax"] = {**sd["tax"], **db["registry"]["tax"]}
    engine.HISTORY.clear()
    engine.HISTORY.update({k: s["versions"][-1]["sub"] for k, s in db["subs"].items()})


KEYS = ("ts", "sub", "actor", "action", "detail", "diff")


def digest(prev, e):
    payload = json.dumps({k: e[k] for k in KEYS if k in e}, sort_keys=True)
    return hashlib.sha256((prev + payload).encode()).hexdigest()


def log(db, sid, actor, action, detail="", diff=None):
    prev = db["audit"][-1]["hash"] if db["audit"] else "0" * 64
    e = dict(ts=now(), sub=sid, actor=actor, action=action, detail=detail, prev=prev)
    if diff:
        e["diff"] = diff
    e["hash"] = digest(prev, e)
    db["audit"].append(e)


def chain_ok(db):
    prev = "0" * 64
    for i, e in enumerate(db["audit"]):
        if e["prev"] != prev or e["hash"] != digest(prev, e):
            return i
        prev = e["hash"]
    return None


def reg_add(db, sub):
    b = sub["bank"]
    acct_key = f"{(b['bank_country'] or sub['country']).upper()}|{b['account_number'].replace(' ', '').upper()}"
    db["registry"]["bank"][acct_key] = sub["legal_name"]
    db["registry"]["tax"][sub["tax_id"].upper().replace(" ", "")] = sub["legal_name"]


def flat(s):
    return {
        **{k: v for k, v in s.items() if k not in ("bank", "documents", "doc_text")},
        **{"bank." + k: v for k, v in s["bank"].items()},
    }


FN = {
    "legal_name": "Legal name",
    "country": "Country",
    "address": "Address",
    "contact_email": "Email",
    "tax_id": "Tax ID",
    "tax_country": "Tax country",
    "tax_type": "Tax type",
    "bank.account_holder": "Account holder",
    "bank.account_number": "Account / IBAN",
    "bank.bank_code": "Routing / IFSC",
    "bank.bank_country": "Bank country",
    "bank.bank_name": "Bank name",
    "bank.currency": "Currency",
}


def extract(name, data):
    try:
        if name.lower().endswith(".pdf"):
            from pypdf import PdfReader
            return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
        if name.lower().endswith(".txt"):
            return data.decode(errors="ignore")
    except Exception:
        pass
    return ""  # images/scans: no OCR -> routed for manual document review


def submit(db, sub, texts, blobs, actor):
    sync(db)
    sid = sub["submission_id"]
    rec = db["subs"].get(sid)
    n = len(rec["versions"]) + 1 if rec else 1
    res = engine.process({**sub, "doc_text": texts})
    issues = [i for i in res["reasons"] if i["severity"] != "INFO"]
    score, band = engine.risk(issues)
    files = {}
    for dn, (name, data) in blobs.items():
        if data is not None:
            (UP / sid).mkdir(parents=True, exist_ok=True)
            p = str(UP / sid / f"v{n}_{dn}_{Path(name).name}")
            Path(p).write_bytes(data)
        else:
            p = rec["versions"][-1]["files"].get(dn, {}).get("path")
        files[dn] = dict(name=name, path=p, text=texts[dn][:20000], expiry=sub["documents"][dn].get("expiry", ""))
    diff = []
    if rec:
        o, nw = rec["versions"][-1], flat(sub)
        old = flat(o["sub"])
        diff = [[FN.get(k, k), old.get(k, ""), nw.get(k, "")] for k in nw if nw.get(k) != old.get(k)]
        diff += [
            [LBL.get(d, d), o["files"].get(d, {}).get("name", "—"), f["name"]]
            for d, f in files.items()
            if o["files"].get(d, {}).get("name") != f["name"]
        ]
    ver = dict(n=n, ts=now(), sub=sub, files=files, issues=issues, status=res["status"], score=score, band=band)
    owner = "Vendor" if any(i["severity"] == "FIX" for i in issues) else "Reviewer" if issues else "—"
    old_v = rec["versions"] if rec else []
    rec = rec or dict(id=sid, sent=0)
    rec.update(
        name=sub["legal_name"],
        country=sub["country"],
        status=res["status"],
        owner=owner,
        score=score,
        band=band,
        override=None,
        versions=old_v + [ver],
    )
    db["subs"][sid] = rec
    top = next((i for sv in ("BLOCK", "REVIEW", "FIX") for i in issues if i["severity"] == sv), None)
    log(
        db,
        sid,
        f"Vendor ({sub['contact_email'] or 'no email'})",
        "Submitted" if n == 1 else "Resubmitted",
        f"{'Initial onboarding packet' if n == 1 else f'Updated submission v{n}'} · {len(files)} document(s) attached",
        diff or None,
    )
    log(db, sid, "System", "Validated", f"Outcome: {res['status']} · {len(issues)} issue(s) · Risk {score}/100 ({band})")
    if top:
        log(db, sid, "System", "Status set", f"Primary trigger [Rule {rule_of(top['code'])}]: {top['message']}")
    if res["status"] == "APPROVED":
        reg_add(db, sub)
    save(db)
    return rec


# ---------- sample scenarios & form helpers ----------
def S(**kw):
    d = dict(
        id="",
        legal="Acme Pvt. Ltd.",
        country="India",
        address="12 MG Road, Bengaluru",
        email="ap@acme.in",
        tax="27AAPFU0939F1ZV",
        holder="ACME PRIVATE LIMITED",
        acct="50100999888777",
        code="HDFC0001234",
        bcountry="India",
        bank="HDFC Bank",
        cur="INR",
        docs=["business_registration", "bank_proof", "tax_certificate"],
        exp_tax_certificate="2028-03-31",
    )
    d.update(kw)
    d.setdefault("tcountry", d["country"])
    d.setdefault("ttype", TTYPE[CC[d["country"]]])
    t, a = d.pop("syn_tax", d["tax"]), d.pop("syn_acct", d["acct"])
    txt = {
        "business_registration": f"Certificate of Incorporation. Company: {d['legal']}. Registered office: {d['address']}.",
        "bank_proof": f"Bank letter. Account holder: {d['holder']}. Account number: {a}. Code {d['code']}.",
        "tax_certificate": f"Tax registration certificate. Legal name {d['legal']}. Registration number {t}.",
    }
    d["synth"] = {k: txt[k] for k in d.pop("docs") if k in txt}
    return d


SAMPLES = {
    "Clean vendor (auto-approved)": (
        "All fields valid, matching bank account holder, and unexpired documents.",
        S(),
    ),
    "Incomplete packet: invalid tax ID, missing & expired docs": (
        "Demonstrates format checks (B1) alongside missing and expired document rules (A2).",
        S(tax="27AAPFU0939", docs=["business_registration", "tax_certificate"], exp_tax_certificate="2025-01-31"),
    ),
    "Cross-border: German entity with Indian tax ID & UK bank": (
        "Triggers cross-country tax and banking mismatch rules (C2) plus tax format mismatch.",
        S(
            legal="Berlin Logistik GmbH",
            country="Germany",
            holder="Berlin Logistik GmbH",
            acct="GB82WEST12345698765432",
            code="",
            bcountry="United Kingdom",
            bank="Barclays",
            cur="GBP",
        ),
    ),
    "Duplicate bank account collision (fraud block)": (
        "Account 50100234567890 already belongs to Sunrise Textiles Pvt Ltd in the vendor master (D1).",
        S(legal="Zenith Supplies Pvt Ltd", holder="Zenith Supplies Pvt Ltd", acct="50100234567890"),
    ),
    "Third-party bank account (individual payee)": (
        "Account holder is an individual instead of the legal entity, triggering C1 review.",
        S(legal="Northwind Traders Pvt Ltd", holder="Rajesh Kumar", acct="50100111222333"),
    ),
    "Document mismatch (uploaded PDFs contradict form)": (
        "Uploaded certificate and bank letter contain a different tax ID and account number (C3).",
        S(
            legal="Orion Metals Pvt Ltd",
            holder="Orion Metals Pvt Ltd",
            acct="50100555444333",
            syn_tax="29ZZZZZ9999Z1Z9",
            syn_acct="50100000000001",
        ),
    ),
    "Resubmission 1/2: initial submission missing bank letter": (
        "Submit step 1 first, then load step 2 with the same ID to inspect diff & bank-change review.",
        S(id="VC-2026-RESUB", docs=["business_registration", "tax_certificate"], exp_tax_certificate=""),
    ),
    "Resubmission 2/2: bank letter added, account changed": (
        "Reuses ID VC-2026-RESUB with a changed bank account, triggering Rule D4 callback review.",
        S(id="VC-2026-RESUB", acct="50100777666555", exp_tax_certificate=""),
    ),
    "Unsupported country: Singapore entity (manual review)": (
        "Routes an entity from a country without automated tax/bank format rules to compliance review (A1).",
        S(
            legal="Merlion Systems Pte Ltd",
            country="Singapore",
            address="10 Marina Blvd, Singapore",
            email="ap@merlion.sg",
            tax="201912345K",
            holder="Merlion Systems Pte Ltd",
            acct="737500192837",
            code="DBSSSGSG",
            bcountry="Singapore",
            bank="DBS Bank",
            cur="SGD",
            ttype="GST",
        ),
    ),
}


def reset_new():
    for k in [k for k in st.session_state if k.startswith("new_")]:
        del st.session_state[k]


def on_country_change():
    c_name = st.session_state.get("new_country", "India")
    cc = CC.get(c_name, "IN")
    st.session_state.new_bcountry = c_name
    st.session_state.new_tcountry = c_name
    st.session_state.new_ttype = TTYPE.get(cc, "VAT")
    st.session_state.new_cur = DEFAULT_CUR.get(cc, "EUR")


def load_sample():
    choice = st.session_state.sample
    entry = SAMPLES.get(choice)
    if entry:
        _, d = entry
        reset_new()
        st.session_state.new_onfile = {}
        for k, v in d.items():
            st.session_state["new_" + k] = v


def defaults_from(sub, files):
    b = sub["bank"]
    d = dict(
        id=sub["submission_id"],
        legal=sub["legal_name"],
        country=REV.get(sub["country"], "India"),
        address=sub["address"],
        email=sub["contact_email"],
        tax=sub["tax_id"],
        holder=b["account_holder"],
        acct=b["account_number"],
        code=b.get("bank_code", ""),
        bcountry=REV.get(b["bank_country"], "India"),
        bank=b.get("bank_name", ""),
        cur=b.get("currency", "EUR"),
        tcountry=REV.get(sub.get("tax_country") or sub["country"], "India"),
        ttype=sub.get("tax_type") or TTYPE.get(sub["country"], "VAT"),
    )
    d.update({f"exp_{k}": v.get("expiry", "") for k, v in files.items()})
    return d


def prefill(rec):
    v = rec["versions"][-1]
    reset_new()
    for k, x in defaults_from(v["sub"], v["files"]).items():
        st.session_state["new_" + k] = x
    st.session_state.new_synth = {}
    st.session_state.new_onfile = v["files"]
    st.session_state.view = "New"
    st.session_state.pop("open_id", None)


# ---------- New Submission View ----------
def step_header(num, title, desc):
    st.markdown(
        f"<div class='vc-sec-title'><span class='vc-step-num'>{num}</span>{esc(title)}</div>"
        f"<div class='vc-hint' style='margin-bottom:10px'>{esc(desc)}</div>",
        unsafe_allow_html=True,
    )


def view_new(db, me):
    ss = st.session_state
    defaults = dict(
        id="",
        legal="",
        country="India",
        address="",
        email="",
        tax="",
        holder="",
        acct="",
        code="",
        bcountry="India",
        bank="",
        cur="EUR",
        tcountry="India",
        ttype="GST",
    )
    for n, v in defaults.items():
        ss.setdefault(f"new_{n}", v)
    synth, onfile = ss.get("new_synth", {}), ss.get("new_onfile", {})

    h1, h2 = st.columns([4, 1.3])
    h1.markdown(
        "<div class='vc-page-head'><h1>New vendor submission</h1>"
        "<div class='vc-sub'>Enter supplier entity, banking, and tax records to run automated pre-onboarding checks.</div></div>",
        unsafe_allow_html=True,
    )
    if h2.button("Clear form", use_container_width=True):
        reset_new()
        ss.sample = "Choose a sample scenario…"
        st.rerun()

    with st.container(border=True):
        s1, s2 = st.columns([2.2, 3])
        s1.markdown("**Test with a sample scenario**")
        s1.caption("Pre-fills the form and synthetic documents so you can test validation rules immediately.")
        pick = s2.selectbox(
            "Sample scenario",
            ["Choose a sample scenario…"] + list(SAMPLES),
            key="sample",
            on_change=load_sample,
            label_visibility="collapsed",
        )
        if pick in SAMPLES:
            s2.caption(f"Scenario: {SAMPLES[pick][0]}")

    st.write("")
    with st.container(border=True):
        step_header(1, "Company identity", "Registered legal entity details and primary AP contact.")
        c1, c2 = st.columns(2)
        c1.text_input("Legal entity name", key="new_legal", placeholder="e.g., Acme Pvt. Ltd.")
        c2.selectbox("Country of registration", list(CC), key="new_country", on_change=on_country_change)
        st.text_input("Registered business address", key="new_address", placeholder="Street, city, postal code")
        c1, c2 = st.columns(2)
        c1.text_input("Accounts payable / contact email", key="new_email", placeholder="ap@vendor.com")
        c2.text_input(
            "Submission ID (optional)",
            key="new_id",
            placeholder="Auto-generated if blank; reuse an ID to resubmit",
        )

        st.markdown("<div class='vc-hr' style='margin:14px 0'></div>", unsafe_allow_html=True)
        step_header(2, "Banking & settlement", "Beneficiary account details checked against format rules and the vendor master.")
        c1, c2 = st.columns(2)
        c1.text_input("Account holder name", key="new_holder", placeholder="Must match legal entity name")
        c2.text_input("Account number or IBAN", key="new_acct", placeholder="e.g., DE89370400440532013000")
        c1, c2, c3, c4 = st.columns([2, 1.1, 0.9, 1.2])
        c1.text_input("Bank name", key="new_bank", placeholder="e.g., Deutsche Bank AG")
        c2.selectbox("Bank country", list(CC), key="new_bcountry")
        c3.selectbox("Currency", CURRENCIES, key="new_cur")
        bcc = CC[ss.new_bcountry]
        code_lbl = {"IN": "IFSC code", "US": "ABA routing (9 digits)"}.get(bcc, "BIC / SWIFT / bank code")
        c4.text_input(code_lbl, key="new_code", placeholder="HDFC0001234" if bcc == "IN" else "021000021" if bcc == "US" else "Optional for IBAN")

        st.markdown("<div class='vc-hr' style='margin:14px 0'></div>", unsafe_allow_html=True)
        step_header(3, "Tax registration", "Tax identifier validated against country-specific patterns.")
        c1, c2, c3 = st.columns(3)
        c1.selectbox("Tax country", list(CC), key="new_tcountry")
        c2.selectbox("Registration type", ["VAT", "GST", "EIN"], key="new_ttype")
        c3.text_input("Tax ID", key="new_tax", placeholder="Enter GSTIN, EIN, or VAT number")
        tcc = CC[ss.new_tcountry]
        ex_map = {
            "IN": "15-character GSTIN (e.g., 27AAPFU0939F1ZV)",
            "US": "9-digit EIN as NN-NNNNNNN (e.g., 12-3456789)",
            "GB": "GB + 9 or 12 digits (e.g., GB123456782)",
            "DE": "DE + 9 digits (e.g., DE812940512)",
        }
        if tcc in engine.TAX_FORMATS:
            c3.markdown(f"<div class='vc-hint'>Expected format: {ex_map[tcc]}</div>", unsafe_allow_html=True)
            if ss.new_tax:
                norm_tax = ss.new_tax.upper().replace(" ", "")
                if engine.TAX_FORMATS[tcc].match(norm_tax):
                    c3.markdown(f"<div class='vc-ok-hint'>✓ Valid {esc(ss.new_tcountry)} format</div>", unsafe_allow_html=True)
                else:
                    c3.markdown(
                        "<style>.st-key-new_tax input{color:#991B1B}.st-key-new_tax [data-baseweb=base-input]{border:1px solid #DC2626!important;background:#FEF2F2!important}</style>"
                        f"<div class='vc-err-hint'>⚠ Invalid {esc(ss.new_tcountry)} format</div>",
                        unsafe_allow_html=True,
                    )
        else:
            c3.markdown(f"<div class='vc-hint'>No automated format rule for {esc(ss.new_tcountry)}; routed for manual compliance review.</div>", unsafe_allow_html=True)

        st.markdown("<div class='vc-hr' style='margin:14px 0'></div>", unsafe_allow_html=True)
        step_header(
            4,
            "Supporting documents",
            "Upload PDF, PNG, JPG, or TXT files (max 5 MB each). Text in PDF and TXT files is cross-checked against the form.",
        )
        need = ["business_registration", "tax_certificate", "bank_proof"] + (["w9"] if CC[ss.new_country] == "US" else [])
        ups = {}
        ready_count = 0
        for col, dn in zip(st.columns(len(need)), need):
            with col:
                with st.container(border=True):
                    st.markdown(f"**{LBL[dn]}**")
                    ups[dn] = st.file_uploader(
                        LBL[dn],
                        type=["pdf", "png", "jpg", "jpeg", "txt"],
                        key=f"new_up_{dn}",
                        label_visibility="collapsed",
                    )
                    ss.setdefault(f"new_exp_{dn}", "")
                    st.text_input(
                        "Expiry date (optional)",
                        key=f"new_exp_{dn}",
                        placeholder="YYYY-MM-DD",
                    )
                    if ups[dn]:
                        ready_count += 1
                        st.markdown(f"<div class='vc-doc-status vc-doc-ok'>✓ Attached: {esc(ups[dn].name)}</div>", unsafe_allow_html=True)
                    elif dn in synth:
                        ready_count += 1
                        st.markdown("<div class='vc-doc-status vc-doc-ok'>✓ Sample document ready</div>", unsafe_allow_html=True)
                    elif dn in onfile:
                        ready_count += 1
                        st.markdown(f"<div class='vc-doc-status vc-doc-ok'>✓ On file: {esc(onfile[dn]['name'])}</div>", unsafe_allow_html=True)
                    else:
                        st.markdown("<div class='vc-doc-status vc-doc-miss'>Missing · required</div>", unsafe_allow_html=True)

        st.markdown("<div class='vc-hr' style='margin:16px 0'></div>", unsafe_allow_html=True)
        f1, f2 = st.columns([4.5, 1.6])
        f1.markdown(
            f"<div class='vc-hint' style='padding-top:6px'><b>{ready_count} of {len(need)}</b> required documents ready · "
            "Automated checks run against format rules, document text, and the vendor master.</div>",
            unsafe_allow_html=True,
        )
        go_btn = f2.button("Run Validation →", type="primary", use_container_width=True)

    if go_btn:
        out = collect(need, ups, synth, onfile)
        if out:
            with st.status("Running automated onboarding checks…", expanded=True) as status_box:
                rec = submit(db, *out, me)
                render_stages(rec["versions"][-1]["issues"])
                status_box.update(label=f"Validation complete · {rec['status']}", state="complete")
            time.sleep(0.45)
            ss.open_id = rec["id"]
            reset_new()
            st.rerun()


def collect(need, ups, synth, onfile):
    ss = st.session_state
    docs, texts, blobs = {}, {}, {}
    for dn in need:
        exp = ss.get(f"new_exp_{dn}", "").strip()
        try:
            if exp:
                datetime.strptime(exp, "%Y-%m-%d")
        except ValueError:
            st.error(f"{LBL[dn]}: expiry date must use YYYY-MM-DD format (for example, 2027-12-31).")
            return None
        up = ups.get(dn)
        if up is not None:
            if up.size > 5 * 1024 * 1024:
                st.error(f"{up.name} exceeds the 5 MB file size limit.")
                return None
            data, name = up.getvalue(), up.name
            txt = extract(name, data)
        elif synth.get(dn):
            data, name, txt = synth[dn].encode(), f"sample_{dn}.txt", synth[dn]
        elif dn in onfile:
            data, name, txt = None, onfile[dn]["name"], onfile[dn]["text"]
        else:
            continue
        docs[dn] = {"expiry": exp} if exp else {}
        texts[dn] = txt
        blobs[dn] = (name, data)
    g = lambda n: ss[f"new_{n}"].strip()
    sub = dict(
        submission_id=g("id") or "VC-2026-" + datetime.now().strftime("%m%d%H%M%S"),
        legal_name=g("legal"),
        country=CC[ss.new_country],
        address=g("address"),
        contact_email=g("email"),
        tax_id=g("tax"),
        tax_country=CC[ss.new_tcountry],
        tax_type=ss.new_ttype,
        bank=dict(
            account_holder=g("holder"),
            account_number=g("acct"),
            bank_code=g("code"),
            bank_country=CC[ss.new_bcountry],
            bank_name=g("bank"),
            currency=ss.new_cur,
        ),
        documents=docs,
    )
    return sub, texts, blobs


def stage(c):
    if c in ("MISSING_FIELD", "INVALID_EMAIL", "UNSUPPORTED_COUNTRY"):
        return "Completeness"
    if c in ("DUPLICATE_VENDOR", "BANK_ACCOUNT_COLLISION", "TAX_ID_COLLISION"):
        return "Duplicates"
    if c.startswith("TAX_"):
        return "Tax ID"
    if c.startswith("BANK_FORMAT") or c == "BANK_COUNTRY_MISMATCH":
        return "Bank details"
    if c.startswith("NAME_"):
        return "Name match"
    if c.startswith("DOC_"):
        return "Documents"
    return "Resubmission"


def render_stages(issues):
    for s in STAGES:
        time.sleep(0.18)
        hit = [i for i in issues if stage(i["code"]) == s]
        w = next((v for v in ("BLOCK", "REVIEW", "FIX") if any(i["severity"] == v for i in hit)), None)
        icon = {"BLOCK": "⛔", "REVIEW": "👁️", "FIX": "⚠️", None: "✅"}[w]
        detail = f" · {len(hit)} finding(s)" if hit else " · passed"
        st.markdown(f"{icon} **{s}**{detail}")


# ---------- Queue View ----------
def pill(s):
    return f"<span class='vc-pill s-{esc(s)}'>● {esc(s.title())}</span>"


def view_queue(db):
    ss = st.session_state
    subs = list(db["subs"].values())
    n = lambda s: sum(r["status"] == s for r in subs)
    approved_n, pending_n, rejected_n = n("APPROVED"), n("PENDING"), n("REJECTED")
    vendor_wait = sum(r["status"] == "PENDING" and r.get("owner") == "Vendor" for r in subs)
    rev_wait = sum(r["status"] == "PENDING" and r.get("owner") == "Reviewer" for r in subs)

    h1, h2 = st.columns([4.8, 1.5])
    h1.markdown(
        "<div class='vc-page-head'><h1>Submission queue</h1>"
        "<div class='vc-sub'>Monitor automated onboarding decisions, resolve flagged risks, and manage vendor follow-ups.</div></div>",
        unsafe_allow_html=True,
    )
    if h2.button("+ New submission", type="primary", use_container_width=True):
        go("New")
        st.rerun()

    kpis = [
        ("Total submissions", len(subs), "#0F766E", f"{len(db['audit'])} audit event(s) logged"),
        ("Approved", approved_n, "#10B981", f"{(approved_n / len(subs) * 100):.0f}% auto/manual approval rate" if subs else "Ready for payment"),
        ("Pending action", pending_n, "#D97706", f"{vendor_wait} vendor · {rev_wait} reviewer" if pending_n else "No open items"),
        ("Rejected", rejected_n, "#DC2626", "Blocked or manually declined"),
    ]
    for col, (title, val, accent, foot) in zip(st.columns(4), kpis):
        col.markdown(
            f"<div class='vc-kpi' style='--kpi-accent:{accent}'>"
            f"<div class='vc-kpi-top'><span class='vc-kpi-lbl'>{esc(title)}</span>"
            f"<span class='vc-dot' style='background:{accent}'></span></div>"
            f"<div class='vc-kpi-val'>{val}</div>"
            f"<div class='vc-kpi-foot'>{esc(foot)}</div></div>",
            unsafe_allow_html=True,
        )

    st.write("")
    with st.container(border=True):
        f1, f2, f3 = st.columns([3.4, 1.2, 1.2])
        q = f1.text_input("Search", placeholder="Search by vendor name, submission ID, or country…", label_visibility="collapsed")
        st_filter = f2.selectbox("Status", ["All statuses", "PENDING", "APPROVED", "REJECTED"], label_visibility="collapsed")
        rk_filter = f3.selectbox("Risk", ["All risk levels", "High", "Medium", "Low"], label_visibility="collapsed")

        W = [2.7, 1.3, 1.15, 1.2, 1.35, 1.25, 1.05]
        headers = ["Vendor", "Country", "Submitted", "Status", "Next owner", "Risk", ""]
        for c, t in zip(st.columns(W), headers):
            c.markdown(f"<div class='vc-th'>{esc(t)}</div>", unsafe_allow_html=True)
        st.markdown("<div class='vc-hr' style='margin:0 0 6px'></div>", unsafe_allow_html=True)

        rows = [
            r
            for r in sorted(subs, key=lambda r: r["versions"][-1]["ts"], reverse=True)
            if (st_filter.startswith("All") or r["status"] == st_filter)
            and (rk_filter.startswith("All") or r.get("band") == rk_filter)
            and q.lower() in (r["name"] + r["id"] + country_name(r["country"])).lower()
        ]

        if not subs:
            st.info("Your queue is empty. Create a new vendor submission or load 5 sample vendors to explore the workflow.")
            if st.button("Load demo vendors (5 cases)", type="primary"):
                demo_seed(db)
                st.rerun()
        elif not rows:
            st.info("No submissions match your current search or filter criteria.")
        else:
            for r in rows:
                c = st.columns(W, vertical_alignment="center")
                v = r["versions"][-1]
                ver_tag = f"<span class='vc-tag'>Resubmission v{v['n']}</span>" if v["n"] > 1 else ""
                ov_tag = "<span class='vc-tag' style='background:#FEF3C7;color:#92400E'>Overridden</span>" if r.get("override") else ""
                c[0].markdown(
                    f"<div class='vc-vn'>{esc(r['name'])}{ver_tag}{ov_tag}</div>"
                    f"<span class='vc-ref'>{esc(r['id'])}</span>",
                    unsafe_allow_html=True,
                )
                c[1].markdown(f"<div class='vc-cell'>{esc(country_name(r['country']))}</div>", unsafe_allow_html=True)
                c[2].markdown(f"<div class='vc-cell'>{esc(r['versions'][0]['ts'][:10])}</div>", unsafe_allow_html=True)
                c[3].markdown(pill(r["status"]), unsafe_allow_html=True)
                owner_txt = {"Vendor": "Vendor (fix)", "Reviewer": "Compliance", "—": "Completed"}.get(r.get("owner", "—"), r.get("owner", "—"))
                c[4].markdown(f"<div class='vc-cell'>{esc(owner_txt)}</div>", unsafe_allow_html=True)
                c[5].markdown(
                    f"<span class='vc-pill r-{esc(r['band'])}'>{esc(r['band'])} · {r['score']}</span>",
                    unsafe_allow_html=True,
                )
                if c[6].button("Review →", key="rv" + r["id"], type="primary" if r is rows[0] else "secondary", use_container_width=True):
                    ss.open_id = r["id"]
                    st.rerun()
                st.markdown("<div class='vc-hr'></div>", unsafe_allow_html=True)

        foot_l, foot_r = st.columns([3.8, 1.5])
        foot_l.caption(f"Showing {len(rows)} of {len(subs)} submission(s)")
        if rows:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["Vendor", "Submission ID", "Country", "Status", "Overridden", "Pending Owner", "Risk Score", "Risk Band"])
            for r in rows:
                w.writerow([
                    r["name"],
                    r["id"],
                    country_name(r["country"]),
                    r["status"],
                    "Yes" if r.get("override") else "No",
                    r.get("owner", "—"),
                    r["score"],
                    r["band"],
                ])
            foot_r.download_button(
                f"Export CSV ({len(rows)})",
                buf.getvalue(),
                "vendorcheck_submissions.csv",
                mime="text/csv",
                use_container_width=True,
            )


# ---------- Detail Review View ----------
def compose(rec, v=None):
    v = v or rec["versions"][-1]
    fx = [i for i in v["issues"] if i["severity"] == "FIX"]
    extra = any(i["severity"] in ("REVIEW", "BLOCK") for i in v["issues"])
    status = rec["status"] if v is rec["versions"][-1] else v["status"]
    if status == "APPROVED":
        subj = f"Onboarding approved: {rec['name']} ({rec['id']})"
        body = "Your vendor onboarding profile has been approved and activated for invoicing and payments."
    elif status == "REJECTED":
        subj = f"Onboarding status update: {rec['name']} ({rec['id']})"
        body = "We are unable to complete your vendor onboarding at this time. Please contact your procurement representative and quote this reference ID."
    else:
        subj = f"Action required: Clarify onboarding details for {rec['name']} ({rec['id']})"
        if fx:
            items = "\n".join(f"  {idx}. [Rule {rule_of(i['code'])}] {i['message']}" for idx, i in enumerate(fx, 1))
            body = f"Thank you for submitting your vendor onboarding packet. Before we can finalize approval, please update the following item(s):\n\n{items}"
        else:
            body = "Thank you for your recent submission. Our compliance team is completing an internal verification check and will follow up within 3 business days."
        if fx and extra:
            body += "\n\nSome items are also undergoing additional compliance verification; our team will follow up within 3 business days."
    return f"Subject: {subj}\n\nHello {rec['name']} team,\n\n{body}\n\nRegards,\nProcurement Operations · VendorCheck"


def view_detail(db, sid, me):
    ss = st.session_state
    rec = db["subs"][sid]
    versions = rec["versions"]
    latest_v = versions[-1]

    nav1, nav2, nav3 = st.columns([1.6, 3.2, 1.5], vertical_alignment="center")
    if nav1.button("← Back to queue", use_container_width=True):
        ss.pop("open_id", None)
        st.rerun()

    ordered_ids = sorted(db["subs"], key=lambda i: db["subs"][i]["versions"][-1]["ts"], reverse=True)
    picked = nav2.selectbox(
        "Switch vendor",
        ordered_ids,
        index=ordered_ids.index(sid),
        format_func=lambda i: f"{db['subs'][i]['name']} ({i}) · {db['subs'][i]['status']}",
        label_visibility="collapsed",
    )
    if picked != sid:
        ss.open_id = picked
        st.rerun()

    with nav3.popover("Reviewer override", use_container_width=True):
        st.markdown("**Manual decision override**")
        st.caption("All manual overrides are permanently recorded in the hash-chained audit log.")
        new_status = st.selectbox("New status", [o for o in ["APPROVED", "REJECTED", "PENDING"] if o != rec["status"]])
        why = st.text_area("Justification (required, 10+ characters)", placeholder="Explain why you are overriding the automated outcome…")
        if rec["band"] == "High":
            st.warning("High-risk submission: ensure supporting evidence is verified before overriding.")
        if st.button("Apply override", type="primary", use_container_width=True):
            if len(why.strip()) < 10:
                st.error("Please enter a clear justification of at least 10 characters.")
            else:
                log(db, sid, me, f"Override {rec['status']} → {new_status}", why.strip())
                rec.update(
                    status=new_status,
                    owner="—" if new_status != "PENDING" else "Reviewer",
                    override=dict(by=me, reason=why.strip()),
                )
                if new_status == "APPROVED":
                    reg_add(db, latest_v["sub"])
                save(db)
                ss.pop(f"msg{sid}{latest_v['n']}", None)
                st.rerun()

    if len(versions) > 1:
        ver_nums = [ver["n"] for ver in versions]
        h_left, h_right = st.columns([4, 1.8], vertical_alignment="center")
        sel_n = h_right.selectbox(
            "Submission version",
            list(reversed(ver_nums)),
            format_func=lambda num: f"Version v{num}" + (" (Latest)" if num == ver_nums[-1] else " (Historical)"),
            key=f"ver_sel_{sid}",
        )
        v = next(ver for ver in versions if ver["n"] == sel_n)
    else:
        h_left = st.container()
        v = latest_v

    is_latest = v is latest_v
    sub = v["sub"]
    iss = v["issues"]
    eff_status = rec["status"] if is_latest else v["status"]
    eff_band = rec["band"] if is_latest else v["band"]
    eff_score = rec["score"] if is_latest else v["score"]

    ver_pill = f"<span class='vc-tag'>v{v['n']} · {'Latest' if is_latest else 'Historical'}</span>"
    ov_pill = "<span class='vc-tag' style='background:#FEF3C7;color:#92400E'>Overridden</span>" if (is_latest and rec.get("override")) else ""
    h_left.markdown(
        f"<div class='vc-page-head' style='margin-top:6px'><h1>{esc(rec['name'])} {ver_pill} {ov_pill}</h1>"
        f"<div class='vc-sub'><span class='vc-ref' style='display:inline'>{esc(sid)}</span> · "
        f"{esc(country_name(sub['country']))} · Submitted {esc(fmt_ts(v['ts']))}</div></div>",
        unsafe_allow_html=True,
    )

    if not is_latest:
        st.info(f"Viewing historical snapshot v{v['n']} ({v['status']}). Switch to v{latest_v['n']} above for the current decision.")

    top = next((i for sv in ("BLOCK", "REVIEW", "FIX") for i in iss if i["severity"] == sv), None)
    if eff_status == "APPROVED":
        cls, ico, head, desc = "ok", "✓", "APPROVED · Ready for payment", "All automated onboarding and risk checks passed."
    elif eff_status == "REJECTED":
        cls, ico, head, desc = "bad", "✕", "REJECTED · Onboarding blocked", esc(top["message"]) if top else "A critical policy or fraud signal was detected."
    else:
        cls, ico = "", "!"
        if is_latest and rec.get("owner") == "Reviewer":
            head = "PENDING · Needs compliance review"
        elif not is_latest and not any(i["severity"] == "FIX" for i in iss):
            head = "PENDING · Needed compliance review"
        else:
            head = "PENDING · Waiting on vendor action"
        desc = esc(top["message"]) if top else "Submission requires additional review before approval."
    if is_latest and rec.get("override"):
        desc = f"Manual override by <b>{esc(rec['override']['by'])}</b>: {esc(rec['override']['reason'])}"

    bar_color = "#DC2626" if eff_band == "High" else "#D97706" if eff_band == "Medium" else "#10B981"
    st.markdown(
        f"<div class='vc-banner {cls}'>"
        f"<div class='vc-banner-ico'>{ico}</div>"
        f"<div class='vc-banner-body'><div class='vc-banner-title'>{head}</div><div class='vc-banner-desc'>{desc}</div></div>"
        f"<div class='vc-risk-box'><span class='vc-pill r-{esc(eff_band)}'>{esc(eff_band)} risk · {eff_score}/100</span>"
        f"<div class='vc-risk-bar'><div class='vc-risk-fill' style='width:{max(6, eff_score)}%;background:{bar_color}'></div></div></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    L, R = st.columns([1.1, 1], gap="medium")
    cc = sub["country"]
    m = 3 + (cc == "US")
    rows_html, passed, cur_sec = "", 0, None
    for code, sc, ok_tpl, fails in CHECKS:
        bad = [i for i in iss if i["code"] in fails]
        if not bad:
            passed += 1
        if sc != cur_sec:
            rows_html += f"<div class='vc-sec'>{esc(sc)}</div>"
            cur_sec = sc
        prev_txt = "Initial submission; no prior banking changes." if v["n"] == 1 else "Bank details unchanged since the previous submission."
        if bad:
            txt = esc(" ".join(i["message"] for i in bad[:2]))
        else:
            txt = esc(ok_tpl.format(n=len(v["files"]), m=m, tax=sub["tax_id"], cc=cc, cc_name=country_name(cc), prev=prev_txt))
        k = "bad" if any(i["severity"] == "BLOCK" for i in bad) else "warn" if bad else ""
        sym = "×" if k == "bad" else "!" if bad else "✓"
        rows_html += (
            f"<div class='vc-chk {k}'>"
            f"<span class='vc-code'>{code}</span>"
            f"<span class='vc-ic {k or 'ok'}'>{sym}</span>"
            f"<span>{txt}</span></div>"
        )

    L.markdown(
        f"<div class='vc-card'>"
        f"<div style='display:flex;justify-content:space-between;align-items:center'>"
        f"<h3>Validation checklist</h3>"
        f"<span class='vc-tag'>{passed} of {len(CHECKS)} passed</span></div>"
        f"<div class='vc-card-sub'>Automated completeness, format, cross-field, and fraud rules</div>"
        f"{rows_html}</div>",
        unsafe_allow_html=True,
    )

    b_ = sub["bank"]
    sc_ = engine.name_score(sub["legal_name"], b_["account_holder"])
    c1_hit = any(i["code"] in CHECKS[4][3] for i in iss)
    d1_hit = any(i["code"] in CHECKS[7][3] for i in iss)
    b1_hit = any(i["code"] in (CHECKS[2][3] | {"TAX_COUNTRY_MISMATCH"}) for i in iss)
    kv = lambda a, val: f"<div class='vc-kv'><span>{esc(a)}</span><span>{esc(val)}</span></div>"

    holder_html = (
        f"<div class='vc-hl'><div><small>Rule C1 · Name mismatch vs {esc(sub['legal_name'])} ({sc_:.0%} similarity)</small>Account holder</div><b>{esc(b_['account_holder'])}</b></div>"
        if c1_hit
        else kv("Account holder", b_["account_holder"])
    )
    acct_html = (
        f"<div class='vc-hl bad'><div><small>Rule D1 · Duplicate / collision detected in vendor master</small>Account / IBAN</div><b>{esc(b_['account_number'])}</b></div>"
        if d1_hit
        else kv("Account / IBAN", b_["account_number"])
    )
    tax_html = (
        f"<div class='vc-hl'><div><small>Rule B1 / C2 · Tax ID or country requires attention</small>Tax ID</div><b>{esc(sub['tax_id'] or '—')}</b></div>"
        if b1_hit
        else kv("Tax ID", sub["tax_id"] or "—")
    )
    chips = "".join(
        f"<span class='vc-chip'>📄 {esc(LBL.get(dn, dn))}: {esc(f['name'])}"
        + (f" (exp {esc(f['expiry'])})" if f.get("expiry") else "")
        + "</span>"
        for dn, f in v["files"].items()
    ) or "<span class='vc-hint'>No documents attached.</span>"

    R.markdown(
        f"<div class='vc-card'>"
        f"<h3>Submission profile</h3>"
        f"<div class='vc-card-sub'>Flagged or mismatched fields are highlighted inline</div>"
        f"<div class='vc-sec'>Company details</div>"
        f"{kv('Legal entity name', sub['legal_name'] or '—')}"
        f"{kv('Registration country', country_name(cc))}"
        f"{kv('Registered address', sub['address'] or '—')}"
        f"{kv('Contact email', sub['contact_email'] or '—')}"
        f"<div class='vc-sec'>Banking</div>"
        f"{holder_html}"
        f"{acct_html}"
        f"{kv('Bank name', b_.get('bank_name') or '—')}"
        f"{kv('Bank country / Currency', country_name(b_.get('bank_country')) + ' · ' + (b_.get('currency') or '—'))}"
        f"<div class='vc-sec'>Tax registration</div>"
        f"{tax_html}"
        f"{kv('Type / Tax country', (sub.get('tax_type') or '—') + ' · ' + country_name(sub.get('tax_country') or cc))}"
        f"<div class='vc-sec'>Attached documents</div>"
        f"{chips}</div>",
        unsafe_allow_html=True,
    )

    with R.expander("Audit history & quick links", expanded=False):
        if st.button("Open full audit timeline →", use_container_width=True):
            ss.view = "Audit"
            ss.audit_id = sid
            ss.pop("open_id", None)
            st.rerun()

    st.write("")
    with st.container(border=True):
        st.markdown(
            "<h3>Document &amp; extracted-text inspection</h3>"
            "<div class='vc-card-sub'>Inspect attached images and extracted PDF/TXT content used in cross-field Rule C3 checks</div>",
            unsafe_allow_html=True,
        )
        if not v["files"]:
            st.info("No documents were attached to this submission version.")
        else:
            doc_keys = list(v["files"].keys())
            tabs = st.tabs([LBL.get(dn, dn) for dn in doc_keys])
            for tab, dn in zip(tabs, doc_keys):
                f = v["files"][dn]
                doc_issues = [i for i in iss if i.get("field") == f"documents.{dn}"]
                with tab:
                    d1, d2 = st.columns([3.5, 1.4], vertical_alignment="center")
                    exp_txt = f" · Expiry: `{f['expiry']}`" if f.get("expiry") else ""
                    d1.markdown(f"**{esc(f['name'])}**{exp_txt}")
                    fp = Path(f["path"]) if f.get("path") else None
                    if fp and fp.exists():
                        d2.download_button(
                            "Download file",
                            fp.read_bytes(),
                            f["name"],
                            key=f"dl{dn}{v['n']}",
                            use_container_width=True,
                        )
                    for di in doc_issues:
                        if di["severity"] == "REVIEW":
                            st.warning(di["message"])
                        else:
                            st.error(di["message"])
                    if not doc_issues:
                        st.success("Document passed automated checks.")

                    ext_lower = f["name"].lower()
                    if fp and fp.exists() and ext_lower.endswith((".png", ".jpg", ".jpeg")):
                        st.image(str(fp), caption=f["name"], use_container_width=True)
                    elif f.get("text"):
                        st.caption("Extracted text preview:")
                        st.code(f["text"][:2000], language="text")
                    else:
                        st.caption("No machine-readable text available (scanned image or empty PDF).")

    st.write("")
    with st.container(border=True):
        mk = f"msg{sid}{v['n']}"
        ss.setdefault(mk, compose(rec, v))
        mh1, mh2 = st.columns([4, 1.3])
        mh1.markdown(
            f"<h3>Outgoing vendor communication</h3>"
            f"<div class='vc-card-sub'>Auto-drafted from validation rules · Recipient: <b>{esc(sub['contact_email'] or 'No email provided')}</b></div>",
            unsafe_allow_html=True,
        )
        if rec.get("sent", 0):
            mh2.markdown(f"<div style='text-align:right;padding-top:4px'><span class='vc-pill s-APPROVED'>Sent {rec['sent']}×</span></div>", unsafe_allow_html=True)

        if ss.get("edit" + mk):
            st.text_area("Draft message", key=mk, height=230, label_visibility="collapsed")
        else:
            raw_msg = ss[mk]
            first_line, _, rest = raw_msg.partition("\n\n")
            subj_txt = first_line.replace("Subject:", "").strip() if first_line.startswith("Subject:") else f"Onboarding update ({sid})"
            body_txt = rest if first_line.startswith("Subject:") else raw_msg
            st.markdown(
                f"<div class='vc-msg-head'><b>To:</b> {esc(sub['contact_email'] or '—')} &nbsp;&nbsp;|&nbsp;&nbsp; <b>Subject:</b> {esc(subj_txt)}</div>"
                f"<div class='vc-msg-body'>{esc(body_txt)}</div>",
                unsafe_allow_html=True,
            )

        _, b1, b2, b3 = st.columns([3.4, 1.2, 1.8, 1.3])
        if b1.button("Edit draft" if not ss.get("edit" + mk) else "Preview draft", key="ed" + mk, use_container_width=True):
            ss["edit" + mk] = not ss.get("edit" + mk)
            st.rerun()
        if b2.button("Simulate resubmission", key="rs" + mk, help="Prefill the submission form with this vendor to test corrections", use_container_width=True):
            prefill(rec)
            st.rerun()
        if b3.button("Log & send", type="primary", key="sd" + mk, use_container_width=True):
            rec["sent"] = rec.get("sent", 0) + 1
            log(db, sid, me, "Message sent", f"Vendor notification logged for {sub['contact_email'] or 'vendor contact'}")
            save(db)
            st.toast("Vendor message logged in audit trail.")
            st.rerun()


# ---------- Audit Log View ----------
def view_audit(db):
    ss = st.session_state
    st.markdown(
        "<div class='vc-page-head'><h1>Audit log</h1>"
        "<div class='vc-sub'>Tamper-evident SHA-256 hash chain recording submissions, automated decisions, overrides, and field-level diffs.</div></div>",
        unsafe_allow_html=True,
    )

    bad = chain_ok(db)
    if bad is None:
        st.success(f"Integrity verified · All {len(db['audit'])} audit entries match the SHA-256 hash chain.")
    else:
        st.error(f"Hash chain verification failed at entry #{bad + 1}.")

    if not db["subs"]:
        st.info("No audit events recorded yet. Submit a vendor or load demo data from the Submission Queue.")
        return

    ordered_ids = sorted(db["subs"], key=lambda i: db["subs"][i]["versions"][-1]["ts"], reverse=True)
    sid = ss.get("audit_id") if ss.get("audit_id") in db["subs"] else ordered_ids[0]

    a1, a2 = st.columns([3.5, 1.5], vertical_alignment="center")
    picked = a1.selectbox(
        "Select vendor",
        ordered_ids,
        index=ordered_ids.index(sid),
        format_func=lambda i: f"{db['subs'][i]['name']} ({i}) · {db['subs'][i]['status']}",
        label_visibility="collapsed",
    )
    if picked != sid:
        ss.audit_id = picked
        st.rerun()
    if a2.button("Open review →", type="primary", use_container_width=True):
        ss.open_id = sid
        st.rerun()

    rec = db["subs"][sid]
    events = list(reversed([e for e in db["audit"] if e["sub"] == sid]))
    ev_html = ""
    for e in events:
        action_key = e["action"].split(" ")[0]
        diff_rows = "".join(
            f"<div><b>{esc(x[0])}:</b> <s>{esc(x[1] or '—')}</s> → {esc(x[2] or '—')}</div>"
            for x in e.get("diff", [])
        )
        diff_block = f"<div class='vc-diff'><div class='vc-diff-title'>FIELD-LEVEL DIFF</div>{diff_rows}</div>" if diff_rows else ""
        ev_html += (
            f"<div class='vc-ev'>"
            f"<div class='vc-ev-top'>"
            f"<div><span class='vc-etag e-{esc(action_key)}'>{esc(e['action'])}</span><b>{esc(e['actor'])}</b></div>"
            f"<span class='vc-ev-ts'>{esc(fmt_ts(e['ts']))}</span>"
            f"</div>"
            f"<div style='color:#334155'>{esc(e['detail'])}</div>"
            f"{diff_block}"
            f"</div>"
        )

    st.markdown(
        f"<div class='vc-card'>"
        f"<div style='display:flex;justify-content:space-between;align-items:center;margin-bottom:8px'>"
        f"<h3>{esc(rec['name'])} <span class='vc-ref' style='display:inline'>{esc(sid)}</span></h3>"
        f"<span class='vc-tag'>{len(events)} event(s)</span></div>"
        f"<div class='vc-tl'>{ev_html}</div></div>",
        unsafe_allow_html=True,
    )


# ---------- Vendor Master Registry View ----------
def view_master(db):
    sd = seed()
    bank_entries = []
    for k, owner in {**sd["bank"], **db["registry"]["bank"]}.items():
        cc_part, _, acct_part = k.partition("|")
        src = "Approved submission" if k in db["registry"]["bank"] else "Seeded baseline"
        bank_entries.append((owner, cc_part, acct_part, src))

    tax_entries = []
    for tax_id, owner in {**sd["tax"], **db["registry"]["tax"]}.items():
        src = "Approved submission" if tax_id in db["registry"]["tax"] else "Seeded baseline"
        tax_entries.append((owner, tax_id, src))

    st.markdown(
        "<div class='vc-page-head'><h1>Vendor master registry</h1>"
        "<div class='vc-sub'>Reference bank accounts and tax IDs used by Rule D1 to detect duplicates and payment-redirection collisions.</div></div>",
        unsafe_allow_html=True,
    )

    k1, k2 = st.columns(2)
    k1.markdown(
        f"<div class='vc-kpi' style='--kpi-accent:#0F766E'>"
        f"<div class='vc-kpi-top'><span class='vc-kpi-lbl'>Registered bank accounts</span><span class='vc-dot' style='background:#0F766E'></span></div>"
        f"<div class='vc-kpi-val'>{len(bank_entries)}</div>"
        f"<div class='vc-kpi-foot'>{sum(1 for x in bank_entries if x[3] == 'Approved submission')} added from approved submissions</div></div>",
        unsafe_allow_html=True,
    )
    k2.markdown(
        f"<div class='vc-kpi' style='--kpi-accent:#0369A1'>"
        f"<div class='vc-kpi-top'><span class='vc-kpi-lbl'>Registered tax IDs</span><span class='vc-dot' style='background:#0369A1'></span></div>"
        f"<div class='vc-kpi-val'>{len(tax_entries)}</div>"
        f"<div class='vc-kpi-foot'>{sum(1 for x in tax_entries if x[2] == 'Approved submission')} added from approved submissions</div></div>",
        unsafe_allow_html=True,
    )

    st.write("")
    with st.container(border=True):
        q = st.text_input("Search vendor master", placeholder="Filter by vendor name, account/IBAN, or tax ID…", label_visibility="collapsed").strip().lower()
        t_bank, t_tax = st.tabs([f"Bank accounts ({len(bank_entries)})", f"Tax IDs ({len(tax_entries)})"])

        with t_bank:
            filtered_bank = [b for b in bank_entries if not q or q in " ".join(b).lower()]
            if not filtered_bank:
                st.info("No matching bank accounts in the vendor master.")
            else:
                cols = st.columns([2.2, 1.3, 2, 1.3])
                for c, hdr in zip(cols, ["Vendor name", "Country", "Account / IBAN", "Source"]):
                    c.markdown(f"<div class='vc-th'>{esc(hdr)}</div>", unsafe_allow_html=True)
                st.markdown("<div class='vc-hr' style='margin:0 0 6px'></div>", unsafe_allow_html=True)
                for owner, cc_part, acct_part, src in filtered_bank:
                    r = st.columns([2.2, 1.3, 2, 1.3], vertical_alignment="center")
                    r[0].markdown(f"<div class='vc-vn'>{esc(owner)}</div>", unsafe_allow_html=True)
                    r[1].markdown(f"<div class='vc-cell'>{esc(country_name(cc_part))}</div>", unsafe_allow_html=True)
                    r[2].markdown(f"<span class='vc-ref' style='margin:0'>{esc(acct_part)}</span>", unsafe_allow_html=True)
                    tag_bg = "#DCFCE7;color:#166534" if src == "Approved submission" else "#E2E8F0;color:#475569"
                    r[3].markdown(f"<span class='vc-tag' style='background:{tag_bg}'>{esc(src)}</span>", unsafe_allow_html=True)
                    st.markdown("<div class='vc-hr'></div>", unsafe_allow_html=True)

        with t_tax:
            filtered_tax = [t for t in tax_entries if not q or q in " ".join(t).lower()]
            if not filtered_tax:
                st.info("No matching tax IDs in the vendor master.")
            else:
                cols = st.columns([2.5, 2, 1.4])
                for c, hdr in zip(cols, ["Vendor name", "Tax ID", "Source"]):
                    c.markdown(f"<div class='vc-th'>{esc(hdr)}</div>", unsafe_allow_html=True)
                st.markdown("<div class='vc-hr' style='margin:0 0 6px'></div>", unsafe_allow_html=True)
                for owner, tax_id, src in filtered_tax:
                    r = st.columns([2.5, 2, 1.4], vertical_alignment="center")
                    r[0].markdown(f"<div class='vc-vn'>{esc(owner)}</div>", unsafe_allow_html=True)
                    r[1].markdown(f"<span class='vc-ref' style='margin:0'>{esc(tax_id)}</span>", unsafe_allow_html=True)
                    tag_bg = "#DCFCE7;color:#166534" if src == "Approved submission" else "#E2E8F0;color:#475569"
                    r[2].markdown(f"<span class='vc-tag' style='background:{tag_bg}'>{esc(src)}</span>", unsafe_allow_html=True)
                    st.markdown("<div class='vc-hr'></div>", unsafe_allow_html=True)


# ---------- demo data (runs through the real engine) ----------
def demo_seed(db):
    def mk(sid, legal, cc, addr, mail, tax, holder, iban, bank, cur, ttype):
        d = dict(
            submission_id=sid,
            legal_name=legal,
            country=cc,
            address=addr,
            contact_email=mail,
            tax_id=tax,
            tax_country=cc,
            tax_type=ttype,
            bank=dict(account_holder=holder, account_number=iban, bank_code="", bank_country=cc, bank_name=bank, currency=cur),
            documents={"business_registration": {}, "tax_certificate": {}, "bank_proof": {}},
        )
        t = {
            "business_registration": f"Certificate of Incorporation. Company: {legal}. Registered office: {addr}.",
            "bank_proof": f"Bank letter. Account holder: {holder}. Account number: {iban}.",
            "tax_certificate": f"Tax registration certificate. Legal name {legal}. Registration number {tax}.",
        }
        names = {
            "business_registration": f"Business_Registration_{legal.split()[0]}.pdf",
            "tax_certificate": f"Tax_Certificate_{cc}.pdf",
            "bank_proof": f"Bank_Letter_{bank.split()[0]}.pdf",
        }
        return d, t, {k: (names[k], t[k].encode()) for k in t}

    db["registry"]["bank"]["DE|DE75512108001245126199"] = "Rhein Auto Teile GmbH"
    for args in [
        ("VC-2026-0389", "Helios Solar GmbH", "DE", "Mainzer Landstrasse 50, 60325 Frankfurt", "ap@helios-solar.de", "DE811234567", "Helios Solar GmbH", "DE02120300000000202051", "Deutsche Kreditbank", "EUR", "VAT"),
        ("VC-2026-0394", "Kestrel Manufacturing Ltd", "GB", "14 Canal Street, Manchester M1 3EZ", "finance@kestrel.co.uk", "GB123456782", "Kestrel Manufacturing Ltd", "GB29NWBK60161331926819", "NatWest", "GBP", "VAT"),
        ("VC-2026-0409", "Berlin Parts GmbH", "DE", "Industriestrasse 48, 12099 Berlin", "finance@berlinparts.de", "FR40303265045", "Berlin Parts GmbH", "DE75512108001245126199", "Deutsche Bank AG", "EUR", "VAT"),
        ("VC-2026-0398", "Delta Logistics Ltd", "GB", "9 Dock Road, London E16 1AB", "treasury@deltalogistics.co.uk", "GB987654321", "Delta Logistics Ltd", "GB82WEST12345698765432", "Westminster Bank", "GBP", "VAT"),
        ("VC-2026-0412", "Acme GmbH", "DE", "Friedrichstrasse 114A, 10117 Berlin", "ap@acme-gmbh.de", "DE812940512", "Acme Holdings Ltd", "DE89370400440532013000", "Commerzbank AG", "EUR", "VAT"),
    ]:
        submit(db, *mk(*args), "Demo")
    d, t, b = mk("VC-2026-0398", "Delta Logistics Ltd", "GB", "9 Dock Road, London E16 1AB", "treasury@deltalogistics.co.uk", "GB987654321", "Delta Logistics Ltd", "GB77BARC20201530093459", "Barclays Bank", "GBP", "VAT")
    submit(db, d, t, b, "Demo")


# ---------- App Shell ----------
def go(v):
    st.session_state.view = v
    st.session_state.pop("open_id", None)
    if v == "New":
        reset_new()


db = load()
sync(db)
ss = st.session_state
ss.setdefault("view", "Queue")

with st.sidebar:
    st.markdown(
        "<div class='vc-brand'><div class='vc-brand-mark'>✓</div>"
        "<div><div class='vc-brand-title'>VendorCheck</div>"
        "<div class='vc-brand-sub'>Supplier Risk &amp; Onboarding</div></div></div>",
        unsafe_allow_html=True,
    )
    st.markdown("<div class='vc-nav-label'>Workspace</div>", unsafe_allow_html=True)
    pending_cnt = sum(r["status"] == "PENDING" for r in db["subs"].values())
    nav_items = [
        ("Queue", f"Submission Queue ({pending_cnt})"),
        ("New", "New Submission"),
        ("Master", "Vendor Master"),
        ("Audit", "Audit Log"),
    ]
    for v, label in nav_items:
        is_active = ss.view == v and not ss.get("open_id")
        st.button(
            label,
            key="nav" + v,
            type="primary" if is_active else "secondary",
            on_click=go,
            args=(v,),
            use_container_width=True,
        )

    me = "Maren Klein"
    ini = "".join(w[0] for w in me.split()[:2]).upper() or "?"
    st.markdown(
        f"<div class='vc-me'><span class='vc-av'>{esc(ini)}</span>"
        f"<div><b>{esc(me)}</b>Senior Compliance Reviewer</div></div>",
        unsafe_allow_html=True,
    )

sid = ss.get("open_id")
if sid and sid in db["subs"]:
    view_detail(db, sid, me)
elif ss.view == "Queue":
    view_queue(db)
elif ss.view == "New":
    view_new(db, me)
elif ss.view == "Master":
    view_master(db)
else:
    view_audit(db)
