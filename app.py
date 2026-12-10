from __future__ import annotations
from fastapi import HTTPException
import pathlib

from typing import Any, Dict, List, Optional
import json, os, re, smtplib, time
from collections import defaultdict, deque
from email.message import EmailMessage
from urllib.request import Request, urlopen
from fastapi import FastAPI, Request as FastAPIRequest
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from combine_and_score import (
    GLOSSARY_DICT,
    fetch_all,
    get_clinician_review_status,
    normalize_diagnosis,
    score_and_group,
)

app = FastAPI(title="Cancer Research Search", version="0.5.0")


class SearchRequest(BaseModel):
    query: str
    stage: Optional[str] = "all"
    trial_type: Optional[str] = "all"
    status: Optional[str] = "all"
    country: Optional[str] = "all"
    audience: Optional[str] = "patient"


def _matches_stage(sg: str, fs: str) -> bool:
    f = (fs or "all").lower()
    if f in ("all", "dont_know", "i_dont_know"):
        return True
    s = (sg or "unspecified").lower()
    if f == "early_localized":
        return s in ("early_localized", "mixed_stages", "unspecified")
    if f == "advanced_stage_iii_iv":
        return s in ("advanced_stage_iii_iv", "mixed_stages", "unspecified")
    return True


def _matches_trial_filters(item: Dict[str, Any], req: SearchRequest) -> bool:
    tt = (req.trial_type or "all").lower()
    if tt != "all" and (item.get("trial_type") or "").lower() != tt:
        return False
    st = (req.status or "all").lower()
    if st != "all" and st not in (item.get("recruiting_status") or "").lower():
        return False
    ct = (req.country or "all").lower()
    if ct != "all" and ct not in [c.lower() for c in (item.get("countries") or [])]:
        return False
    return _matches_stage(item.get("stage_group") or "unspecified", req.stage or "all")


@app.post("/api/search")
async def api_search(payload: SearchRequest):
    term = (payload.query or "").strip()
    if not term:
        return JSONResponse(
            {"normalized_query": "", "groups": {}, "clinician_review": {}, "glossary": GLOSSARY_DICT}
        )
    grouped = score_and_group(fetch_all(term), term)
    aud = (payload.audience or "patient").lower()
    serialized: Dict[str, List[Dict[str, Any]]] = {}
    for sec, items in grouped.items():
        out = []
        for it in items:
            row = {k: getattr(it, k, "") for k in it.__dataclass_fields__}
            row["score"] = int(round(it.research_score if aud == "research" else it.score))
            if it.category == "trial" and not _matches_trial_filters(row, payload):
                continue
            out.append(row)
        if sec == "Peer-Reviewed Literature" and aud == "research":
            out.sort(key=lambda x: (-x["score"], -(x.get("pub_year") or 0), x["title"]))
        serialized[sec] = out
    return JSONResponse(
        {
            "normalized_query": normalize_diagnosis(term),
            "clinician_review": get_clinician_review_status(term),
            "glossary": GLOSSARY_DICT,
            "groups": serialized,
        }
    )


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Cancer Research Search</title>
  <style>
    * { box-sizing: border-box; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 14px; background: #f6f8fa; color: #18202c; line-height: 1.45; }
    .wrap { max-width: 920px; margin: 0 auto; }
    .topbar { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
    h1 { font-size: 19px; margin: 0; }
    .support-strip { background: #ecfdf5; border: 1px solid #a7f3d0; color: #065f46; border-radius: 8px; padding: 8px 12px; font-size: 12.5px; margin-bottom: 10px; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; }
    .support-strip a { color: #047857; font-weight: 700; }
    .link-btn { border: 1px solid #cbd5e1; border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer; color: #1e293b; background: #fff; }
    .guardrail-banner { background: #eef6ff; border: 1px solid #bfdbfe; color: #1e3a8a; border-radius: 8px; padding: 9px 12px; font-size: 12.5px; margin-bottom: 10px; }
    .search-box { display: flex; gap: 8px; margin-bottom: 10px; }
    input[type="text"], select, textarea { font-family: inherit; font-size: 14px; border: 1px solid #cbd5e1; border-radius: 8px; padding: 8px 10px; background: #fff; color: #0f172a; max-width: 100%; }
    input[type="text"] { flex: 1; }
    button.primary { background: #0f4c81; color: #fff; border: none; border-radius: 8px; padding: 8px 16px; font-size: 14px; font-weight: 600; cursor: pointer; }
    .tabs { display: flex; gap: 6px; border-bottom: 2px solid #cbd5e1; margin: 12px 0; overflow-x: auto; }
    .tab-btn { background: #e2e8f0; border: none; border-radius: 8px 8px 0 0; padding: 9px 14px; font-size: 13.5px; font-weight: 600; color: #334155; cursor: pointer; white-space: nowrap; }
    .tab-btn.active { background: #0f4c81; color: #fff; }
    .filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 8px; margin-bottom: 12px; background: #fff; padding: 10px; border: 1px solid #e2e8f0; border-radius: 8px; }
    .filters label { display: flex; flex-direction: column; font-size: 11.5px; color: #475569; gap: 4px; min-width: 0; }
    .meta-bar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 12.5px; }
    .sec-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin: 14px 0 8px; padding-bottom: 4px; border-bottom: 1px solid #cbd5e1; }
    .sec-head h2 { font-size: 16px; margin: 0; }
    .card { background: #fff; border: 1px solid #e2e8f0; border-left: 4px solid #0f4c81; border-radius: 8px; padding: 12px 14px; margin-bottom: 10px; }
    .card.au-trial { border-left-color: #047857; background: #f8fffe; }
    .card.superseded { opacity: 0.72; border-left-color: #94a3b8; }
    .card-top { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; }
    .card-title { font-weight: 600; font-size: 14.5px; color: #0f172a; text-decoration: none; }
    .card-title:hover { text-decoration: underline; }
    .score-box { text-align: right; min-width: 165px; font-size: 12px; color: #334155; }
    .score-num { font-weight: 700; color: #0f4c81; font-size: 13px; }
    .score-sub { font-size: 10.5px; color: #64748b; }
    .badges { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0; font-size: 11.5px; }
    .badge { background: #f1f5f9; color: #1e293b; padding: 2px 8px; border-radius: 999px; border: 1px solid #e2e8f0; }
    .badge.au { background: #d1fae5; color: #065f46; border-color: #6ee7b7; font-weight: 600; }
    .badge.type { background: #e0f2fe; color: #075985; border-color: #7dd3fc; font-weight: 600; }
    .badge.early { background: #ede9fe; color: #5b21b6; border-color: #c4b5fd; font-weight: 600; }
    .badge.sup { background: #fee2e2; color: #991b1b; border-color: #fca5a5; font-weight: 600; }
    .caveat-line { font-size: 12px; color: #7c2d12; background: #fff7ed; border: 1px solid #fed7aa; border-radius: 6px; padding: 5px 9px; margin: 6px 0; }
    .summary-box { background: #f8fafc; border-radius: 6px; padding: 8px 10px; margin: 6px 0; font-size: 13px; }
    .summary-tag { font-size: 11px; font-weight: 700; color: #475569; text-transform: uppercase; }
    .q-box { background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 6px; padding: 7px 10px; margin: 6px 0; font-size: 12.5px; }
    .q-box ul { margin: 4px 0 0 18px; padding: 0; }
    .gloss-term { border-bottom: 1px dashed #0f4c81; color: #0f4c81; cursor: pointer; font-weight: 600; }
    .gloss-tip { position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%); background: #0f172a; color: #fff; padding: 10px 14px; border-radius: 8px; max-width: 440px; width: 92%; font-size: 13px; z-index: 80; display: none; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.25); }
    .card-foot { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-top: 8px; font-size: 12px; color: #475569; }
    .report-btn { background: #fff; border: 1px solid #cbd5e1; border-radius: 6px; padding: 3px 8px; font-size: 11.5px; cursor: pointer; color: #334155; }
    .modal-backdrop { display: none; position: fixed; inset: 0; background: rgba(15, 23, 42, 0.45); align-items: center; justify-content: center; padding: 16px; z-index: 50; }
    .modal-backdrop.open { display: flex; }
    .modal { background: #fff; border-radius: 10px; max-width: 480px; width: 100%; padding: 16px; }
  
.btn-fund {
  display: inline-block;
  margin-top: 10px;
  background-color: #b45309;
  color: #ffffff;
  font-weight: 600;
  text-decoration: none;
  padding: 10px 18px;
  border-radius: 8px;
  transition: background-color 0.15s ease;
}
.btn-fund:hover {
  background-color: #92400e;
}
</style>
<script defer src="https://cloud.umami.is/script.js" data-website-id="ecc54cd7-a45b-4426-abbf-46fa8a6fa165"></script>
</head>
<body>
  <div class="wrap">
    <div class="topbar">
      <h1>Cancer Research Search</h1>
      <button type="button" class="link-btn" onclick="openPrivacy()">Privacy Policy</button>
    </div>
    <div class="support-strip">
      <span><strong>Need to talk to someone?</strong> Free, confidential Australian cancer support: <a href="https://www.cancer.org.au/support-and-services" target="_blank">Cancer Council 13 11 20</a></span>
      <a href="#" onclick="switchTab('learn');return false;">More support &amp; glossary →</a>
    </div>
    <section style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:11px 13px;margin-bottom:10px">
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px">
        <strong style="font-size:11px;color:#0f4c81;text-transform:uppercase">Working Prototype — Currently in Development</strong>
        <a href="/support" style="background:#0f4c81;color:#fff;text-decoration:none;border-radius:8px;padding:7px 13px;font-size:12.5px;font-weight:700">Help Fund the Next Stage</a>
      </div>
      <p style="margin:5px 0 0;font-size:12.5px">We're developing a free platform to make cancer research, clinical trials and treatment guidelines more accessible to everyone. This is our Minimum Viable Product (MVP). You can explore and use the prototype today while we continue to develop, test and refine its capabilities. We're currently seeking <strong>$25,000 in private funding</strong> to support the next stage of development.</p>
      <a href="/support" class="btn-fund">Help fund the next stage</a>
    </section>
    <div class="guardrail-banner">
      <strong>Retrieval-only summaries:</strong> Summaries come strictly from retrieved trials, guidelines, and papers—this tool does not answer medical questions from general AI knowledge or provide personal medical advice. Always discuss options with a qualified clinician.
    </div>
    <form class="search-box" onsubmit="runSearch(event)">
      <input id="queryInput" type="text" value="melanoma on my arm" />
      <button type="submit" class="primary">Search</button>
    </form>
    <div class="meta-bar" id="metaBar"></div>
    <div class="tabs">
      <button type="button" id="tabBtn-trials" class="tab-btn active" onclick="switchTab('trials')">Trials</button>
      <button type="button" id="tabBtn-research" class="tab-btn" onclick="switchTab('research')">Research &amp; Guidelines</button>
      <button type="button" id="tabBtn-learn" class="tab-btn" onclick="switchTab('learn')">Learn &amp; Support</button>
    </div>
    <div id="pane-trials">
      <div class="filters">
        <label>Stage or Mutation
          <select id="stageFilter" onchange="runSearch()">
            <option value="all">All stages</option>
            <option value="dont_know">I don't know my stage or mutation</option>
            <option value="early_localized">Early / Localized</option>
            <option value="advanced_stage_iii_iv">Stage III–IV / Advanced</option>
          </select>
        </label>
        <label>Trial Type
          <select id="typeFilter" onchange="runSearch()">
            <option value="all">All trial types</option>
            <option value="Treatment">Treatment</option>
            <option value="Observational">Observational</option>
          </select>
        </label>
        <label>Recruiting Status
          <select id="statusFilter" onchange="runSearch()">
            <option value="all">All statuses</option>
            <option value="Recruiting">Recruiting</option>
            <option value="Not Yet Recruiting">Not Yet Recruiting</option>
          </select>
        </label>
        <label>Country Focus
          <select id="countryFilter" onchange="runSearch()">
            <option value="all">Australia first</option>
            <option value="Australia">Australia only</option>
            <option value="United States">United States</option>
            <option value="Germany">Germany</option>
            <option value="United Kingdom">United Kingdom</option>
          </select>
        </label>
      </div>
      <div id="trialsContainer"></div>
    </div>
    <div id="pane-research" style="display:none">
      <div style="display:flex;justify-content:flex-end;margin-bottom:8px;gap:6px;align-items:center;font-size:12.5px">
        <span>Ranking mode:</span>
        <select id="audienceToggle" onchange="runSearch()">
          <option value="patient">For patients (guidelines &amp; treatments first)</option>
          <option value="research">Research (includes basic science)</option>
        </select>
      </div>
      <div id="researchContainer"></div>
    </div>
    <div id="pane-learn" style="display:none"></div>
  </div>
  <div id="glossTip" class="gloss-tip" onclick="this.style.display='none'"></div>
  <div class="modal-backdrop" id="reportModal">
    <div class="modal">
      <h3>Report a problem</h3>
      <p id="reportTarget" style="font-size:12.5px;color:#475569"></p>
      <select id="reportReason" style="width:100%;margin-bottom:8px">
        <option value="outdated_status">Status may be out of date</option>
        <option value="wrong_subtype">Subtype / relevance looks off</option>
        <option value="summary_issue">Summary or label issue</option>
        <option value="broken_link">Link or metadata problem</option>
      </select>
      <textarea id="reportNote" rows="3" style="width:100%;margin-bottom:8px" placeholder="Optional note (kept in browser session only)"></textarea>
      <div style="display:flex;justify-content:flex-end;gap:8px">
        <button type="button" class="link-btn" onclick="closeModal('reportModal')">Cancel</button>
        <button type="button" class="primary" onclick="submitReport()">Submit flag</button>
      </div>
    </div>
  </div>
  <div class="modal-backdrop" id="privacyModal">
    <div class="modal">
      <h3>Privacy Policy</h3><p style="font-size:13px"><strong>Support enquiries (/support) are separate.</strong> Contact details submitted on <a href="/support">/support</a> are used only to respond to your enquiry and are kept completely separate from medical searches.</p>
      <p style="font-size:13px"><strong>No searches or personal details are stored.</strong> Search terms are used only in memory to query public registries and return results. Nothing is saved to disk or database.</p>
      <button type="button" class="primary" onclick="closeModal('privacyModal')">Close</button>
    </div>
  </div>
  <script>
    const sessionFlags = [];
    let GLOSSARY = {};
    const esc = s => String(s || "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    function showTip(term) {
      const d = GLOSSARY[term.toLowerCase()];
      if (!d) return;
      const el = document.getElementById("glossTip");
      el.innerHTML = `<strong>${esc(term)}:</strong> ${esc(d)} <span style="opacity:.75;font-size:11px">(tap to close)</span>`;
      el.style.display = "block";
    }
    function linkGlossary(txt) {
      let out = esc(txt);
      for (const term of Object.keys(GLOSSARY)) {
        const re = new RegExp(`\b(${term})\b`, "i");
        out = out.replace(re, `<span class="gloss-term" onclick="showTip('${term}')" title="${esc(GLOSSARY[term])}">$1</span>`);
      }
      return out;
    }
    function switchTab(name) {
      ["trials", "research", "learn"].forEach(t => {
        document.getElementById("pane-" + t).style.display = (t === name) ? "block" : "none";
        document.getElementById("tabBtn-" + t).classList.toggle("active", t === name);
      });
    }
    const openPrivacy = () => document.getElementById("privacyModal").classList.add("open");
    const openReport = (t, u) => {
      document.getElementById("reportTarget").textContent = t + (u ? " (" + u + ")" : "");
      document.getElementById("reportNote").value = "";
      document.getElementById("reportModal").classList.add("open");
    };
    const closeModal = id => document.getElementById(id).classList.remove("open");
    const submitReport = () => {
      sessionFlags.push({
        target: document.getElementById("reportTarget").textContent,
        reason: document.getElementById("reportReason").value,
        note: document.getElementById("reportNote").value
      });
      closeModal("reportModal");
      alert("Recorded in this browser session only.");
    };
    function toggleMore(id, btn) {
      const el = document.getElementById(id);
      const open = el.style.display === "inline";
      el.style.display = open ? "none" : "inline";
      btn.textContent = open ? "Read more" : "Show less";
    }
    async function runSearch(ev) {
      if (ev) ev.preventDefault();
      const query = document.getElementById("queryInput").value.trim();
      if (!query) return;
      document.getElementById("trialsContainer").innerHTML = "<p>Searching registries and literature...</p>";
      const res = await fetch("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          stage: document.getElementById("stageFilter").value,
          trial_type: document.getElementById("typeFilter").value,
          status: document.getElementById("statusFilter").value,
          country: document.getElementById("countryFilter").value,
          audience: document.getElementById("audienceToggle").value
        })
      });
      renderResponse(await res.json());
    }
    function renderCard(it, idx, prefix) {
      const cls = ["card", it.is_australian ? "au-trial" : "", it.superseded ? "superseded" : ""].filter(Boolean).join(" ");
      const sc = Math.round(Number(it.score || 0));
      const sumId = `sum_${prefix}_${idx}`;
      const isTrial = it.category === "trial";
      const footMeta = isTrial
        ? `Source: <strong>${esc(it.source_name || "")}</strong> · Record updated: <strong>${esc(it.last_updated || "N/A")}</strong>`
        : `Journal: <strong>${esc(it.journal_name || it.source_name || "")}</strong> · Published: <strong>${esc(it.pub_year || it.year_or_status || "")}</strong> · Indexed via ${esc(it.source_name || "")}`;
      const qsHtml = (it.questions_to_ask && it.questions_to_ask.length)
        ? `<details class="q-box"><summary style="cursor:pointer;font-weight:600;color:#075985">Questions to ask your care team (${it.questions_to_ask.length})</summary><ul>${it.questions_to_ask.map(q => `<li>${esc(q)}</li>`).join("")}</ul></details>`
        : "";
      return `<div class="${cls}">
        <div class="card-top">
          <a class="card-title" href="${esc(it.url)}" target="_blank">${esc(it.title)}</a>
          <div class="score-box">
            <div class="score-num">Relevance: ${esc(sc)}</div>
            <div class="score-sub">Relevance to your search, not eligibility</div>
            <div>${esc(it.score_reason || "")}</div>
          </div>
        </div>
        <div class="badges">
          ${it.au_locations_summary ? `<span class="badge au">${esc(it.au_locations_summary)}</span>` : (it.is_australian ? `<span class="badge au">Australia trial site</span>` : "")}
          ${it.early_phase_label ? `<span class="badge early">${esc(it.early_phase_label)}</span>` : ""}
          ${it.trial_type ? `<span class="badge type">${esc(it.trial_type)}</span>` : ""}
          ${it.paper_type ? `<span class="badge type">${esc(it.paper_type)}</span>` : ""}
          ${it.superseded ? `<span class="badge sup">${esc(it.superseded_note || "Superseded")}</span>` : ""}
          <span class="badge">${esc(it.year_or_status || "")}</span>
        </div>
        ${it.eligibility_caveat ? `<div class="caveat-line">${esc(it.eligibility_caveat)}</div>` : ""}
        ${it.plain_english ? `<div class="summary-box"><div class="summary-tag">${esc(it.summary_label || "Summary")}</div><div>${linkGlossary(it.plain_english)}${it.full_summary ? ` <span id="${sumId}" style="display:none">${linkGlossary(it.full_summary.slice(it.plain_english.length))}</span> <a href="#" onclick="toggleMore('${sumId}',this);return false;" style="font-size:12px;font-weight:600">Read more</a>` : ""}</div></div>` : ""}
        ${qsHtml}
        ${it.abstract ? `<details style="margin-top:6px;font-size:12.5px"><summary style="cursor:pointer;color:#0f4c81;font-weight:600">Source abstract / details</summary><p style="white-space:pre-line">${esc(it.abstract)}</p></details>` : ""}
        <div class="card-foot">
          <div>${footMeta}${it.url ? ` · <a href="${esc(it.url)}" target="_blank">Original record</a>` : ""}</div>
          <button type="button" class="report-btn" onclick="openReport(${JSON.stringify(it.title)},${JSON.stringify(it.url)})">Report a problem</button>
        </div>
      </div>`;
    }
    function renderLearnTab(nq) {
      const gItems = Object.entries(GLOSSARY).map(([k, v]) => `<li><strong>${esc(k)}:</strong> ${esc(v)}</li>`).join("");
      document.getElementById("pane-learn").innerHTML = `
        <div class="card"><strong>Understanding ${esc(nq || "your diagnosis")} (Trusted Guides)</strong><ul style="margin:6px 0 0 18px">
          <li><a href="https://www.cancer.org.au/cancer-information/types-of-cancer" target="_blank">Cancer Council Australia — Cancer Types &amp; Patient Guides</a></li>
          <li><a href="https://www.canceraustralia.gov.au/cancer-types" target="_blank">Cancer Australia — Diagnosis, Staging &amp; Questions for Your Doctor</a></li>
          <li><a href="https://www.eviq.org.au/patients-and-carers" target="_blank">eviQ — Patient &amp; Carer Treatment Information Sheets</a></li>
        </ul></div>
        <div class="card"><strong>How Clinical Trials Work</strong><ul style="margin:6px 0 0 18px">
          <li><a href="https://www.australiancancertrials.gov.au/" target="_blank">Australian Cancer Trials — How Trials Work &amp; Finding a Study</a></li>
          <li><a href="https://www.cancer.org.au/cancer-information/treatment/clinical-trials" target="_blank">Cancer Council Australia — Understanding Phases, Consent &amp; Costs</a></li>
        </ul></div>
        <div class="card"><strong>Practical, Financial &amp; Emotional Support (Australia)</strong><ul style="margin:6px 0 0 18px">
          <li><strong>Cancer Council Information &amp; Support:</strong> Call <strong>13 11 20</strong> or visit <a href="https://www.cancer.org.au/support-and-services" target="_blank">cancer.org.au/support-and-services</a></li>
          <li><a href="https://www.cancer.org.au/support-and-services/practical-and-financial-assistance" target="_blank">Transport, Accommodation &amp; Financial Assistance</a></li>
        </ul></div>
        <div class="card"><strong>Plain-Language Glossary</strong><p style="font-size:12.5px;color:#475569;margin:4px 0">Tip: You can also tap any dashed blue term inside trial or paper summaries.</p><ul style="margin:6px 0 0 18px;font-size:13px">${gItems}</ul></div>`;
    }
    function renderResponse(data) {
      GLOSSARY = data.glossary || {};
      const rev = data.clinician_review || {};
      const g = data.groups || {};
      const trials = g["Active Clinical Trials"] || [];
      const guides = g["Clinical Practice Guidelines & Reviews"] || [];
      const papers = g["Peer-Reviewed Literature"] || [];
      document.getElementById("metaBar").innerHTML = `<div>Normalized query: <strong>${esc(data.normalized_query || "")}</strong></div>`;
      document.getElementById("tabBtn-trials").textContent = `Trials (${trials.length})`;
      document.getElementById("tabBtn-research").textContent = `Research & Guidelines (${guides.length + papers.length})`;
      document.getElementById("trialsContainer").innerHTML = `<div class="sec-head"><h2>Active Clinical Trials (${trials.length})</h2><a href="#" onclick="switchTab('learn');return false;" style="font-size:12.5px;font-weight:600;color:#0f4c81" title="Clinical trials test new or improved ways to prevent, detect, or treat cancer in carefully monitored phases.">How clinical trials work ↗</a></div>` + (trials.length ? trials.map((it, i) => renderCard(it, i, "t")).join("") : `<p style="font-size:13px;color:#64748b">No matching trials for current filters.</p>`);
      document.getElementById("researchContainer").innerHTML = `<div class="sec-head"><h2>Clinical Practice Guidelines &amp; Reviews (${guides.length})</h2></div>` + (guides.length ? guides.map((it, i) => renderCard(it, i, "g")).join("") : `<p style="font-size:13px;color:#64748b">No matching guidelines found.</p>`) + `<div class="sec-head"><h2>Peer-Reviewed Literature (${papers.length})</h2></div>` + (papers.length ? papers.map((it, i) => renderCard(it, i, "p")).join("") : `<p style="font-size:13px;color:#64748b">No matching papers found.</p>`);
      renderLearnTab(data.normalized_query);
    }
    runSearch();
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML_PAGE

@app.get("/health")
def health():
    return {"status": "ok"}

from pydantic import BaseModel, Field
ALLOWED_INTERESTS = {"Financial support", "Corporate sponsorship", "Medical or scientific collaboration", "Technical assistance", "Introduction to a potential supporter", "General enquiry"}
_buckets = defaultdict(deque)
class EnquiryIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    organisation: str = ""
    location: str = ""
    interest: str
    message: str = Field(..., min_length=5, max_length=4000)
    website: str = ""
    started_at: Optional[float] = None
def _mail_enquiry(d: dict) -> tuple[bool, str]:
    to_addr = os.getenv("CONTACT_TO_EMAIL", "jamiegough01@gmail.com").strip() or "jamiegough01@gmail.com"
    body = f"Name: {d['name']}\nEmail: {d['email']}\nOrganisation: {d['organisation'] or 'Not provided'}\nLocation: {d['location'] or 'Not provided'}\nInterest: {d['interest']}\n\nMessage:\n{d['message']}"
    subj = f"[Cancer Research Search] {d['interest']} - {d['name']}"
    key = os.getenv("RESEND_API_KEY", "").strip()
    frm = os.getenv("CONTACT_FROM_EMAIL", "").strip() or "onboarding@resend.dev"
    host = os.getenv("SMTP_HOST", "").strip()
    if not key and not host:
        return False, "Email delivery is not configured yet on Render."
    try:
        if key:
            req = Request("https://api.resend.com/emails", data=json.dumps({"from": frm, "to": [to_addr], "reply_to": d["email"], "subject": subj, "text": body}).encode(), headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, method="POST")
            with urlopen(req, timeout=10) as r:
                return (200 <= r.status < 300), ""
        port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
        user, pwd = os.getenv("SMTP_USER", "").strip(), os.getenv("SMTP_PASS", "").strip()
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"], msg["Reply-To"] = subj, (frm or user), to_addr, d["email"]
        msg.set_content(body)
        with smtplib.SMTP(host, port, timeout=10) as srv:
            srv.starttls()
            if user and pwd: srv.login(user, pwd)
            srv.send_message(msg)
        return True, ""
    except Exception:
        return False, "Unable to send enquiry right now. Please try again later."

def _send_resend_enquiry(payload_dict: dict) -> tuple[bool, str]:
    import os, requests

    api_key = (os.getenv("RESEND_API_KEY") or "").strip()
    to_email = (os.getenv("CONTACT_TO_EMAIL") or "").strip()
    from_email = (os.getenv("CONTACT_FROM_EMAIL") or "onboarding@resend.dev").strip()

    if not api_key or not to_email:
        return False, "Email delivery is not configured yet on Render."

    lines = [
        f"Name: {payload_dict.get('name', '')}",
        f"Email: {payload_dict.get('email', '')}",
        f"Organisation: {payload_dict.get('organisation', '')}",
        f"Location: {payload_dict.get('location', '')}",
        f"Area of interest: {payload_dict.get('interest', payload_dict.get('area_of_interest', ''))}",
        "",
        "Message:",
        str(payload_dict.get('message', '')),
    ]
    body = {
        "from": from_email,
        "to": [to_email],
        "subject": f"Support Enquiry: {payload_dict.get('name', 'Enquiry')}",
        "text": "\n".join(lines),
    }
    if payload_dict.get("email"):
        body["reply_to"] = str(payload_dict["email"])

    try:
        resp = requests.post(
            "https://api.resend.com/emails",
            json=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Mozilla/5.0 (compatible; CancerMVP/1.0; +https://cancer-mvp.onrender.com)",
            },
            timeout=15,
        )
        print("RESEND_RESPONSE:", resp.status_code, resp.text[:300], flush=True)
        if 200 <= resp.status_code < 300:
            return True, "Thank you — your enquiry has been sent."
        return False, f"Email delivery failed ({resp.status_code}): {resp.text[:200]}"
    except Exception as e:
        return False, f"Email delivery error: {e}"
@app.post("/api/support-enquiry")
async def api_support_enquiry(req: FastAPIRequest):
    try:
        payload = await req.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    ok, msg = _send_resend_enquiry(payload)
    print("SUPPORT_ENQUIRY_RESULT:", ok, msg, flush=True)
    if not ok:
        raise HTTPException(status_code=503, detail=msg)
    return {"ok": True, "message": msg}

@app.get("/support", response_class=HTMLResponse)
async def support_page():
    return (pathlib.Path(__file__).resolve().parent / "support.html").read_text(encoding="utf-8")
