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
import os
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
DATA = Path(os.environ.get("VENDORCHECK_DATA_DIR") or ROOT)
DB = DATA / "vendorcheck_db.json"
STATE = DATA / "vendorcheck_state.json"
UP = DATA / "uploads"
MAX_UPLOAD = 5 * 1024 * 1024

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
SPEEDS = {"Instant": 0.0, "Fast": 0.15, "Normal": 0.4, "Slow": 0.85}
SEVERITIES = ("BLOCK", "REVIEW", "FIX")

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

# Every step of a live run, in order. Engine stages sit between extraction and decision.
PIPELINE = (
    [("intake", "Packet received", "Submission ID, version, and attached documents registered")]
    + [("extract", "Document text extraction", "Machine-readable text pulled from PDF and TXT uploads")]
    + [(key, label, desc) for key, label, desc, _ in engine.STAGES]
    + [
        ("decision", "Decision & risk scoring", "Findings weighed into an outcome, a 0–100 risk score, and a next owner"),
        ("record", "Record & vendor master", "Version saved, documents stored, vendor master updated on approval"),
        ("audit", "Audit chain", "Events appended to the SHA-256 hash chain and the chain re-verified"),
    ]
)

CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@500;600;700;800&family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');
:root {
  --vc-bg:#F5F7FA; --vc-surface:#FFFFFF; --vc-navy:#0F273B; --vc-teal:#0F766E; --vc-teal-2:#14B8A6;
  --vc-muted:#5B7083; --vc-border:#E5EAF0; --vc-shadow:0 1px 2px rgba(15,39,59,.04),0 6px 18px rgba(15,39,59,.04);
  --ok-bg:#ECFDF5; --ok-bd:#A7F3D0; --ok-ink:#065F46; --ok:#10B981;
  --warn-bg:#FFFBEB; --warn-bd:#FDE68A; --warn-ink:#92400E; --warn:#D97706;
  --bad-bg:#FEF2F2; --bad-bd:#FECACA; --bad-ink:#991B1B; --bad:#DC2626;
  --info-bg:#EFF6FF; --info-bd:#BFDBFE; --info-ink:#1E40AF; --info:#2563EB;
}
.stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li { font-family:'Inter',-apple-system,BlinkMacSystemFont,sans-serif; }
.vc-page-head h1, .vc-card h3, .vc-brand-title, .vc-hero h1, .vc-h3 { font-family:'Plus Jakarta Sans','Inter',sans-serif; }
.stApp { background:var(--vc-bg); color:var(--vc-navy); }
[data-testid="stToolbarActions"],[data-testid="stAppDeployButton"],[data-testid="stMainMenu"],[data-testid="stDecoration"],[data-testid="stStatusWidget"],footer,#MainMenu { display:none !important; }
header[data-testid="stHeader"],[data-testid="stToolbar"] { background:transparent !important; }
[data-testid="stExpandSidebarButton"] { background:#fff !important; border:1px solid #CBD5E1 !important; border-radius:9px !important; color:var(--vc-navy) !important; }
.block-container { padding:2rem 2.75rem 3.5rem; max-width:1280px; }

/* Sidebar */
[data-testid="stSidebar"] { background:linear-gradient(180deg,#071726 0%,#0B2236 100%) !important; border-right:1px solid #13314A; }
[data-testid="stSidebar"] * { color:#CBD5E1; }
[data-testid="stSidebarCollapseButton"] span,[data-testid="stSidebarCollapseButton"] button { color:#E2E8F0 !important; }
.vc-brand { display:flex; align-items:center; gap:11px; padding:0 6px 16px; margin-bottom:6px; border-bottom:1px solid rgba(255,255,255,.09); }
.vc-brand-mark { width:34px; height:34px; border-radius:10px; background:linear-gradient(135deg,#14B8A6,#0F766E); color:#fff !important; font-weight:800; font-size:16px; display:grid; place-items:center; box-shadow:0 4px 12px rgba(20,184,166,.25); }
.vc-brand-title { font-weight:700; font-size:15px; color:#fff !important; letter-spacing:-.01em; line-height:1.2; }
.vc-brand-sub { font-size:10px; color:#94A3B8 !important; font-weight:500; }
.vc-nav-label { font-size:10px; font-weight:700; letter-spacing:.09em; text-transform:uppercase; color:#64748B !important; margin:12px 6px 6px; }
[data-testid="stSidebar"] .stButton > button { justify-content:flex-start; text-align:left; border:1px solid transparent; background:transparent; color:#CBD5E1; font-size:13px; font-weight:500; padding:.5rem .75rem; border-radius:9px; transition:all .15s ease; }
[data-testid="stSidebar"] .stButton > button > div { justify-content:flex-start; width:100%; }
[data-testid="stSidebar"] .stButton > button:hover { background:rgba(255,255,255,.07); color:#fff; }
[data-testid="stSidebar"] [data-testid="stBaseButton-primary"] { background:linear-gradient(90deg,#0F766E,#0D9488) !important; border:1px solid rgba(255,255,255,.12) !important; color:#fff !important; font-weight:600; box-shadow:0 2px 8px rgba(15,118,110,.35); }
[data-testid="stSidebar"] [data-testid="stBaseButton-primary"] * { color:#fff !important; }
[data-testid="stSidebar"] [data-testid="stExpander"] { border:1px solid rgba(255,255,255,.08); border-radius:9px; background:rgba(255,255,255,.03); }
[data-testid="stSidebar"] [data-testid="stExpander"] summary * { font-size:12px; color:#94A3B8; }
[data-testid="stSidebar"] input { background:rgba(255,255,255,.08) !important; color:#F8FAFC !important; -webkit-text-fill-color:#F8FAFC !important; }
[data-testid="stSidebar"] [data-baseweb="input"],[data-testid="stSidebar"] [data-baseweb="base-input"] { background:rgba(255,255,255,.06) !important; border-color:rgba(255,255,255,.12) !important; }
.vc-me { margin-top:14px; border-top:1px solid rgba(255,255,255,.1); padding-top:14px; display:flex; gap:10px; align-items:center; font-size:11px; color:#94A3B8 !important; }
.vc-me b { display:block; color:#fff !important; font-size:12.5px; font-weight:600; }
.vc-av { width:32px; height:32px; border-radius:50%; background:#0F766E; color:#fff !important; display:grid; place-items:center; font-size:11px; font-weight:700; flex-shrink:0; }
.vc-live-dot { display:inline-block; width:7px; height:7px; border-radius:50%; background:#2DD4BF; margin-right:6px; box-shadow:0 0 0 0 rgba(45,212,191,.7); animation:vcpulse 1.6s infinite; }
@keyframes vcpulse { 0%{box-shadow:0 0 0 0 rgba(45,212,191,.6)} 70%{box-shadow:0 0 0 7px rgba(45,212,191,0)} 100%{box-shadow:0 0 0 0 rgba(45,212,191,0)} }

/* Headings & controls */
.vc-page-head { margin-bottom:14px; }
.vc-page-head h1 { font-size:25px !important; font-weight:800 !important; letter-spacing:-.025em; margin:0 !important; padding:0 !important; color:var(--vc-navy) !important; }
.vc-sub { color:var(--vc-muted); font-size:13px; margin-top:3px; line-height:1.45; }
.stButton > button, .stDownloadButton > button { border-radius:9px; border:1px solid #CBD5E1; font-size:12.5px; font-weight:600; background:#fff; color:var(--vc-navy); min-height:2.35rem; transition:border-color .15s ease, box-shadow .15s ease, transform .1s ease; }
.stButton > button:hover, .stDownloadButton > button:hover { border-color:var(--vc-teal); color:var(--vc-teal); }
.stButton > button:active { transform:translateY(1px); }
[data-testid="stMain"] [data-testid="stBaseButton-primary"] { background:var(--vc-teal) !important; border-color:var(--vc-teal) !important; color:#fff !important; }
[data-testid="stMain"] [data-testid="stBaseButton-primary"] * { color:#fff !important; }
[data-testid="stMain"] [data-testid="stBaseButton-primary"]:hover { background:#0D655E !important; box-shadow:0 4px 12px rgba(15,118,110,.25); }

/* Bordered containers are keyed "card_*" so they can be styled reliably across Streamlit versions */
[class*="st-key-card"] { background:var(--vc-surface) !important; border:1px solid var(--vc-border) !important; border-radius:16px !important; box-shadow:var(--vc-shadow); padding:18px 20px !important; }

/* Inputs */
[data-testid="stMain"] [data-baseweb="input"],[data-testid="stMain"] [data-baseweb="base-input"],[data-testid="stMain"] [data-baseweb="textarea"],[data-testid="stMain"] [data-baseweb="select"] > div { background:#F8FAFC !important; border-color:#E2E8F0 !important; border-radius:9px !important; }
[data-testid="stMain"] [data-baseweb="input"]:focus-within,[data-testid="stMain"] [data-baseweb="textarea"]:focus-within { border-color:var(--vc-teal) !important; background:#fff !important; box-shadow:0 0 0 3px rgba(15,118,110,.10) !important; }
.stApp [data-testid="stMain"] label p { font-size:11.5px !important; font-weight:600; color:#334155; }
[data-testid="stFileUploaderDropzone"] { border:1.5px dashed #CBD5E1; border-radius:10px; background:#F8FAFC; padding:.6rem; }

/* KPIs */
.vc-kpi { background:var(--vc-surface); border:1px solid var(--vc-border); border-top:3px solid var(--kpi-accent,#0F766E); border-radius:14px; padding:15px 18px; box-shadow:var(--vc-shadow); transition:transform .15s ease, box-shadow .15s ease; height:100%; }
.vc-kpi:hover { transform:translateY(-1px); box-shadow:0 6px 18px rgba(15,39,59,.07); }
.vc-kpi-top { display:flex; justify-content:space-between; align-items:center; }
.vc-kpi-lbl { font-size:11.5px; font-weight:600; color:var(--vc-muted); }
.vc-kpi-val { font-size:28px; font-weight:800; color:var(--vc-navy); margin-top:6px; line-height:1.1; font-variant-numeric:tabular-nums; }
.vc-kpi-foot { font-size:11px; color:#64748B; margin-top:5px; }
.vc-dot { width:8px; height:8px; border-radius:50%; display:inline-block; }

/* Tables & pills */
.vc-th { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.05em; color:#64748B; padding:6px 2px; }
.vc-hr { height:1px; background:#EEF2F6; margin:4px 0; }
.vc-vn { font-weight:700; font-size:13.5px; color:var(--vc-navy); display:flex; align-items:center; flex-wrap:wrap; gap:6px; }
.vc-ref { display:block; font:500 11px 'JetBrains Mono',monospace; color:#64748B; margin-top:2px; }
.vc-cell { font-size:12.5px; color:#334155; font-weight:500; }
.vc-tag { display:inline-block; background:#E0F2FE; color:#0369A1; border-radius:6px; font-size:10px; font-weight:700; padding:2px 7px; vertical-align:middle; }
.vc-tag.amber { background:#FEF3C7; color:#92400E; } .vc-tag.green { background:#DCFCE7; color:#166534; } .vc-tag.grey { background:#E2E8F0; color:#475569; }
.vc-pill { display:inline-flex; align-items:center; gap:5px; border-radius:999px; padding:3px 10px; font-size:11px; font-weight:600; white-space:nowrap; }
.s-APPROVED,.r-Low { background:var(--ok-bg); color:var(--ok-ink); border:1px solid var(--ok-bd); }
.s-PENDING,.r-Medium { background:var(--warn-bg); color:var(--warn-ink); border:1px solid var(--warn-bd); }
.s-REJECTED,.r-High { background:var(--bad-bg); color:var(--bad-ink); border:1px solid var(--bad-bd); }

/* Form helpers */
.vc-sec-title { font-size:14.5px; font-weight:700; color:var(--vc-navy); margin:4px 0 2px; display:flex; align-items:center; gap:8px; }
.vc-step-num { width:22px; height:22px; border-radius:6px; background:#E6FFFA; color:var(--vc-teal); border:1px solid #99F6E4; font-size:11.5px; font-weight:700; display:inline-grid; place-items:center; }
.vc-hint { color:var(--vc-muted); font-size:11px; margin-top:3px; }
.vc-ok-hint { color:var(--ok-ink); font-size:11px; font-weight:600; margin-top:3px; }
.vc-err-hint { color:var(--bad-ink); font-size:11px; font-weight:600; margin-top:3px; }
.vc-info-hint { color:var(--info-ink); font-size:11px; font-weight:600; margin-top:3px; }
.vc-doc-status { font-size:11px; font-weight:600; border-radius:7px; padding:5px 8px; margin-top:4px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.vc-doc-ok { background:var(--ok-bg); color:var(--ok-ink); border:1px solid var(--ok-bd); }
.vc-doc-miss { background:#F1F5F9; color:#475569; border:1px solid #E2E8F0; }
.vc-h3 { font-size:15.5px; font-weight:700; margin:0; color:var(--vc-navy); }

/* Banner & cards */
.vc-banner { border-radius:14px; padding:16px 20px; display:flex; align-items:center; gap:16px; margin:8px 0 16px; border:1px solid var(--warn-bd); background:var(--warn-bg); }
.vc-banner.ok { background:var(--ok-bg); border-color:var(--ok-bd); } .vc-banner.bad { background:var(--bad-bg); border-color:var(--bad-bd); }
.vc-banner-ico { width:36px; height:36px; border-radius:10px; display:grid; place-items:center; font-size:16px; font-weight:800; flex-shrink:0; background:#FDE68A; color:var(--warn-ink); }
.vc-banner.ok .vc-banner-ico { background:#A7F3D0; color:var(--ok-ink); } .vc-banner.bad .vc-banner-ico { background:#FECACA; color:var(--bad-ink); }
.vc-banner-body { flex:1; }
.vc-banner-title { font-size:14px; font-weight:800; color:var(--warn-ink); }
.vc-banner.ok .vc-banner-title { color:var(--ok-ink); } .vc-banner.bad .vc-banner-title { color:var(--bad-ink); }
.vc-banner-desc { font-size:12.5px; color:#334155; margin-top:2px; line-height:1.45; }
.vc-risk-box { text-align:right; min-width:140px; }
.vc-risk-bar { height:6px; background:rgba(15,39,59,.1); border-radius:999px; overflow:hidden; margin-top:6px; }
.vc-risk-fill { height:100%; border-radius:999px; }
.vc-card { background:var(--vc-surface); border:1px solid var(--vc-border); border-radius:16px; padding:20px 22px; box-shadow:var(--vc-shadow); }
.vc-card h3 { font-size:15.5px; font-weight:700; margin:0; padding:0; color:var(--vc-navy); }
.vc-card-sub { font-size:12px; color:var(--vc-muted); margin-top:2px; }
.vc-sec { color:#64748B; font-size:10.5px; text-transform:uppercase; letter-spacing:.08em; font-weight:700; margin:16px 0 8px; }
.vc-chk { display:flex; gap:10px; align-items:flex-start; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:10px; padding:9px 11px; margin:6px 0; font-size:12.5px; line-height:1.45; }
.vc-chk.warn { background:var(--warn-bg); border-color:var(--warn-bd); } .vc-chk.bad { background:var(--bad-bg); border-color:var(--bad-bd); }
.vc-code { font:600 10.5px 'JetBrains Mono',monospace; background:#fff; border:1px solid #CBD5E1; border-radius:5px; padding:2px 6px; color:#475569; flex-shrink:0; margin-top:1px; }
.vc-ic { width:18px; height:18px; border-radius:50%; display:inline-grid; place-items:center; font-size:10px; font-weight:800; flex-shrink:0; color:#fff; margin-top:1px; }
.vc-ic.ok { background:var(--ok); } .vc-ic.warn { background:var(--warn); } .vc-ic.bad { background:var(--bad); }
.vc-kv { display:flex; justify-content:space-between; gap:16px; padding:8px 4px; border-bottom:1px solid #F1F5F9; font-size:12.5px; }
.vc-kv span:first-child { color:var(--vc-muted); }
.vc-kv span:last-child { text-align:right; font-weight:600; color:var(--vc-navy); word-break:break-word; }
.vc-hl { background:#FFFBEB; border:1px solid #FCD34D; border-radius:9px; padding:9px 12px; margin:5px 0; display:flex; justify-content:space-between; align-items:center; gap:12px; font-size:12.5px; }
.vc-hl.bad { background:#FEF2F2; border-color:#FCA5A5; }
.vc-hl small { display:block; color:#92400E; font-weight:700; font-size:10.5px; } .vc-hl.bad small { color:#991B1B; }
.vc-chip { display:inline-flex; align-items:center; gap:5px; background:#F1F5F9; border:1px solid #E2E8F0; border-radius:7px; padding:5px 10px; font-size:11.5px; font-weight:500; margin:4px 6px 0 0; }
.vc-msg-head { background:#F8FAFC; border:1px solid #E2E8F0; border-bottom:0; border-radius:10px 10px 0 0; padding:10px 14px; font-size:12px; color:var(--vc-muted); }
.vc-msg-body { background:#fff; border:1px solid #E2E8F0; border-radius:0 0 10px 10px; padding:14px 16px; font-size:12.5px; line-height:1.6; color:var(--vc-navy); margin-bottom:10px; }

/* Audit timeline */
.vc-tl { border-left:2px solid #CBD5E1; margin:8px 0 0 10px; padding-left:22px; }
.vc-ev { background:#F8FAFC; border:1px solid #E2E8F0; border-radius:11px; padding:12px 14px; margin:0 0 12px; font-size:12.5px; position:relative; }
.vc-ev:before { content:''; position:absolute; left:-29px; top:16px; width:11px; height:11px; border-radius:50%; background:#fff; border:2.5px solid var(--vc-teal); }
.vc-ev-top { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:4px; }
.vc-ev-ts { font:500 11px 'JetBrains Mono',monospace; color:#64748B; }
.vc-etag { font-size:10.5px; font-weight:700; border-radius:5px; padding:2px 8px; margin-right:6px; background:#E2E8F0; color:#334155; }
.e-Validated { background:#DCFCE7; color:#166534; } .e-Resubmitted { background:#E0F2FE; color:#0369A1; } .e-Status { background:#FEF3C7; color:#92400E; } .e-Override { background:#FEE2E2; color:#991B1B; }
.vc-diff { background:#fff; border:1px solid #E2E8F0; border-radius:8px; padding:8px 10px; margin-top:8px; font:11px 'JetBrains Mono',monospace; }
.vc-diff-title { font-weight:700; font-size:10px; color:#64748B; letter-spacing:.06em; margin-bottom:4px; }
.vc-diff s { color:#B91C1C; }

/* Home / start screen */
.vc-hero { position:relative; overflow:hidden; border-radius:20px; padding:38px 40px 34px; color:#E2E8F0; background:radial-gradient(1200px 400px at 85% -20%,rgba(20,184,166,.35),transparent 60%),linear-gradient(135deg,#071726 0%,#0B2A40 55%,#0F3B4A 100%); box-shadow:0 12px 36px rgba(7,23,38,.18); animation:vcfade .5s ease both; }
.vc-hero:after { content:''; position:absolute; right:-60px; bottom:-60px; width:260px; height:260px; border-radius:50%; border:40px solid rgba(45,212,191,.08); }
.vc-eyebrow { display:inline-flex; align-items:center; gap:6px; font-size:11px; font-weight:700; letter-spacing:.08em; text-transform:uppercase; color:#5EEAD4; background:rgba(45,212,191,.1); border:1px solid rgba(45,212,191,.25); border-radius:999px; padding:4px 11px; }
.vc-hero h1 { color:#fff !important; font-size:34px !important; font-weight:800 !important; letter-spacing:-.01em; line-height:1.15 !important; margin:14px 0 10px !important; padding:0 !important; max-width:760px; }
.vc-hero p { color:#CBD5E1 !important; font-size:14.5px; line-height:1.6; max-width:680px; margin:0; }
.vc-hero-chips { margin-top:18px; display:flex; flex-wrap:wrap; gap:8px; }
.vc-hero-chip { font-size:11.5px; font-weight:600; color:#E2E8F0; background:rgba(255,255,255,.07); border:1px solid rgba(255,255,255,.12); border-radius:8px; padding:5px 10px; }
.vc-how { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }
.vc-how-step { background:#fff; border:1px solid var(--vc-border); border-radius:14px; padding:16px; box-shadow:var(--vc-shadow); animation:vcfade .5s ease both; }
.vc-how-step:nth-child(2){animation-delay:.08s} .vc-how-step:nth-child(3){animation-delay:.16s} .vc-how-step:nth-child(4){animation-delay:.24s}
.vc-how-n { width:28px; height:28px; border-radius:8px; display:grid; place-items:center; font-weight:800; font-size:12.5px; color:var(--vc-teal); background:#E6FFFA; border:1px solid #99F6E4; margin-bottom:10px; }
.vc-how-t { font-weight:700; font-size:13.5px; color:var(--vc-navy); }
.vc-how-d { font-size:12px; color:var(--vc-muted); margin-top:4px; line-height:1.5; }
.vc-recent { display:flex; justify-content:space-between; align-items:center; gap:10px; padding:9px 2px; border-bottom:1px solid #F1F5F9; }
@keyframes vcfade { from{opacity:0; transform:translateY(6px)} to{opacity:1; transform:none} }
@media (max-width: 900px) { .vc-how { grid-template-columns:repeat(2,1fr); } .vc-hero h1 { font-size:26px !important; } }

/* Live run */
.lv-board { position:relative; }
.lv-step { display:flex; gap:14px; position:relative; padding-bottom:12px; animation:vcfade .25s ease both; }
.lv-step:not(:last-child):after { content:''; position:absolute; left:15px; top:34px; bottom:0; width:2px; background:#E2E8F0; }
.lv-step.ok:after { background:var(--ok-bd); } .lv-step.warn:after { background:var(--warn-bd); } .lv-step.bad:after { background:var(--bad-bd); } .lv-step.info:after { background:var(--info-bd); }
.lv-ico { width:32px; height:32px; border-radius:50%; display:grid; place-items:center; flex-shrink:0; font-weight:800; font-size:13px; color:#fff; background:#CBD5E1; position:relative; z-index:1; }
.lv-step.ok .lv-ico { background:var(--ok); } .lv-step.warn .lv-ico { background:var(--warn); } .lv-step.bad .lv-ico { background:var(--bad); } .lv-step.info .lv-ico { background:var(--info); } .lv-step.skip .lv-ico { background:#94A3B8; }
.lv-step.queued .lv-ico { background:#fff; border:2px dashed #CBD5E1; color:#94A3B8; font-size:11px; }
.lv-step.run .lv-ico { background:#fff; border:3px solid #CCFBF1; border-top-color:var(--vc-teal); animation:lvspin .8s linear infinite; }
@keyframes lvspin { to { transform:rotate(360deg); } }
.lv-body { flex:1; min-width:0; background:#fff; border:1px solid var(--vc-border); border-radius:12px; padding:10px 14px; box-shadow:var(--vc-shadow); }
.lv-step.queued .lv-body { background:transparent; box-shadow:none; border-style:dashed; opacity:.6; padding:8px 14px; }
.lv-step.run .lv-body { border-color:#5EEAD4; box-shadow:0 0 0 3px rgba(20,184,166,.12); }
.lv-step.warn .lv-body { border-left:3px solid var(--warn); } .lv-step.bad .lv-body { border-left:3px solid var(--bad); } .lv-step.ok .lv-body { border-left:3px solid var(--ok); } .lv-step.info .lv-body { border-left:3px solid var(--info); }
.lv-top { display:flex; justify-content:space-between; gap:10px; align-items:baseline; flex-wrap:wrap; }
.lv-title { font-weight:700; font-size:13.5px; color:var(--vc-navy); }
.lv-num { font:600 11px 'JetBrains Mono',monospace; color:#94A3B8; margin-right:8px; }
.lv-meta { font:500 11px 'JetBrains Mono',monospace; color:#64748B; white-space:nowrap; }
.lv-desc { font-size:12px; color:var(--vc-muted); margin-top:2px; }
.lv-notes { margin:6px 0 0; padding:0; list-style:none; }
.lv-notes li { font-size:12px; color:#334155; padding:2px 0 2px 16px; position:relative; }
.lv-notes li:before { content:'›'; position:absolute; left:3px; color:var(--vc-teal); font-weight:800; }
.lv-find { display:flex; gap:8px; align-items:flex-start; font-size:12px; line-height:1.45; border-radius:8px; padding:6px 9px; margin-top:6px; }
.lv-find.FIX,.lv-find.REVIEW { background:var(--warn-bg); border:1px solid var(--warn-bd); } .lv-find.BLOCK { background:var(--bad-bg); border:1px solid var(--bad-bd); }
.lv-sev { font:700 9.5px 'JetBrains Mono',monospace; border-radius:4px; padding:2px 5px; flex-shrink:0; margin-top:1px; color:#fff; background:var(--warn); }
.lv-find.REVIEW .lv-sev { background:#7C3AED; } .lv-find.BLOCK .lv-sev { background:var(--bad); }
.lv-running { font-size:12px; color:var(--vc-teal); font-weight:600; margin-top:4px; }
.lv-sum-row { display:flex; justify-content:space-between; font-size:12.5px; padding:7px 0; border-bottom:1px solid #F1F5F9; }
.lv-sum-row span:first-child { color:var(--vc-muted); } .lv-sum-row b { color:var(--vc-navy); font-variant-numeric:tabular-nums; }
.lv-tally { display:grid; grid-template-columns:repeat(4,1fr); gap:6px; margin:12px 0 4px; }
.lv-tally div { border-radius:10px; padding:8px 6px; text-align:center; border:1px solid var(--vc-border); background:#F8FAFC; }
.lv-tally b { display:block; font-size:19px; font-weight:800; font-variant-numeric:tabular-nums; }
.lv-tally small { font-size:10px; font-weight:700; letter-spacing:.04em; text-transform:uppercase; color:#64748B; }
.lv-tally .t-ok b { color:var(--ok-ink); } .lv-tally .t-fix b { color:var(--warn-ink); } .lv-tally .t-rev b { color:#6D28D9; } .lv-tally .t-blk b { color:var(--bad-ink); }
.lv-state { display:inline-flex; align-items:center; gap:6px; font-size:11.5px; font-weight:700; border-radius:999px; padding:4px 11px; background:#E6FFFA; color:var(--vc-teal); border:1px solid #99F6E4; }
</style>"""
st.markdown(CSS, unsafe_allow_html=True)


# ---------- storage, vendor-master sync, hash-chained audit ----------
def empty_db():
    return {"subs": {}, "audit": [], "registry": {"bank": {}, "tax": {}}, "registry_owner": {"bank": {}, "tax": {}}}


def bank_key(sub):
    b = sub.get("bank") or {}
    acct = (b.get("account_number") or "").replace(" ", "").upper()
    return f"{(b.get('bank_country') or sub.get('country') or '').upper()}|{acct}" if acct else None


def tax_key(sub):
    return (sub.get("tax_id") or "").upper().replace(" ", "") or None


def load():
    try:
        db = json.loads(DB.read_text(encoding="utf-8"))
    except Exception:
        return empty_db()
    for k, v in empty_db().items():
        db.setdefault(k, v)
    if not db["registry_owner"]["bank"] and not db["registry_owner"]["tax"]:
        # Backfill ownership for databases written before it was tracked.
        for sid, rec in db["subs"].items():
            if rec.get("status") == "APPROVED":
                sub = rec["versions"][-1]["sub"]
                for kind, key in (("bank", bank_key(sub)), ("tax", tax_key(sub))):
                    if key and key in db["registry"][kind]:
                        db["registry_owner"][kind][key] = sid
    return db


def save(db):
    tmp = DB.with_suffix(".tmp")
    tmp.write_text(json.dumps(db), encoding="utf-8")
    os.replace(tmp, DB)


def reset_all():
    """Clear local submissions, audit data, uploaded files, and UI state."""
    save(empty_db())
    STATE.write_text("{}", encoding="utf-8")
    if UP.exists():
        shutil.rmtree(UP)
    UP.mkdir(parents=True, exist_ok=True)
    engine.HISTORY.clear()
    engine.AUDIT.clear()
    st.session_state.clear()


@st.cache_resource
def seed():
    return copy.deepcopy(engine.REGISTRY)


def sync(db, exclude_sid=None):
    """Point the engine's vendor master at seed + approved entries, minus the vendor being checked."""
    sd = seed()
    owners = db["registry_owner"]
    for kind in ("bank", "tax"):
        own = {k: v for k, v in db["registry"][kind].items() if not exclude_sid or owners[kind].get(k) != exclude_sid}
        engine.REGISTRY[kind] = {**sd[kind], **own}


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


def reg_remove(db, sid):
    for kind in ("bank", "tax"):
        owned = [k for k, owner in db["registry_owner"][kind].items() if owner == sid]
        for k in owned:
            db["registry"][kind].pop(k, None)
            db["registry_owner"][kind].pop(k, None)


def reg_add(db, sub, sid):
    reg_remove(db, sid)
    for kind, key in (("bank", bank_key(sub)), ("tax", tax_key(sub))):
        if key:
            db["registry"][kind][key] = sub["legal_name"]
            db["registry_owner"][kind][key] = sid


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


# ---------- validation pipeline (drives both the live run and demo seeding) ----------
def step_state(issues):
    sev = {i["severity"] for i in issues}
    return "bad" if "BLOCK" in sev else "warn" if sev & {"FIX", "REVIEW"} else "ok"


def run_pipeline(db, packet, actor, out, persist=True):
    """Generator: yields one result dict per PIPELINE step, in order.

    `out` collects the run's outcome (and is marked committed once the record is saved),
    so an interrupted live run is never written twice.
    """
    sub, blobs = packet["sub"], packet["blobs"]
    texts = dict(packet["texts"])
    sid = sub["submission_id"]
    rec = db["subs"].get(sid)
    if persist:
        prior = rec["versions"][-1]["sub"] if rec else None
        n = len(rec["versions"]) + 1 if rec else 1
    else:
        prior, n = packet.get("prior"), packet.get("version_n", 1)
    out.update(sid=sid, n=n, name=sub["legal_name"], dry=not persist)

    def result(key, state, notes, issues=(), t0=None):
        title, desc = next((t, d) for k, t, d in PIPELINE if k == key)
        ms = (time.perf_counter() - t0) * 1000 if t0 else 0
        return dict(key=key, title=title, desc=desc, state=state, notes=list(notes), issues=list(issues), ms=round(ms, 1))

    # 1. Intake
    t0 = time.perf_counter()
    notes = [f"{sid} · {sub['legal_name'] or 'Unnamed vendor'} · {country_name(sub['country'])}"]
    if not persist:
        notes.append(f"Dry-run replay of version v{n}: nothing will be saved")
    elif prior:
        notes.append(f"Existing submission found: filed as resubmission v{n}")
    else:
        notes.append("New vendor: filed as version v1")
    notes.append(f"{len(blobs)} supporting document(s) in the packet" + (f": {', '.join(LBL.get(d, d) for d in blobs)}" if blobs else ""))
    yield result("intake", "info", notes, t0=t0)

    # 2. Text extraction
    t0, notes, ex_state = time.perf_counter(), [], "ok"
    for dn, (name, data, _path) in blobs.items():
        if texts.get(dn) is None:
            texts[dn] = extract(name, data or b"")
            origin = "extracted"
        else:
            origin = "on file" if data is None else "read"
        if texts[dn]:
            notes.append(f"{LBL.get(dn, dn)} · {name} → {len(texts[dn]):,} characters {origin}")
        else:
            ex_state = "warn"
            notes.append(f"{LBL.get(dn, dn)} · {name} → no machine-readable text (image or scan)")
    if not blobs:
        notes.append("No documents to read")
    yield result("extract", ex_state, notes, t0=t0)

    # 3. Engine rule stages, against the vendor master minus this vendor's own entries
    sync(db, exclude_sid=sid)
    full = {**sub, "doc_text": texts}
    issues = []
    t0 = time.perf_counter()
    for key, _label, _desc, new, stage_notes in engine.run_stages(full, prior):
        real = [i for i in new if i["severity"] != "INFO"]
        issues += real
        yield result(key, step_state(real), stage_notes, real, t0=t0)
        t0 = time.perf_counter()
    sync(db)

    # 4. Decision
    t0 = time.perf_counter()
    status = engine.decide(issues)
    score, band = engine.risk(issues)
    owner = engine.owner_of(issues) if status == "PENDING" else "—"
    counts = {s: sum(i["severity"] == s for i in issues) for s in SEVERITIES}
    top = next((i for s in SEVERITIES for i in issues if i["severity"] == s), None)
    notes = [
        f"Outcome: {status}",
        f"Risk score {score}/100 · {band} band",
        f"{counts['BLOCK']} blocking · {counts['REVIEW']} for review · {counts['FIX']} for the vendor to fix",
        "Next owner: " + {"Vendor": "vendor (corrections requested)", "Reviewer": "compliance reviewer", "—": "none, decision is final"}[owner],
    ]
    if top:
        notes.append(f"Primary trigger: Rule {rule_of(top['code'])} ({top['code']})")
    out.update(status=status, score=score, band=band, owner=owner, issues=issues)
    yield result("decision", {"APPROVED": "ok", "PENDING": "warn", "REJECTED": "bad"}[status], notes, t0=t0)

    if not persist:
        yield result("record", "skip", ["Dry run: version, documents, and vendor master left unchanged"])
        yield result("audit", "skip", ["Dry run: no audit events written"])
        return

    # 5. Record & vendor master
    t0 = time.perf_counter()
    files, stored = {}, 0
    for dn, (name, data, path) in blobs.items():
        if data is not None:
            (UP / sid).mkdir(parents=True, exist_ok=True)
            path = str(UP / sid / f"v{n}_{dn}_{Path(name).name}")
            Path(path).write_bytes(data)
            stored += 1
        elif not path and rec:
            path = rec["versions"][-1]["files"].get(dn, {}).get("path")
        files[dn] = dict(name=name, path=path, text=(texts.get(dn) or "")[:20000], expiry=sub["documents"].get(dn, {}).get("expiry", ""))
    diff = []
    if rec:
        o = rec["versions"][-1]
        old, nw = flat(o["sub"]), flat(sub)
        diff = [[FN.get(k, k), old.get(k, ""), nw.get(k, "")] for k in nw if nw.get(k) != old.get(k)]
        diff += [[LBL.get(d, d), o["files"].get(d, {}).get("name", "—"), f["name"]] for d, f in files.items() if o["files"].get(d, {}).get("name") != f["name"]]
    ver = dict(n=n, ts=now(), sub=sub, files=files, issues=issues, status=status, score=score, band=band)
    old_versions = rec["versions"] if rec else []
    rec = rec or dict(id=sid, sent=0)
    rec.update(name=sub["legal_name"], country=sub["country"], status=status, owner=owner, score=score, band=band, override=None, versions=old_versions + [ver])
    db["subs"][sid] = rec
    notes = [f"Saved version v{n} ({stored} new file(s) stored, {len(files) - stored} carried over)"]
    if diff:
        notes.append(f"{len(diff)} field(s) changed since v{n - 1}: " + ", ".join(d[0] for d in diff[:5]) + ("…" if len(diff) > 5 else ""))
    if status == "APPROVED":
        reg_add(db, sub, sid)
        notes.append("Bank account and tax ID registered in the vendor master")
    else:
        reg_remove(db, sid)
        notes.append("Vendor master unchanged (only approved vendors are registered)")
    yield result("record", "ok", notes, t0=t0)

    # 6. Audit chain
    t0 = time.perf_counter()
    before = len(db["audit"])
    vendor = f"Vendor ({sub['contact_email'] or 'no email'})"
    log(db, sid, vendor if actor == "Demo" else f"{vendor} · entered by {actor}",
        "Submitted" if n == 1 else "Resubmitted",
        f"{'Initial onboarding packet' if n == 1 else f'Updated submission v{n}'} · {len(files)} document(s) attached", diff or None)
    log(db, sid, "System", "Validated", f"Outcome: {status} · {len(issues)} issue(s) · Risk {score}/100 ({band})")
    if top:
        log(db, sid, "System", "Status set", f"Primary trigger [Rule {rule_of(top['code'])}]: {top['message']}")
    save(db)
    out["committed"] = True
    broken = chain_ok(db)
    notes = [
        f"{len(db['audit']) - before} event(s) appended · chain length {len(db['audit'])}",
        f"Chain head {db['audit'][-1]['hash'][:16]}…",
        "Full chain re-verified: intact" if broken is None else f"Chain verification FAILED at entry #{broken + 1}",
    ]
    yield result("audit", "ok" if broken is None else "bad", notes, t0=t0)


def submit(db, sub, texts, blobs, actor):
    """Run the whole pipeline without UI. blobs: {doc: (name, bytes)}; texts: {doc: str}."""
    out = {}
    packet = dict(sub=sub, texts=texts, blobs={k: (name, data, None) for k, (name, data) in blobs.items()})
    for _ in run_pipeline(db, packet, actor, out):
        pass
    return db["subs"][sub["submission_id"]]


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
        S(legal="Berlin Logistik GmbH", country="Germany", holder="Berlin Logistik GmbH", acct="GB82WEST12345698765432", code="", bcountry="United Kingdom", bank="Barclays", cur="GBP"),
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
        S(legal="Orion Metals Pvt Ltd", holder="Orion Metals Pvt Ltd", acct="50100555444333", syn_tax="29ZZZZZ9999Z1Z9", syn_acct="50100000000001"),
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
        S(legal="Merlion Systems Pte Ltd", country="Singapore", address="10 Marina Blvd, Singapore", email="ap@merlion.sg", tax="201912345K",
          holder="Merlion Systems Pte Ltd", acct="737500192837", code="DBSSSGSG", bcountry="Singapore", bank="DBS Bank", cur="SGD", ttype="GST"),
    ),
}
SAMPLE_PROMPT = "Choose a sample scenario…"
FORM_DEFAULTS = dict(id="", legal="", country="India", address="", email="", tax="", holder="", acct="", code="",
                     bcountry="India", bank="", cur="INR", tcountry="India", ttype="GST")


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
    entry = SAMPLES.get(st.session_state.get("sample"))
    if entry:
        reset_new()
        st.session_state.new_onfile = {}
        for k, v in entry[1].items():
            st.session_state["new_" + k] = v


def clear_form():
    reset_new()
    st.session_state.sample = SAMPLE_PROMPT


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
    st.session_state.sample = SAMPLE_PROMPT
    st.session_state.view = "New"
    st.session_state.pop("open_id", None)


def new_id(db):
    base = f"VC-{datetime.now():%Y}-{datetime.now():%m%d%H%M%S}"
    sid, i = base, 2
    while sid in db["subs"]:
        sid, i = f"{base}-{i}", i + 1
    return sid


def required_docs(country_code):
    return ["business_registration", "tax_certificate", "bank_proof"] + (["w9"] if country_code == "US" else [])


def build_packet(db, f, ups=None, synth=None, onfile=None):
    """Turn form values (keys without the new_ prefix) into a pipeline packet. Returns (packet, errors)."""
    ups, synth, onfile = ups or {}, synth or {}, onfile or {}
    errors, docs, texts, blobs = [], {}, {}, {}
    for dn in required_docs(CC[f["country"]]):
        exp = (f.get(f"exp_{dn}") or "").strip()
        if exp:
            try:
                datetime.strptime(exp, "%Y-%m-%d")
            except ValueError:
                errors.append(f"{LBL[dn]}: expiry date must use YYYY-MM-DD format (for example, 2027-12-31).")
                continue
        up = ups.get(dn)
        if up is not None:
            if up.size > MAX_UPLOAD:
                errors.append(f"{up.name} exceeds the 5 MB file size limit.")
                continue
            blobs[dn], texts[dn] = (up.name, up.getvalue(), None), None
        elif synth.get(dn):
            blobs[dn], texts[dn] = (f"sample_{dn}.txt", synth[dn].encode(), None), synth[dn]
        elif dn in onfile:
            blobs[dn], texts[dn] = (onfile[dn]["name"], None, onfile[dn].get("path")), onfile[dn].get("text", "")
        else:
            continue
        docs[dn] = {"expiry": exp} if exp else {}
    g = lambda k: (f.get(k) or "").strip()
    if not g("legal"):
        errors.append("Legal entity name is required to file a submission.")
    sub = dict(
        submission_id=g("id") or new_id(db),
        legal_name=g("legal"),
        country=CC[f["country"]],
        address=g("address"),
        contact_email=g("email"),
        tax_id=g("tax"),
        tax_country=CC[f["tcountry"]],
        tax_type=f["ttype"],
        bank=dict(account_holder=g("holder"), account_number=g("acct"), bank_code=g("code"), bank_country=CC[f["bcountry"]], bank_name=g("bank"), currency=f["cur"]),
        documents=docs,
    )
    return dict(sub=sub, texts=texts, blobs=blobs), errors


def start_live(packet, persist=True):
    ss = st.session_state
    ss.live = dict(packet=packet, persist=persist, steps=[], out={}, done=False, started=now())
    ss.view = "Live"
    ss.pop("open_id", None)


def start_sample_run(db, name):
    d = dict(FORM_DEFAULTS, **SAMPLES[name][1])
    packet, errors = build_packet(db, d, synth=d.get("synth"))
    if not errors:
        start_live(packet)
    return errors


# ---------- shared UI bits ----------
def page_head(title, sub, extra=""):
    st.markdown(f"<div class='vc-page-head'><h1>{esc(title)} {extra}</h1><div class='vc-sub'>{sub}</div></div>", unsafe_allow_html=True)


def pill(s):
    return f"<span class='vc-pill s-{esc(s)}'>● {esc(s.title())}</span>"


def kpi(col, title, val, accent, foot):
    col.markdown(
        f"<div class='vc-kpi' style='--kpi-accent:{accent}'><div class='vc-kpi-top'><span class='vc-kpi-lbl'>{esc(title)}</span>"
        f"<span class='vc-dot' style='background:{accent}'></span></div><div class='vc-kpi-val'>{val}</div>"
        f"<div class='vc-kpi-foot'>{esc(foot)}</div></div>",
        unsafe_allow_html=True,
    )


def banner(status, band, score, head, desc):
    cls, ico = {"APPROVED": ("ok", "✓"), "REJECTED": ("bad", "✕")}.get(status, ("", "!"))
    bar = "#DC2626" if band == "High" else "#D97706" if band == "Medium" else "#10B981"
    st.markdown(
        f"<div class='vc-banner {cls}'><div class='vc-banner-ico'>{ico}</div>"
        f"<div class='vc-banner-body'><div class='vc-banner-title'>{head}</div><div class='vc-banner-desc'>{desc}</div></div>"
        f"<div class='vc-risk-box'><span class='vc-pill r-{esc(band)}'>{esc(band)} risk · {score}/100</span>"
        f"<div class='vc-risk-bar'><div class='vc-risk-fill' style='width:{max(6, score)}%;background:{bar}'></div></div></div></div>",
        unsafe_allow_html=True,
    )


def ordered_ids(db):
    return sorted(db["subs"], key=lambda i: db["subs"][i]["versions"][-1]["ts"], reverse=True)


def go(v):
    st.session_state.view = v
    st.session_state.pop("open_id", None)


def open_review(sid):
    st.session_state.open_id = sid


# ---------- Home / start screen ----------
def view_home(db):
    ss = st.session_state
    subs = list(db["subs"].values())
    st.markdown(
        "<div class='vc-hero'>"
        "<span class='vc-eyebrow'><span class='vc-live-dot'></span>Supplier onboarding · risk review</span>"
        "<h1>Validate a vendor packet in seconds, and watch every check run.</h1>"
        "<p>VendorCheck reads the supplier's form and documents, runs seven rule stages against country formats and your vendor master, "
        "then files an explainable decision with a tamper-evident audit trail.</p>"
        "<div class='vc-hero-chips'>"
        "<span class='vc-hero-chip'>✓ 7 rule stages</span><span class='vc-hero-chip'>⛓ SHA-256 audit chain</span>"
        "<span class='vc-hero-chip'>🔎 Vendor-master dedupe</span><span class='vc-hero-chip'>📄 Document text cross-checks</span>"
        "<span class='vc-hero-chip'>▶ Live step-by-step runs</span></div></div>",
        unsafe_allow_html=True,
    )
    st.write("")
    c1, c2, c3 = st.columns(3)
    c1.button("＋  Start a new submission", type="primary", width="stretch", on_click=go, args=("New",))
    c2.button(f"Open submission queue ({len(subs)})", width="stretch", on_click=go, args=("Queue",))
    if subs:
        c3.button("View audit log", width="stretch", on_click=go, args=("Audit",))
    elif c3.button("Load 5 demo vendors", width="stretch"):
        with st.spinner("Running demo vendors through the pipeline…"):
            demo_seed(db)
        go("Queue")
        st.rerun()

    st.write("")
    left, right = st.columns([1.35, 1], gap="medium")
    with left:
        with st.container(border=True, key="card_quick"):
            st.markdown("<div class='vc-h3'>▶ Watch a live run</div><div class='vc-card-sub'>Pick a scenario and watch the pipeline execute each step, from intake to the audit chain.</div>", unsafe_allow_html=True)
            pick = st.selectbox("Scenario", list(SAMPLES), key="home_sample", label_visibility="collapsed")
            st.caption(SAMPLES[pick][0])
            q1, q2 = st.columns([1.3, 1])
            if q1.button("▶  Run this scenario live", type="primary", width="stretch"):
                errors = start_sample_run(db, pick)
                for e in errors:
                    st.error(e)
                if not errors:
                    st.rerun()
            if q2.button("Open in form", width="stretch"):
                go("New")
                ss.sample = pick
                load_sample()
                st.rerun()
    with right:
        with st.container(border=True, key="card_snapshot"):
            st.markdown("<div class='vc-h3'>Workspace snapshot</div>", unsafe_allow_html=True)
            if not subs:
                st.caption("No submissions yet. Run a scenario or load the demo vendors to populate the queue.")
            else:
                n = lambda s: sum(r["status"] == s for r in subs)
                st.markdown(
                    f"<div class='lv-tally' style='grid-template-columns:repeat(3,1fr)'>"
                    f"<div class='t-ok'><b>{n('APPROVED')}</b><small>Approved</small></div>"
                    f"<div class='t-fix'><b>{n('PENDING')}</b><small>Pending</small></div>"
                    f"<div class='t-blk'><b>{n('REJECTED')}</b><small>Rejected</small></div></div>",
                    unsafe_allow_html=True,
                )
                st.markdown("<div class='vc-sec' style='margin-top:10px'>Recent activity</div>", unsafe_allow_html=True)
                for sid in ordered_ids(db)[:4]:
                    r = db["subs"][sid]
                    a, b, c = st.columns([2.4, 1.2, 0.9], vertical_alignment="center")
                    a.markdown(f"<div class='vc-vn' style='font-size:12.5px'>{esc(r['name'])}</div><span class='vc-ref'>{esc(sid)}</span>", unsafe_allow_html=True)
                    b.markdown(pill(r["status"]), unsafe_allow_html=True)
                    c.button("Open", key=f"home_open_{sid}", width="stretch", on_click=open_review, args=(sid,))
            if ss.get("live"):
                st.button("↺  Return to last live run", width="stretch", on_click=go, args=("Live",))

    st.write("")
    st.markdown("<div class='vc-sec'>How it works</div>", unsafe_allow_html=True)
    how = [
        ("Intake", "Enter entity, banking, and tax details, or load a sample scenario. Attach PDFs, images, or TXT files."),
        ("Extract", "Text is pulled from each document so it can be cross-checked against what the vendor typed."),
        ("Validate", "Seven stages: completeness, tax ID, bank/IBAN, name match, duplicates, documents, and resubmission changes."),
        ("Decide & audit", "An outcome, risk score, and vendor message are produced and every event is hash-chained."),
    ]
    st.markdown(
        "<div class='vc-how'>" + "".join(
            f"<div class='vc-how-step'><div class='vc-how-n'>{i}</div><div class='vc-how-t'>{esc(t)}</div><div class='vc-how-d'>{esc(d)}</div></div>"
            for i, (t, d) in enumerate(how, 1)
        ) + "</div>",
        unsafe_allow_html=True,
    )


# ---------- New Submission View ----------
def step_header(num, title, desc):
    st.markdown(
        f"<div class='vc-sec-title'><span class='vc-step-num'>{num}</span>{esc(title)}</div>"
        f"<div class='vc-hint' style='margin-bottom:10px'>{esc(desc)}</div>",
        unsafe_allow_html=True,
    )


def view_new(db):
    ss = st.session_state
    for n, v in FORM_DEFAULTS.items():
        ss.setdefault(f"new_{n}", v)
    synth, onfile = ss.get("new_synth", {}), ss.get("new_onfile", {})

    h1, h2 = st.columns([4, 1.3], vertical_alignment="bottom")
    with h1:
        page_head("New vendor submission", "Enter supplier entity, banking, and tax records, then watch the automated checks run live.")
    h2.button("Clear form", width="stretch", on_click=clear_form)

    with st.container(border=True, key="card_sample"):
        s1, s2 = st.columns([2.2, 3], vertical_alignment="center")
        s1.markdown("**Test with a sample scenario**")
        s1.caption("Pre-fills the form and synthetic documents so you can try the rules immediately.")
        pick = s2.selectbox("Sample scenario", [SAMPLE_PROMPT] + list(SAMPLES), key="sample", on_change=load_sample, label_visibility="collapsed")
        if pick in SAMPLES:
            s2.caption(f"Scenario: {SAMPLES[pick][0]}")

    with st.container(border=True, key="card_form"):
        step_header(1, "Company identity", "Registered legal entity details and primary AP contact.")
        c1, c2 = st.columns(2)
        c1.text_input("Legal entity name *", key="new_legal", placeholder="e.g., Acme Pvt. Ltd.")
        c2.selectbox("Country of registration", list(CC), key="new_country", on_change=on_country_change)
        st.text_input("Registered business address", key="new_address", placeholder="Street, city, postal code")
        c1, c2 = st.columns(2)
        c1.text_input("Accounts payable / contact email", key="new_email", placeholder="ap@vendor.com")
        email = ss.new_email.strip()
        if email and not engine.EMAIL_RE.match(email):
            c1.markdown("<div class='vc-err-hint'>⚠ Not a valid email address</div>", unsafe_allow_html=True)
        c2.text_input("Submission ID (optional)", key="new_id", placeholder="Auto-generated if blank; reuse an ID to resubmit")
        typed_id = ss.new_id.strip()
        if typed_id in db["subs"]:
            r = db["subs"][typed_id]
            c2.markdown(f"<div class='vc-info-hint'>↻ Matches {esc(r['name'])}: will be filed as resubmission v{len(r['versions']) + 1}</div>", unsafe_allow_html=True)

        st.markdown("<div class='vc-hr' style='margin:14px 0'></div>", unsafe_allow_html=True)
        step_header(2, "Banking & settlement", "Beneficiary account details checked against format rules and the vendor master.")
        c1, c2 = st.columns(2)
        c1.text_input("Account holder name", key="new_holder", placeholder="Must match legal entity name")
        c2.text_input("Account number or IBAN", key="new_acct", placeholder="e.g., DE89370400440532013000")
        if ss.new_legal.strip() and ss.new_holder.strip():
            sc = engine.name_score(ss.new_legal, ss.new_holder)
            cls = "vc-ok-hint" if sc >= 0.95 else "vc-err-hint"
            c1.markdown(f"<div class='{cls}'>{'✓' if sc >= 0.95 else '⚠'} {sc:.0%} match with legal entity name</div>", unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns([2, 1.1, 0.9, 1.2])
        c1.text_input("Bank name", key="new_bank", placeholder="e.g., Deutsche Bank AG")
        c2.selectbox("Bank country", list(CC), key="new_bcountry")
        c3.selectbox("Currency", CURRENCIES, key="new_cur")
        bcc = CC[ss.new_bcountry]
        code_lbl = {"IN": "IFSC code", "US": "ABA routing (9 digits)"}.get(bcc, "BIC / SWIFT / bank code")
        c4.text_input(code_lbl, key="new_code", placeholder="HDFC0001234" if bcc == "IN" else "021000021" if bcc == "US" else "Optional for IBAN")
        acct = ss.new_acct.strip()
        if acct and bcc in ("IN", "US", "GB", "DE"):
            probs = engine.bank_problems(bcc, acct, ss.new_code)
            if probs:
                c2.markdown(f"<div class='vc-err-hint'>⚠ {esc(probs[0])}</div>", unsafe_allow_html=True)
            else:
                c2.markdown("<div class='vc-ok-hint'>✓ Account format looks valid</div>", unsafe_allow_html=True)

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
                if engine.TAX_FORMATS[tcc].match(ss.new_tax.upper().replace(" ", "")):
                    c3.markdown(f"<div class='vc-ok-hint'>✓ Valid {esc(ss.new_tcountry)} format</div>", unsafe_allow_html=True)
                else:
                    c3.markdown(
                        "<style>.st-key-new_tax [data-baseweb=base-input]{border:1px solid #DC2626!important;background:#FEF2F2!important}</style>"
                        f"<div class='vc-err-hint'>⚠ Invalid {esc(ss.new_tcountry)} format</div>",
                        unsafe_allow_html=True,
                    )
        else:
            c3.markdown(f"<div class='vc-hint'>No automated format rule for {esc(ss.new_tcountry)}; routed for manual compliance review.</div>", unsafe_allow_html=True)

        st.markdown("<div class='vc-hr' style='margin:14px 0'></div>", unsafe_allow_html=True)
        step_header(4, "Supporting documents", "Upload PDF, PNG, JPG, or TXT files (max 5 MB each). Text in PDF and TXT files is cross-checked against the form.")
        need = required_docs(CC[ss.new_country])
        ups, ready = {}, 0
        for col, dn in zip(st.columns(len(need)), need):
            with col:
                with st.container(border=True, key=f"card_doc_{dn}"):
                    st.markdown(f"**{LBL[dn]}**")
                    ups[dn] = st.file_uploader(LBL[dn], type=["pdf", "png", "jpg", "jpeg", "txt"], key=f"new_up_{dn}", label_visibility="collapsed")
                    ss.setdefault(f"new_exp_{dn}", "")
                    st.text_input("Expiry date (optional)", key=f"new_exp_{dn}", placeholder="YYYY-MM-DD")
                    if ups[dn]:
                        ready += 1
                        st.markdown(f"<div class='vc-doc-status vc-doc-ok'>✓ Attached: {esc(ups[dn].name)}</div>", unsafe_allow_html=True)
                    elif dn in synth:
                        ready += 1
                        st.markdown("<div class='vc-doc-status vc-doc-ok'>✓ Sample document ready</div>", unsafe_allow_html=True)
                    elif dn in onfile:
                        ready += 1
                        st.markdown(f"<div class='vc-doc-status vc-doc-ok'>✓ On file: {esc(onfile[dn]['name'])}</div>", unsafe_allow_html=True)
                    else:
                        st.markdown("<div class='vc-doc-status vc-doc-miss'>Missing · required</div>", unsafe_allow_html=True)

        st.markdown("<div class='vc-hr' style='margin:16px 0'></div>", unsafe_allow_html=True)
        f1, f2 = st.columns([4.5, 1.6], vertical_alignment="center")
        f1.markdown(
            f"<div class='vc-hint'><b>{ready} of {len(need)}</b> required documents ready · "
            f"{len(PIPELINE)} pipeline steps will run live against format rules, document text, and the vendor master.</div>",
            unsafe_allow_html=True,
        )
        go_btn = f2.button("▶  Run validation", type="primary", width="stretch")

    if go_btn:
        form = {k[4:]: v for k, v in ss.items() if k.startswith("new_")}
        packet, errors = build_packet(db, form, ups, synth, onfile)
        for e in errors:
            st.error(e)
        if not errors:
            start_live(packet)
            reset_new()
            ss.pop("sample", None)
            st.rerun()


# ---------- Live Run View ----------
ICONS = {"ok": "✓", "warn": "!", "bad": "✕", "info": "i", "skip": "–"}
STAGE_KEYS = {k for k, *_ in engine.STAGES}


def step_html(i, s):
    notes = "".join(f"<li>{esc(n)}</li>" for n in s["notes"])
    finds = "".join(
        f"<div class='lv-find {esc(x['severity'])}'><span class='lv-sev'>{esc(x['severity'])}</span>"
        f"<span class='vc-code'>{esc(rule_of(x['code']))}</span><span>{esc(x['message'])}</span></div>"
        for x in s["issues"]
    )
    if s["state"] == "skip":
        meta = "skipped"
    elif s["key"] in STAGE_KEYS:
        meta = f"{len(s['issues'])} finding(s)" if s["issues"] else "passed"
        meta += f" · {s['ms']:.1f} ms"
    else:
        meta = f"{s['ms']:.1f} ms"
    return (
        f"<div class='lv-step {s['state']}'><div class='lv-ico'>{ICONS[s['state']]}</div><div class='lv-body'>"
        f"<div class='lv-top'><span class='lv-title'><span class='lv-num'>{i:02d}</span>{esc(s['title'])}</span><span class='lv-meta'>{esc(meta)}</span></div>"
        f"<div class='lv-desc'>{esc(s['desc'])}</div>"
        + (f"<ul class='lv-notes'>{notes}</ul>" if notes else "")
        + finds + "</div></div>"
    )


def board_html(steps, running=None):
    parts = [step_html(i, s) for i, s in enumerate(steps, 1)]
    rest = PIPELINE[len(steps):]
    for j, (key, title, desc) in enumerate(rest, len(steps) + 1):
        if running and j == len(steps) + 1:
            parts.append(
                f"<div class='lv-step run'><div class='lv-ico'></div><div class='lv-body'>"
                f"<div class='lv-top'><span class='lv-title'><span class='lv-num'>{j:02d}</span>{esc(title)}</span><span class='lv-meta'>running…</span></div>"
                f"<div class='lv-desc'>{esc(desc)}</div><div class='lv-running'>Checking…</div></div></div>"
            )
        else:
            parts.append(
                f"<div class='lv-step queued'><div class='lv-ico'>{j}</div><div class='lv-body'>"
                f"<div class='lv-top'><span class='lv-title'><span class='lv-num'>{j:02d}</span>{esc(title)}</span><span class='lv-meta'>queued</span></div></div></div>"
            )
    return "<div class='lv-board'>" + "".join(parts) + "</div>"


def summary_html(live, steps, running):
    pkt_sub = live["summary"]
    issues = [i for s in steps for i in s["issues"]]
    rule_steps = [s for s in steps if s["key"] in STAGE_KEYS]
    passed = sum(1 for s in rule_steps if not s["issues"])
    cnt = lambda sev: sum(i["severity"] == sev for i in issues)
    total_ms = sum(s["ms"] for s in steps)
    out = live["out"]
    if live.get("done") and out.get("status"):
        state = pill(out["status"]) + f" <span class='vc-pill r-{esc(out['band'])}'>{esc(out['band'])} · {out['score']}</span>"
    else:
        state = f"<span class='lv-state'><span class='vc-live-dot'></span>{'Running' if running else 'Starting'} · step {min(len(steps) + 1, len(PIPELINE))}/{len(PIPELINE)}</span>"
    return (
        "<div class='vc-card'><div style='display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap'>"
        f"<h3>Run summary</h3><div>{state}</div></div>"
        f"<div class='lv-tally'><div class='t-ok'><b>{passed}</b><small>Passed</small></div>"
        f"<div class='t-fix'><b>{cnt('FIX')}</b><small>Fix</small></div><div class='t-rev'><b>{cnt('REVIEW')}</b><small>Review</small></div>"
        f"<div class='t-blk'><b>{cnt('BLOCK')}</b><small>Block</small></div></div>"
        f"<div class='lv-sum-row'><span>Vendor</span><b>{esc(pkt_sub['name'] or '—')}</b></div>"
        f"<div class='lv-sum-row'><span>Submission</span><b>{esc(pkt_sub['sid'])}</b></div>"
        f"<div class='lv-sum-row'><span>Country</span><b>{esc(country_name(pkt_sub['country']))}</b></div>"
        f"<div class='lv-sum-row'><span>Documents</span><b>{pkt_sub['docs']}</b></div>"
        f"<div class='lv-sum-row'><span>Mode</span><b>{'Dry-run replay' if not live['persist'] else 'Live submission'}</b></div>"
        f"<div class='lv-sum-row' style='border:0'><span>Pipeline time</span><b>{total_ms:.1f} ms</b></div></div>"
    )


def view_live(db, me):
    ss = st.session_state
    live = ss.get("live")
    if not live:
        page_head("Live run", "No validation run yet.")
        st.info("Start a new submission or run a sample scenario from the home screen to watch the pipeline execute step by step.")
        c1, c2, _ = st.columns([1, 1, 2])
        c1.button("＋ New submission", type="primary", width="stretch", on_click=go, args=("New",))
        c2.button("Home", width="stretch", on_click=go, args=("Home",))
        return

    if "summary" not in live:
        sub = live["packet"]["sub"]
        live["summary"] = dict(name=sub["legal_name"], sid=sub["submission_id"], country=sub["country"], docs=len(live["packet"]["blobs"]))
    # A run interrupted after it was saved must not be filed again.
    if not live["done"] and live["out"].get("committed"):
        live["done"] = True

    tag = "<span class='vc-tag amber'>Dry run</span>" if not live["persist"] else "<span class='vc-tag'>Live</span>"
    page_head(f"Live validation run · {live['summary']['name'] or 'Unnamed vendor'}", f"<span class='vc-ref' style='display:inline'>{esc(live['summary']['sid'])}</span> · Started {esc(fmt_ts(live['started']))}", tag)

    prog = st.empty()
    outcome = st.empty()
    L, R = st.columns([1.75, 1], gap="medium")
    board = L.empty()
    side = R.empty()

    if not live["done"]:
        delay = SPEEDS.get(ss.get("speed", "Normal"), 0.4)
        live["steps"], live["out"] = [], {}
        steps = live["steps"]
        gen = run_pipeline(db, live["packet"], me, live["out"], persist=live["persist"])
        for i, (key, title, _desc) in enumerate(PIPELINE):
            prog.progress(i / len(PIPELINE), text=f"Step {i + 1} of {len(PIPELINE)} · {title}")
            board.markdown(board_html(steps, running=True), unsafe_allow_html=True)
            side.markdown(summary_html(live, steps, True), unsafe_allow_html=True)
            if delay:
                time.sleep(delay)
            steps.append(next(gen))
        for _ in gen:  # drain (no further steps)
            pass
        live["done"] = True
        live.pop("packet", None)  # release document bytes

    out, steps = live["out"], live["steps"]
    prog.progress(1.0, text=f"Completed · {len(steps)} of {len(PIPELINE)} steps")
    board.markdown(board_html(steps), unsafe_allow_html=True)
    side.markdown(summary_html(live, steps, False), unsafe_allow_html=True)

    if out.get("status"):
        with outcome.container():
            issues = out.get("issues", [])
            top = next((i for s in SEVERITIES for i in issues if i["severity"] == s), None)
            head = {"APPROVED": "APPROVED · Ready for payment", "REJECTED": "REJECTED · Onboarding blocked"}.get(
                out["status"], "PENDING · " + ("Waiting on vendor action" if out.get("owner") == "Vendor" else "Needs compliance review"))
            desc = esc(top["message"]) if top else "All automated onboarding and risk checks passed."
            banner(out["status"], out["band"], out["score"], head, desc)
    with R:
        st.write("")
        sid = out.get("sid")
        rec = db["subs"].get(sid) if sid else None
        if rec:
            st.button("Open full review →", type="primary", width="stretch", on_click=open_review, args=(sid,))
        if live["persist"] and rec and out.get("status") != "APPROVED":
            if st.button("Edit & resubmit", width="stretch"):
                prefill(rec)
                st.rerun()
        b1, b2 = st.columns(2)
        b1.button("New submission", width="stretch", on_click=go, args=("New",))
        b2.button("Queue", width="stretch", on_click=go, args=("Queue",))


# ---------- Queue View ----------
def view_queue(db):
    ss = st.session_state
    subs = list(db["subs"].values())
    n = lambda s: sum(r["status"] == s for r in subs)
    approved_n, pending_n, rejected_n = n("APPROVED"), n("PENDING"), n("REJECTED")
    vendor_wait = sum(r["status"] == "PENDING" and r.get("owner") == "Vendor" for r in subs)
    rev_wait = sum(r["status"] == "PENDING" and r.get("owner") == "Reviewer" for r in subs)

    h1, h2 = st.columns([4.8, 1.5], vertical_alignment="bottom")
    with h1:
        page_head("Submission queue", "Monitor automated onboarding decisions, resolve flagged risks, and manage vendor follow-ups.")
    h2.button("＋ New submission", type="primary", width="stretch", on_click=go, args=("New",))

    kpis = [
        ("Total submissions", len(subs), "#0F766E", f"{len(db['audit'])} audit event(s) logged"),
        ("Approved", approved_n, "#10B981", f"{(approved_n / len(subs) * 100):.0f}% approval rate" if subs else "Ready for payment"),
        ("Pending action", pending_n, "#D97706", f"{vendor_wait} vendor · {rev_wait} reviewer" if pending_n else "No open items"),
        ("Rejected", rejected_n, "#DC2626", "Blocked or manually declined"),
    ]
    for col, k in zip(st.columns(4), kpis):
        kpi(col, *k)

    st.write("")
    with st.container(border=True, key="card_queue"):
        f1, f2, f3, f4 = st.columns([3, 1.2, 1.2, 1.2])
        q = f1.text_input("Search", placeholder="Search by vendor name, submission ID, or country…", label_visibility="collapsed")
        st_filter = f2.selectbox("Status", ["All statuses", "PENDING", "APPROVED", "REJECTED"], label_visibility="collapsed")
        rk_filter = f3.selectbox("Risk", ["All risk levels", "High", "Medium", "Low"], label_visibility="collapsed")
        ow_filter = f4.selectbox("Owner", ["Any owner", "Vendor", "Reviewer"], format_func=lambda o: {"Vendor": "Waiting on vendor", "Reviewer": "Needs reviewer"}.get(o, o), label_visibility="collapsed")

        ql = q.strip().lower()
        rows = [
            r
            for r in sorted(subs, key=lambda r: r["versions"][-1]["ts"], reverse=True)
            if (st_filter.startswith("All") or r["status"] == st_filter)
            and (rk_filter.startswith("All") or r.get("band") == rk_filter)
            and (ow_filter == "Any owner" or (r["status"] == "PENDING" and r.get("owner") == ow_filter))
            and ql in (r["name"] + " " + r["id"] + " " + country_name(r["country"])).lower()
        ]

        W = [2.7, 1.3, 1.15, 1.2, 1.35, 1.25, 1.05]
        if subs:
            for c, t in zip(st.columns(W), ["Vendor", "Country", "Updated", "Status", "Next owner", "Risk", ""]):
                c.markdown(f"<div class='vc-th'>{esc(t)}</div>", unsafe_allow_html=True)
            st.markdown("<div class='vc-hr' style='margin:0 0 6px'></div>", unsafe_allow_html=True)

        if not subs:
            st.info("Your queue is empty. Create a new vendor submission, run a sample scenario live, or load 5 demo vendors.")
            e1, e2, _ = st.columns([1.3, 1.3, 2])
            if e1.button("Load demo vendors (5 cases)", type="primary", width="stretch"):
                with st.spinner("Running demo vendors through the pipeline…"):
                    demo_seed(db)
                st.rerun()
            e2.button("Go to start screen", width="stretch", on_click=go, args=("Home",))
        elif not rows:
            st.info("No submissions match your current search or filter criteria.")
        else:
            for r in rows:
                c = st.columns(W, vertical_alignment="center")
                v = r["versions"][-1]
                ver_tag = f"<span class='vc-tag'>v{v['n']}</span>" if v["n"] > 1 else ""
                ov_tag = "<span class='vc-tag amber'>Overridden</span>" if r.get("override") else ""
                c[0].markdown(f"<div class='vc-vn'>{esc(r['name'])}{ver_tag}{ov_tag}</div><span class='vc-ref'>{esc(r['id'])}</span>", unsafe_allow_html=True)
                c[1].markdown(f"<div class='vc-cell'>{esc(country_name(r['country']))}</div>", unsafe_allow_html=True)
                c[2].markdown(f"<div class='vc-cell'>{esc(v['ts'][:10])}</div>", unsafe_allow_html=True)
                c[3].markdown(pill(r["status"]), unsafe_allow_html=True)
                owner_txt = "Completed" if r["status"] != "PENDING" else {"Vendor": "Vendor (fix)", "Reviewer": "Compliance"}.get(r.get("owner"), "Compliance")
                c[4].markdown(f"<div class='vc-cell'>{esc(owner_txt)}</div>", unsafe_allow_html=True)
                c[5].markdown(f"<span class='vc-pill r-{esc(r['band'])}'>{esc(r['band'])} · {r['score']}</span>", unsafe_allow_html=True)
                c[6].button("Review →", key="rv" + r["id"], width="stretch", on_click=open_review, args=(r["id"],))
                st.markdown("<div class='vc-hr'></div>", unsafe_allow_html=True)

        if subs:
            foot_l, foot_r = st.columns([3.8, 1.5], vertical_alignment="center")
            foot_l.caption(f"Showing {len(rows)} of {len(subs)} submission(s)")
            if rows:
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(["Vendor", "Submission ID", "Country", "Status", "Overridden", "Pending Owner", "Risk Score", "Risk Band", "Versions", "Last Updated"])
                for r in rows:
                    w.writerow([r["name"], r["id"], country_name(r["country"]), r["status"], "Yes" if r.get("override") else "No",
                                r.get("owner", "—"), r["score"], r["band"], len(r["versions"]), r["versions"][-1]["ts"]])
                foot_r.download_button(f"Export CSV ({len(rows)})", buf.getvalue(), "vendorcheck_submissions.csv", mime="text/csv", width="stretch")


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


def replay(rec, v):
    """Re-run a stored version through the live pipeline without saving anything."""
    prev = next((x for x in rec["versions"] if x["n"] == v["n"] - 1), None)
    packet = dict(
        sub=copy.deepcopy(v["sub"]),
        texts={dn: f.get("text", "") for dn, f in v["files"].items()},
        blobs={dn: (f["name"], None, f.get("path")) for dn, f in v["files"].items()},
        prior=prev["sub"] if prev else None,
        version_n=v["n"],
    )
    start_live(packet, persist=False)


def view_detail(db, sid, me):
    ss = st.session_state
    rec = db["subs"][sid]
    versions = rec["versions"]
    latest_v = versions[-1]

    nav1, nav2, nav3, nav4 = st.columns([1.3, 3, 1.3, 1.4], vertical_alignment="center")
    if nav1.button("← Back to queue", width="stretch"):
        go("Queue")
        st.rerun()
    ids = ordered_ids(db)
    picked = nav2.selectbox("Switch vendor", ids, index=ids.index(sid), format_func=lambda i: f"{db['subs'][i]['name']} ({i}) · {db['subs'][i]['status']}", label_visibility="collapsed")
    if picked != sid:
        ss.open_id = picked
        st.rerun()

    if len(versions) > 1:
        ver_nums = [ver["n"] for ver in versions]
        sel_n = st.segmented_control(
            "Version", list(reversed(ver_nums)), default=ver_nums[-1], key=f"ver_sel_{sid}",
            format_func=lambda num: f"v{num}" + (" · latest" if num == ver_nums[-1] else ""), label_visibility="collapsed",
        ) or ver_nums[-1]
        v = next(ver for ver in versions if ver["n"] == sel_n)
    else:
        v = latest_v

    if nav3.button("▶ Replay live", width="stretch", help="Re-run this version's checks step by step (dry run, nothing is saved)"):
        replay(rec, v)
        st.rerun()

    with nav4.popover("Reviewer override", width="stretch"):
        st.markdown("**Manual decision override**")
        st.caption("All manual overrides are permanently recorded in the hash-chained audit log.")
        new_status = st.selectbox("New status", [o for o in ["APPROVED", "REJECTED", "PENDING"] if o != rec["status"]], key=f"ov_status_{sid}")
        why = st.text_area("Justification (required, 10+ characters)", placeholder="Explain why you are overriding the automated outcome…", key=f"ov_why_{sid}")
        if rec["band"] == "High":
            st.warning("High-risk submission: ensure supporting evidence is verified before overriding.")
        if st.button("Apply override", type="primary", width="stretch", key=f"ov_apply_{sid}"):
            if len(why.strip()) < 10:
                st.error("Please enter a clear justification of at least 10 characters.")
            else:
                log(db, sid, me, f"Override {rec['status']} → {new_status}", why.strip())
                rec.update(status=new_status, owner="Reviewer" if new_status == "PENDING" else "—", override=dict(by=me, reason=why.strip(), ts=now()))
                if new_status == "APPROVED":
                    reg_add(db, latest_v["sub"], sid)
                else:
                    reg_remove(db, sid)
                save(db)
                ss.pop(f"msg{sid}{latest_v['n']}", None)
                ss.pop(f"ov_why_{sid}", None)
                st.toast(f"Override applied: {new_status}")
                st.rerun()

    is_latest = v is latest_v
    sub, iss = v["sub"], v["issues"]
    eff_status = rec["status"] if is_latest else v["status"]
    eff_band = rec["band"] if is_latest else v["band"]
    eff_score = rec["score"] if is_latest else v["score"]

    ver_pill = f"<span class='vc-tag'>v{v['n']} · {'Latest' if is_latest else 'Historical'}</span>"
    ov_pill = "<span class='vc-tag amber'>Overridden</span>" if (is_latest and rec.get("override")) else ""
    page_head(rec["name"], f"<span class='vc-ref' style='display:inline'>{esc(sid)}</span> · {esc(country_name(sub['country']))} · Submitted {esc(fmt_ts(v['ts']))}", ver_pill + " " + ov_pill)

    if not is_latest:
        st.info(f"Viewing historical snapshot v{v['n']} ({v['status']}). Select v{latest_v['n']} above for the current decision.")

    top = next((i for sv in SEVERITIES for i in iss if i["severity"] == sv), None)
    if eff_status == "APPROVED":
        head, desc = "APPROVED · Ready for payment", "All automated onboarding and risk checks passed."
    elif eff_status == "REJECTED":
        head, desc = "REJECTED · Onboarding blocked", esc(top["message"]) if top else "A critical policy or fraud signal was detected."
    else:
        owner = rec.get("owner") if is_latest else engine.owner_of(iss)
        head = "PENDING · " + ("Waiting on vendor action" if owner == "Vendor" else "Needs compliance review")
        desc = esc(top["message"]) if top else "Submission requires additional review before approval."
    if is_latest and rec.get("override"):
        desc = f"Manual override by <b>{esc(rec['override']['by'])}</b>: {esc(rec['override']['reason'])}"
    banner(eff_status, eff_band, eff_score, head, desc)

    L, R = st.columns([1.1, 1], gap="medium")
    cc = sub["country"]
    m = len(required_docs(cc))
    rows_html, passed, cur_sec = "", 0, None
    prev_txt = "Initial submission; no prior banking changes." if v["n"] == 1 else "Bank details unchanged since the previous submission."
    for code, sc, ok_tpl, fails in CHECKS:
        bad = [i for i in iss if i["code"] in fails]
        if not bad:
            passed += 1
        if sc != cur_sec:
            rows_html += f"<div class='vc-sec'>{esc(sc)}</div>"
            cur_sec = sc
        if bad:
            txt = esc(" ".join(i["message"] for i in bad[:2]))
        else:
            txt = esc(ok_tpl.format(n=len(v["files"]), m=m, tax=sub["tax_id"] or "—", cc=cc, cc_name=country_name(cc), prev=prev_txt))
        k = "bad" if any(i["severity"] == "BLOCK" for i in bad) else "warn" if bad else ""
        sym = "×" if k == "bad" else "!" if bad else "✓"
        rows_html += f"<div class='vc-chk {k}'><span class='vc-code'>{code}</span><span class='vc-ic {k or 'ok'}'>{sym}</span><span>{txt}</span></div>"

    L.markdown(
        f"<div class='vc-card'><div style='display:flex;justify-content:space-between;align-items:center'>"
        f"<h3>Validation checklist</h3><span class='vc-tag'>{passed} of {len(CHECKS)} passed</span></div>"
        f"<div class='vc-card-sub'>Automated completeness, format, cross-field, and fraud rules</div>{rows_html}</div>",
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
        if c1_hit else kv("Account holder", b_["account_holder"] or "—")
    )
    acct_html = (
        f"<div class='vc-hl bad'><div><small>Rule D1 · Duplicate / collision detected in vendor master</small>Account / IBAN</div><b>{esc(b_['account_number'])}</b></div>"
        if d1_hit else kv("Account / IBAN", b_["account_number"] or "—")
    )
    tax_html = (
        f"<div class='vc-hl'><div><small>Rule B1 / C2 · Tax ID or country requires attention</small>Tax ID</div><b>{esc(sub['tax_id'] or '—')}</b></div>"
        if b1_hit else kv("Tax ID", sub["tax_id"] or "—")
    )
    chips = "".join(
        f"<span class='vc-chip'>📄 {esc(LBL.get(dn, dn))}: {esc(f['name'])}" + (f" (exp {esc(f['expiry'])})" if f.get("expiry") else "") + "</span>"
        for dn, f in v["files"].items()
    ) or "<span class='vc-hint'>No documents attached.</span>"
    R.markdown(
        f"<div class='vc-card'><h3>Submission profile</h3><div class='vc-card-sub'>Flagged or mismatched fields are highlighted inline</div>"
        f"<div class='vc-sec'>Company details</div>{kv('Legal entity name', sub['legal_name'] or '—')}{kv('Registration country', country_name(cc))}"
        f"{kv('Registered address', sub['address'] or '—')}{kv('Contact email', sub['contact_email'] or '—')}"
        f"<div class='vc-sec'>Banking</div>{holder_html}{acct_html}{kv('Bank name', b_.get('bank_name') or '—')}"
        f"{kv('Bank country / Currency', country_name(b_.get('bank_country')) + ' · ' + (b_.get('currency') or '—'))}"
        f"<div class='vc-sec'>Tax registration</div>{tax_html}{kv('Type / Tax country', (sub.get('tax_type') or '—') + ' · ' + country_name(sub.get('tax_country') or cc))}"
        f"<div class='vc-sec'>Attached documents</div>{chips}</div>",
        unsafe_allow_html=True,
    )
    with R:
        st.write("")
        if st.button("Open full audit timeline →", width="stretch"):
            ss.view, ss.audit_id = "Audit", sid
            ss.pop("open_id", None)
            st.rerun()

    st.write("")
    with st.container(border=True, key="card_docs"):
        st.markdown("<div class='vc-h3'>Document &amp; extracted-text inspection</div><div class='vc-card-sub'>Attached files and the extracted text used in Rule C3 cross-checks</div>", unsafe_allow_html=True)
        if not v["files"]:
            st.info("No documents were attached to this submission version.")
        else:
            doc_keys = list(v["files"])
            for tab, dn in zip(st.tabs([LBL.get(dn, dn) for dn in doc_keys]), doc_keys):
                f = v["files"][dn]
                doc_issues = [i for i in iss if i.get("field") == f"documents.{dn}"]
                with tab:
                    d1, d2 = st.columns([3.5, 1.4], vertical_alignment="center")
                    d1.markdown(f"**{esc(f['name'])}**" + (f" · Expiry: `{f['expiry']}`" if f.get("expiry") else ""))
                    fp = Path(f["path"]) if f.get("path") else None
                    exists = bool(fp and fp.exists())
                    if exists:
                        d2.download_button("Download file", fp.read_bytes(), f["name"], key=f"dl{dn}{v['n']}", width="stretch")
                    for di in doc_issues:
                        (st.warning if di["severity"] == "REVIEW" else st.error)(di["message"])
                    if not doc_issues:
                        st.success("Document passed automated checks.")
                    if exists and f["name"].lower().endswith((".png", ".jpg", ".jpeg")):
                        st.image(str(fp), caption=f["name"], width="stretch")
                    elif f.get("text"):
                        st.caption("Extracted text preview:")
                        st.code(f["text"][:2000], language="text")
                    else:
                        st.caption("No machine-readable text available (scanned image or empty PDF).")

    st.write("")
    with st.container(border=True, key="card_msg"):
        mk = f"msg{sid}{v['n']}"
        ss.setdefault(mk, compose(rec, v))
        mh1, mh2 = st.columns([4, 1.3])
        mh1.markdown(
            f"<div class='vc-h3'>Outgoing vendor communication</div>"
            f"<div class='vc-card-sub'>Auto-drafted from validation rules · Recipient: <b>{esc(sub['contact_email'] or 'No email provided')}</b></div>",
            unsafe_allow_html=True,
        )
        if rec.get("sent", 0):
            mh2.markdown(f"<div style='text-align:right;padding-top:4px'><span class='vc-pill s-APPROVED'>Sent {rec['sent']}×</span></div>", unsafe_allow_html=True)
        editing = ss.get("edit" + mk)
        if editing:
            st.text_area("Draft message", key=mk, height=230, label_visibility="collapsed")
        else:
            raw_msg = ss[mk]
            first_line, _, rest = raw_msg.partition("\n\n")
            has_subj = first_line.startswith("Subject:")
            subj_txt = first_line.replace("Subject:", "").strip() if has_subj else f"Onboarding update ({sid})"
            st.markdown(
                f"<div class='vc-msg-head'><b>To:</b> {esc(sub['contact_email'] or '—')} &nbsp;|&nbsp; <b>Subject:</b> {esc(subj_txt)}</div>"
                f"<div class='vc-msg-body'>{esc(rest if has_subj else raw_msg).replace(chr(10), '<br>')}</div>",
                unsafe_allow_html=True,
            )
        _, b0, b1, b2, b3 = st.columns([1.6, 1.1, 1.1, 1.6, 1.2])
        if b0.button("Reset draft", key="rd" + mk, width="stretch"):
            ss[mk] = compose(rec, v)
            ss["edit" + mk] = False
            st.rerun()
        if b1.button("Preview" if editing else "Edit draft", key="ed" + mk, width="stretch"):
            ss["edit" + mk] = not editing
            st.rerun()
        if b2.button("Edit & resubmit", key="rs" + mk, help="Prefill the submission form with this vendor to send corrections", width="stretch"):
            prefill(rec)
            st.rerun()
        if b3.button("Log & send", type="primary", key="sd" + mk, width="stretch"):
            rec["sent"] = rec.get("sent", 0) + 1
            log(db, sid, me, "Message sent", f"Vendor notification logged for {sub['contact_email'] or 'vendor contact'}")
            save(db)
            st.toast("Vendor message logged in audit trail.")
            st.rerun()


# ---------- Audit Log View ----------
def view_audit(db):
    ss = st.session_state
    h1, h2 = st.columns([4.8, 1.5], vertical_alignment="bottom")
    with h1:
        page_head("Audit log", "Tamper-evident SHA-256 hash chain recording submissions, automated decisions, overrides, and field-level diffs.")
    if db["audit"]:
        h2.download_button("Export chain (JSON)", json.dumps(db["audit"], indent=2), "vendorcheck_audit.json", mime="application/json", width="stretch")

    bad = chain_ok(db)
    if bad is None:
        st.success(f"Integrity verified · All {len(db['audit'])} audit entries match the SHA-256 hash chain.")
    else:
        st.error(f"Hash chain verification failed at entry #{bad + 1}.")

    if not db["subs"]:
        st.info("No audit events recorded yet. Submit a vendor or load demo data from the submission queue.")
        return

    ids = ordered_ids(db)
    sid = ss.get("audit_id") if ss.get("audit_id") in db["subs"] else ids[0]
    a1, a2 = st.columns([3.5, 1.5], vertical_alignment="center")
    picked = a1.selectbox("Select vendor", ids, index=ids.index(sid), format_func=lambda i: f"{db['subs'][i]['name']} ({i}) · {db['subs'][i]['status']}", label_visibility="collapsed")
    if picked != sid:
        ss.audit_id = picked
        st.rerun()
    a2.button("Open review →", type="primary", width="stretch", on_click=open_review, args=(sid,))

    rec = db["subs"][sid]
    events = list(reversed([e for e in db["audit"] if e["sub"] == sid]))
    ev_html = ""
    for e in events:
        action_key = e["action"].split(" ")[0]
        diff_rows = "".join(f"<div><b>{esc(x[0])}:</b> <s>{esc(x[1] or '—')}</s> → {esc(x[2] or '—')}</div>" for x in e.get("diff", []))
        diff_block = f"<div class='vc-diff'><div class='vc-diff-title'>FIELD-LEVEL DIFF</div>{diff_rows}</div>" if diff_rows else ""
        ev_html += (
            f"<div class='vc-ev'><div class='vc-ev-top'><div><span class='vc-etag e-{esc(action_key)}'>{esc(e['action'])}</span><b>{esc(e['actor'])}</b></div>"
            f"<span class='vc-ev-ts'>{esc(fmt_ts(e['ts']))} · #{esc(e['hash'][:10])}</span></div>"
            f"<div style='color:#334155'>{esc(e['detail'])}</div>{diff_block}</div>"
        )
    st.markdown(
        f"<div class='vc-card'><div style='display:flex;justify-content:space-between;align-items:center;margin-bottom:8px'>"
        f"<h3>{esc(rec['name'])} <span class='vc-ref' style='display:inline'>{esc(sid)}</span></h3>"
        f"<span class='vc-tag'>{len(events)} event(s)</span></div><div class='vc-tl'>{ev_html}</div></div>",
        unsafe_allow_html=True,
    )


# ---------- Vendor Master Registry View ----------
def view_master(db):
    sd = seed()
    bank_entries = [
        (owner, *k.partition("|")[::2], "Approved submission" if k in db["registry_owner"]["bank"] else "Seeded baseline")
        for k, owner in {**sd["bank"], **db["registry"]["bank"]}.items()
    ]
    tax_entries = [
        (owner, tax_id, "Approved submission" if tax_id in db["registry_owner"]["tax"] else "Seeded baseline")
        for tax_id, owner in {**sd["tax"], **db["registry"]["tax"]}.items()
    ]
    page_head("Vendor master registry", "Reference bank accounts and tax IDs used by Rule D1 to detect duplicates and payment-redirection collisions.")
    k1, k2 = st.columns(2)
    kpi(k1, "Registered bank accounts", len(bank_entries), "#0F766E", f"{sum(x[3] == 'Approved submission' for x in bank_entries)} added from approved submissions")
    kpi(k2, "Registered tax IDs", len(tax_entries), "#0369A1", f"{sum(x[2] == 'Approved submission' for x in tax_entries)} added from approved submissions")

    st.write("")

    def table(rows, headers, widths, render):
        if not rows:
            st.info("No matching entries in the vendor master.")
            return
        for c, hdr in zip(st.columns(widths), headers):
            c.markdown(f"<div class='vc-th'>{esc(hdr)}</div>", unsafe_allow_html=True)
        st.markdown("<div class='vc-hr' style='margin:0 0 6px'></div>", unsafe_allow_html=True)
        for row in rows:
            for c, cell in zip(st.columns(widths, vertical_alignment="center"), render(row)):
                c.markdown(cell, unsafe_allow_html=True)
            st.markdown("<div class='vc-hr'></div>", unsafe_allow_html=True)

    src_tag = lambda src: f"<span class='vc-tag {'green' if src == 'Approved submission' else 'grey'}'>{esc(src)}</span>"
    with st.container(border=True, key="card_master"):
        q = st.text_input("Search vendor master", placeholder="Filter by vendor name, account/IBAN, or tax ID…", label_visibility="collapsed").strip().lower()
        t_bank, t_tax = st.tabs([f"Bank accounts ({len(bank_entries)})", f"Tax IDs ({len(tax_entries)})"])
        with t_bank:
            table(
                [b for b in bank_entries if not q or q in " ".join(b).lower()],
                ["Vendor name", "Country", "Account / IBAN", "Source"], [2.2, 1.3, 2, 1.3],
                lambda b: [f"<div class='vc-vn'>{esc(b[0])}</div>", f"<div class='vc-cell'>{esc(country_name(b[1]))}</div>",
                           f"<span class='vc-ref' style='margin:0'>{esc(b[2])}</span>", src_tag(b[3])],
            )
        with t_tax:
            table(
                [t for t in tax_entries if not q or q in " ".join(t).lower()],
                ["Vendor name", "Tax ID", "Source"], [2.5, 2, 1.4],
                lambda t: [f"<div class='vc-vn'>{esc(t[0])}</div>", f"<span class='vc-ref' style='margin:0'>{esc(t[1])}</span>", src_tag(t[2])],
            )


# ---------- demo data (runs through the real engine) ----------
def demo_seed(db):
    def mk(sid, legal, cc, addr, mail, tax, holder, iban, bank, cur, ttype):
        d = dict(
            submission_id=sid, legal_name=legal, country=cc, address=addr, contact_email=mail, tax_id=tax, tax_country=cc, tax_type=ttype,
            bank=dict(account_holder=holder, account_number=iban, bank_code="", bank_country=cc, bank_name=bank, currency=cur),
            documents={"business_registration": {}, "tax_certificate": {}, "bank_proof": {}},
        )
        t = {
            "business_registration": f"Certificate of Incorporation. Company: {legal}. Registered office: {addr}.",
            "bank_proof": f"Bank letter. Account holder: {holder}. Account number: {iban}.",
            "tax_certificate": f"Tax registration certificate. Legal name {legal}. Registration number {tax}.",
        }
        names = {
            "business_registration": f"Business_Registration_{legal.split()[0]}.txt",
            "tax_certificate": f"Tax_Certificate_{cc}.txt",
            "bank_proof": f"Bank_Letter_{bank.split()[0]}.txt",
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
    submit(db, *mk("VC-2026-0398", "Delta Logistics Ltd", "GB", "9 Dock Road, London E16 1AB", "treasury@deltalogistics.co.uk", "GB987654321", "Delta Logistics Ltd", "GB77BARC20201530093459", "Barclays Bank", "GBP", "VAT"), "Demo")


# ---------- App Shell ----------
db = load()
sync(db)
ss = st.session_state
ss.setdefault("view", "Home")
ss.setdefault("speed", "Normal")
ss.setdefault("me", "Maren Klein")
me = ss.me.strip() or "Reviewer"

# Deep links on first load: ?view=queue|new|master|audit|home, ?open=<submission id>, ?run=<sample scenario name fragment>
if "booted" not in ss:
    ss.booted = True
    qp = st.query_params
    want = (qp.get("view") or "").lower()
    ss.view = next((v for v in ("Home", "New", "Queue", "Master", "Audit") if v.lower() == want), ss.view)
    if qp.get("open") in db["subs"]:
        ss.open_id = qp["open"]
    if qp.get("run"):
        match = next((n for n in SAMPLES if qp["run"].lower() in n.lower()), None)
        if match:
            start_sample_run(db, match)

with st.sidebar:
    st.markdown(
        "<div class='vc-brand'><div class='vc-brand-mark'>✓</div><div><div class='vc-brand-title'>VendorCheck</div>"
        "<div class='vc-brand-sub'>Supplier Risk &amp; Onboarding</div></div></div>",
        unsafe_allow_html=True,
    )
    st.markdown("<div class='vc-nav-label'>Workspace</div>", unsafe_allow_html=True)
    pending_cnt = sum(r["status"] == "PENDING" for r in db["subs"].values())
    nav_items = [("Home", "⌂  Start screen"), ("New", "＋  New submission")]
    if ss.get("live"):
        nav_items.append(("Live", "▶  Live run"))
    nav_items += [("Queue", f"☰  Submission queue ({pending_cnt})"), ("Master", "◫  Vendor master"), ("Audit", "⛓  Audit log")]
    for v, label in nav_items:
        st.button(label, key="nav" + v, type="primary" if ss.view == v and not ss.get("open_id") else "secondary", on_click=go, args=(v,), width="stretch")

    st.markdown("<div class='vc-nav-label'>Settings</div>", unsafe_allow_html=True)
    st.select_slider("Live run speed", list(SPEEDS), key="speed", help="Pause between pipeline steps during a live run")
    with st.expander("Reviewer profile"):
        st.text_input("Reviewer name", key="me")

    ini = "".join(w[0] for w in me.split()[:2]).upper() or "?"
    st.markdown(f"<div class='vc-me'><span class='vc-av'>{esc(ini)}</span><div><b>{esc(me)}</b>Senior Compliance Reviewer</div></div>", unsafe_allow_html=True)

    st.divider()
    if not ss.get("confirm_reset_all"):
        if st.button("Reset all data", width="stretch"):
            ss.confirm_reset_all = True
            st.rerun()
    else:
        st.warning("This clears submissions, audit history, uploaded files, and form state.")
        c_reset, c_cancel = st.columns(2)
        if c_reset.button("Confirm", type="primary", width="stretch"):
            reset_all()
            st.rerun()
        if c_cancel.button("Cancel", width="stretch"):
            ss.confirm_reset_all = False
            st.rerun()

sid = ss.get("open_id")
if sid and sid in db["subs"]:
    view_detail(db, sid, me)
else:
    {
        "Home": lambda: view_home(db),
        "New": lambda: view_new(db),
        "Live": lambda: view_live(db, me),
        "Queue": lambda: view_queue(db),
        "Master": lambda: view_master(db),
        "Audit": lambda: view_audit(db),
    }.get(ss.view, lambda: view_home(db))()
