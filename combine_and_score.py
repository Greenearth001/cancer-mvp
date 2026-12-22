from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import datetime
import html
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import xml.etree.ElementTree as ET
import requests

CURRENT_YEAR = datetime.date.today().year
TODAY_STR = datetime.date.today().isoformat()
HEADERS = {"User-Agent": "CancerMVP/0.5 (australian-oncology-research-aggregator)"}

COMMON_TYPOS = {
    "melannoma": "melanoma",
    "malanoma": "melanoma",
    "melonoma": "melanoma",
    "melanmoa": "melanoma",
    "melenoma": "melanoma",
    "melanomoa": "melanoma",
    "leukima": "leukemia",
    "leukimea": "leukemia",
    "leukimia": "leukemia",
    "lyphoma": "lymphoma",
    "lymphoam": "lymphoma",
    "gliobastoma": "glioblastoma",
    "prostrate cancer": "prostate cancer",
    "breast caner": "breast cancer",
    "lung caner": "lung cancer",
}

FILLER_PREFIXES = [
    r"^\s*(hi|hello|hey)[,!\s]+",
    r"^\s*(i\s+have\s+a|i\s+have\s+an|i\s+have|i've\s+got\s+a|i've\s+got|i\s+was\s+diagnosed\s+with|diagnosed\s+with|my\s+mom\s+has|my\s+dad\s+has|looking\s+for|what\s+can\s+i\s+try\s+for|treatments\s+for|trials\s+for)\s+",
]

BODY_LOC = r"\s+(in|on|at|around|under|behind|near)\s+(my|the|left|right)\s+(arm|leg|hand|foot|back|chest|neck|face|shoulder|thigh|calf|head|scalp|nose|ear|lip|skin)\b.*$"
FILLER_SUFFIXES = [
    r"[,.\s]+(what\s+can\s+i\s+try|what\s+are\s+my\s+options|any\s+trials|help\s+me|please)\s*[?!.]*$",
    BODY_LOC,
]

RARE_SUBTYPES = {
    "anorectal", "mucosal", "uveal", "ocular", "acral",
    "conjunctival", "sinonasal", "vulvar", "vaginal",
    "leptomeningeal", "desmoplastic",
}

ALARMING_RE = re.compile(
    r"\b(highly\s+aggressive|aggressive|very\s+poor\s+prognosis|poor\s+prognosis|dismal\s+prognosis|grim\s+prognosis|often\s+fatal|rapidly\s+fatal|deadly)\b",
    re.I,
)

GLOSSARY_DICT: Dict[str, str] = {
    "neoadjuvant": "Treatment given before surgery to shrink a tumour or test how well a medicine works.",
    "adjuvant": "Extra treatment given after surgery to lower the chance of cancer coming back.",
    "resectable": "Able to be removed completely with surgery.",
    "unresectable": "Cannot be safely or completely removed with surgery alone.",
    "single-arm": "Everyone in the study receives the study treatment; there is no comparison group.",
    "open-label": "Both you and your doctors know which treatment you are receiving.",
    "pharmacokinetics": "How the body absorbs, moves, breaks down, and clears a medicine over time.",
    "biomarkers": "Biological signs in tissue or blood (such as gene changes) that help guide treatment.",
}

TRUSTED_GUIDELINES: List[Dict[str, Any]] = [
    {
        "keywords": ["melanoma"],
        "title": "Clinical Practice Guidelines for the Diagnosis and Management of Melanoma",
        "url": "https://www.cancer.org.au/clinical-guidelines/skin-cancer/melanoma",
        "source_name": "Cancer Council Australia",
        "year": 2024,
        "abstract": "Australian national evidence-based clinical practice guidelines covering diagnosis, biopsy, surgical margins, sentinel lymph node biopsy, systemic therapy, and follow-up care for melanoma.",
    },
    {
        "keywords": ["melanoma", "breast", "lung", "prostate", "bowel", "colorectal", "cancer"],
        "title": "eviQ Cancer Treatments Online — Australian Evidence-Based Treatment Protocols",
        "url": "https://www.eviq.org.au/",
        "source_name": "eviQ (Cancer Institute NSW)",
        "year": 2025,
        "abstract": "Australian government point-of-care clinical protocols for medical oncology, radiation oncology, haematology, and cancer genetics.",
    },
    {
        "keywords": ["breast"],
        "title": "Guidance for the Management of Early Breast Cancer",
        "url": "https://www.canceraustralia.gov.au/clinical-best-practice/breast-cancer",
        "source_name": "Cancer Australia · Cancer Council",
        "year": 2024,
        "abstract": "Australian clinical best-practice guidance covering surgery, radiotherapy, systemic therapies, and survivorship care for early breast cancer.",
    },
    {
        "keywords": ["lung"],
        "title": "Clinical Practice Guidelines for the Treatment of Lung Cancer",
        "url": "https://www.cancer.org.au/clinical-guidelines/lung-cancer",
        "source_name": "Cancer Council Australia",
        "year": 2024,
        "abstract": "Australian multidisciplinary clinical practice guidelines covering diagnosis, staging, surgery, radiotherapy, targeted therapy, and immunotherapy for lung cancer.",
    },
    {
        "keywords": ["prostate"],
        "title": "Clinical Practice Guidelines for PSA Testing and Management of Test-Detected Prostate Cancer",
        "url": "https://www.cancer.org.au/clinical-guidelines/prostate-cancer",
        "source_name": "Cancer Council Australia",
        "year": 2024,
        "abstract": "Australian clinical practice recommendations for prostate cancer testing, active surveillance, surgery, radiation, and systemic management.",
    },
    {
        "keywords": ["bowel", "colorectal", "colon", "rectal"],
        "title": "Clinical Practice Guidelines for the Prevention, Early Detection and Management of Colorectal Cancer",
        "url": "https://www.cancer.org.au/clinical-guidelines/bowel-cancer",
        "source_name": "Cancer Council Australia",
        "year": 2023,
        "abstract": "Australian national clinical practice guidelines for screening, surgical resection, adjuvant therapy, and follow-up of colorectal cancer.",
    },
]


def get_clinician_review_status(raw_diag: str) -> Dict[str, str]:
    return {
        "reviewed": "false",
        "status_label": "",
        "reviewer_note": "",
    }


def normalize_diagnosis(raw: str) -> str:
    q = html.unescape((raw or "").strip())
    low = q.lower()
    for typo, fix in COMMON_TYPOS.items():
        low = re.sub(rf"\b{re.escape(typo)}\b", fix, low)
    for pat in FILLER_PREFIXES + FILLER_SUFFIXES:
        low = re.sub(pat, "", low).strip()
    low = re.sub(r"^(a|an|the)\s+", "", low).strip()
    low = re.sub(r"[?!.,;]+$", "", low).strip()
    return low or q


def _extract_keywords(clean_diag: str) -> List[str]:
    stop = {
        "cancer", "tumor", "tumour", "disease", "stage", "with", "for",
        "and", "the", "have", "what", "can", "try", "treatment", "treatments", "therapy",
    }
    tokens = re.findall(r"[a-z0-9\-]{3,}", clean_diag.lower())
    return [t for t in tokens if t not in stop] or tokens


# Relevance is a prerequisite, not a bonus for location or trial status.
# These are search aliases, not a diagnostic or eligibility classification.
_SKIN_SUBTYPES = {
    "melanoma": r"(?<!non-)\bmelanomas?\b",
    "basal cell carcinoma": r"\b(?:basal[ -]cell (?:carcinomas?|cancers?)|bcc)\b",
    "cutaneous squamous cell carcinoma": r"\b(?:cutaneous squamous[ -]cell (?:carcinomas?|cancers?)|skin squamous[ -]cell (?:carcinomas?|cancers?)|cscc)\b",
    "merkel cell carcinoma": r"\bmerkel[ -]cell (?:carcinomas?|cancers?)\b",
}
_DISEASE_PATTERNS = {
    "skin cancer": r"\b(?:skin cancers?|skin malignanc(?:y|ies)|cutaneous (?:cancers?|malignanc(?:y|ies)|carcinomas?)|non[ -]?melanoma skin cancers?|keratinocyte (?:cancers?|carcinomas?))\b",
    **_SKIN_SUBTYPES,
    "breast cancer": r"\b(?:breast (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)|mammary carcinoma|triple[ -]negative breast|tnbc)\b",
    "lung cancer": r"\b(?:lung (?:cancers?|carcinomas?|neoplasms?|tumou?rs?|adenocarcinoma)|pulmonary adenocarcinoma|nsclc|sclc|(?:non[ -])?small[ -]cell lung)\b",
    "prostate cancer": r"\b(?:prostat(?:e|ic) (?:cancers?|carcinomas?|adenocarcinoma|neoplasms?|tumou?rs?))\b",
    "colorectal cancer": r"\b(?:(?:colorectal|bowel|colon|rectal) (?:cancers?|carcinomas?|adenocarcinoma|neoplasms?|tumou?rs?)|colorectal adenocarcinoma)\b",
    "pancreatic cancer": r"\b(?:pancrea(?:s|tic) (?:cancers?|carcinomas?|neoplasms?|tumou?rs?|(?:ductal )?adenocarcinoma)|pdac)\b",
    "bladder cancer": r"\bbladder (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)\b",
    "kidney cancer": r"\b(?:(?:kidney|renal) (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)|renal cell carcinoma|rcc)\b",
    "ovarian cancer": r"\b(?:ovary|ovarian) (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)\b",
    "cervical cancer": r"\b(?:cervical|cervix) (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)\b",
    "endometrial cancer": r"\b(?:endometrial|uterine|uterus) (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)\b",
    "liver cancer": r"\b(?:liver (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)|hepatocellular carcinoma|hcc)\b",
    "stomach cancer": r"\b(?:gastric|stomach) (?:cancers?|carcinomas?|adenocarcinoma|neoplasms?|tumou?rs?)\b",
    "oesophageal cancer": r"\b(?:oesophag(?:eal|us)|esophag(?:eal|us)) (?:cancers?|carcinomas?|adenocarcinoma|neoplasms?|tumou?rs?)\b",
    "leukemia": r"\b(?:leuka?emias?|aml|cll|cml)\b",
    "lymphoma": r"\b(?:lymphomas?|hodgkin(?:'s)? disease)\b",
    "myeloma": r"\bmyelomas?\b",
    "brain cancer": r"\bbrain (?:cancers?|tumou?rs?|neoplasms?)\b",
    "glioblastoma": r"\bglioblastomas?\b",
    "glioma": r"\bgliomas?\b",
    "astrocytoma": r"\bastrocytomas?\b",
    "thyroid cancer": r"\bthyroid (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)\b",
    "head and neck cancer": r"\bhead and neck (?:cancers?|carcinomas?|squamous[ -]cell carcinoma|neoplasms?)\b",
    "testicular cancer": r"\b(?:testicular|testis) (?:cancers?|carcinomas?|neoplasms?|tumou?rs?)\b",
    "sarcoma": r"\bsarcomas?\b",
}
_GENERAL_QUERY_WORDS = {
    "cancer", "cancers", "tumor", "tumors", "tumour", "tumours",
    "research", "clinical", "trial", "trials", "study", "studies",
    "latest", "new", "advanced", "early", "stage", "treatment", "treatments",
    "therapy", "therapies", "options", "information", "about", "find",
    "for", "and", "the", "with", "all", "best", "guidelines", "papers",
    "patients", "patient", "does", "what", "how", "help", "search",
    "immunotherapy", "chemotherapy", "radiotherapy", "surgery", "survival",
    "diagnosis", "screening", "prevention", "targeted", "metastatic",
    "carcinoma", "disease", "malignancy", "have", "can", "try",
}


def _disease_matches(query: str, title: str, condition_text: str = "") -> List[str]:
    # Never use an abstract or eligibility exclusions as proof of a cancer type.
    q = query.lower()
    evidence = f"{title} {condition_text}".lower()
    # Strip non-melanoma phrases before testing the melanoma alias.
    def matches(key: str, value: str) -> bool:
        if key == "melanoma":
            value = re.sub(r"\bnon[ -]?melanoma\b", "", value)
        return bool(re.search(_DISEASE_PATTERNS[key], value))

    requested = [k for k in _DISEASE_PATTERNS if k != "skin cancer" and matches(k, q)]
    # Explicit subtypes take priority over a broad skin cancer request.
    if matches("skin cancer", q) and not any(k in _SKIN_SUBTYPES for k in requested):
        requested.append("skin cancer")
    # Common one-word searches, without treating every organ mention as cancer.
    if not requested:
        short = {
            "skin": "skin cancer", "breast": "breast cancer", "lung": "lung cancer",
            "prostate": "prostate cancer", "bowel": "colorectal cancer",
            "colon": "colorectal cancer", "colorectal": "colorectal cancer",
            "pancreatic": "pancreatic cancer", "kidney": "kidney cancer",
            "ovarian": "ovarian cancer",
        }
        if q.strip() in short:
            requested = [short[q.strip()]]
    if requested:
        nonmelanoma = bool(re.search(r"\bnon[ -]?melanoma\b", q))
        result = []
        for key in requested:
            if key == "skin cancer":
                if nonmelanoma and matches("melanoma", evidence) and not any(
                    matches(k, evidence) for k in _SKIN_SUBTYPES if k != "melanoma"
                ):
                    continue
                if matches(key, evidence) or any(matches(k, evidence) for k in _SKIN_SUBTYPES):
                    # Melanoma arising in the eye or mucosa is not skin cancer.
                    if not matches(key, evidence) and not any(
                        matches(k, evidence) for k in _SKIN_SUBTYPES if k != "melanoma"
                    ) and re.search(r"\b(?:uveal|ocular|conjunctival|mucosal|choroidal)\b", evidence):
                        continue
                    result.append(key)
            elif key == "brain cancer" and any(matches(k, evidence) for k in ("brain cancer", "glioblastoma", "glioma", "astrocytoma")):
                result.append(key)
            elif matches(key, evidence):
                result.append(key)
        return result
    # Unrecognised searches must match all meaningful keywords in the title
    # or the registered condition, rather than just the word "cancer".
    tokens = [t for t in re.findall(r"[a-z0-9]+", q)
              if len(t) >= 2 and t not in _GENERAL_QUERY_WORDS]
    if tokens:
        return tokens if all(re.search(r"\b" + re.escape(t) + r"\b", evidence) for t in tokens) else []
    # Permit explicitly general cancer searches and specific research topics
    # only when the actual title or condition supports the query.
    generic = bool(re.search(r"\b(?:cancers?|carcinomas?|malignanc(?:y|ies)|neoplasms?|tumou?rs?)\b", evidence))
    generic = generic or any(matches(k, evidence) for k in _DISEASE_PATTERNS)
    topics = [t for t in re.findall(r"[a-z]+", q) if t in {
        "immunotherapy", "chemotherapy", "radiotherapy", "surgery", "survival",
        "diagnosis", "screening", "prevention"
    }]
    return ["cancer"] if generic and all(re.search(r"\b" + t + r"\b", evidence) for t in topics) else []


def _clean_year(raw_year: object) -> Optional[int]:
    if raw_year is None:
        return None
    m = re.search(r"\b(19\d{2}|20\d{2})\b", str(raw_year))
    if not m:
        return None
    yr = int(m.group(1))
    return yr if 1980 <= yr <= CURRENT_YEAR else None


def _is_relevant_and_valid_year(title: str, abstract: str, yr: Optional[int], kws: List[str], diag: str = "") -> bool:
    if yr is None or yr > CURRENT_YEAR:
        return False
    hay = f"{title} {abstract}".lower()
    return bool(_disease_matches(diag, title)) or (True if not kws else any(k in hay for k in kws))


def _inclusion_only_text(elig_txt: str) -> str:
    if not elig_txt:
        return ""
    parts = re.split(r"\bexclusion\s+criteria\b\s*:?", elig_txt, maxsplit=1, flags=re.I)
    return parts[0]


def _detect_unrequested_rare_subtypes(title: str, inclusion_text: str, clean_diag: str) -> List[str]:
    q_low = clean_diag.lower()
    t_low = f"{title} {inclusion_text}".lower()
    return [
        s for s in sorted(RARE_SUBTYPES)
        if s not in q_low and re.search(rf"\b{re.escape(s)}\b", t_low)
    ]


def _extract_eligibility_caveat(title: str, cond_text: str, brief: str, elig_txt: str) -> str:
    inc_txt = _inclusion_only_text(elig_txt)
    positive_scope = f"{title} {cond_text} {brief} {inc_txt}".lower()
    title_cond = f"{title} {cond_text}".lower()
    notes: List[str] = []
    if "braf" in positive_scope and "nras" in positive_scope:
        notes.append("May only apply if you have a BRAF or NRAS mutation")
    elif "braf" in positive_scope:
        notes.append("May only apply if you have a BRAF mutation")
    elif "nras" in positive_scope:
        notes.append("May only apply if you have an NRAS mutation")
    if "resectable stage iii" in title_cond or "stage iii" in title_cond:
        notes.append("Focuses on Stage III disease")
    elif "stage iv" in title_cond or "metastatic" in title_cond:
        notes.append("Focuses on advanced / metastatic disease")
    if re.search(r"\b(uveal|ocular)\b", title_cond):
        notes.append("Specifically enrols eye (uveal/ocular) melanoma")
    elif re.search(r"\bmucosal\b", title_cond):
        notes.append("Specifically enrols mucosal melanoma")
    return " · ".join(notes[:2])


def _build_trial_questions(
    title: str, caveat: str, early_lbl: str, is_au: bool, au_locs: str, phases: str
) -> List[str]:
    low = f"{title} {caveat}".lower()
    qs: List[str] = []
    if "braf" in low or "nras" in low:
        qs.append("Has my tumour been tested for BRAF or NRAS gene changes to see if I could qualify?")
    if "stage iii" in low:
        qs.append("What is my confirmed stage, and does this Stage III trial match my situation?")
    elif "advanced" in low or "metastatic" in low:
        qs.append("Is this study aimed at my stage, or is it only for more advanced disease?")
    if "neoadjuvant" in low or "resectable" in low:
        qs.append("Would this study happen before surgery, and how does it compare with standard surgery first?")
    if early_lbl or "PHASE1" in (phases or "").upper():
        qs.append("Because this is an early-phase study, what are the main known side effects and extra clinic visits?")
    if is_au and au_locs:
        qs.append(
            f"Could I be referred to one of the Australian sites ({au_locs.replace('Australia: ', '')}), or are telehealth visits possible?"
        )
    elif not is_au:
        qs.append("This trial currently lists overseas sites only—is there a similar study open in Australia?")
    qs.append("How does this study compare with standard Australian treatment guidelines for my diagnosis?")
    return qs[:4]


def _classify_paper_type(title: str, abstract: str, pub_types: Optional[List[str]] = None) -> str:
    pt_joined = " ".join(pub_types or []).lower()
    t_low = (title or "").lower()
    a_low = (abstract or "")[:700].lower()
    comb = f"{pt_joined} {t_low}"
    if re.search(
        r"\b(practice\s+guideline|clinical\s+practice\s+guideline|guidelines?|consensus\s+statement|asco\s+guideline|esmo\s+clinical\s+practice|nccn)\b",
        comb,
    ):
        return "Guideline"
    if re.search(r"\b(meta-analysis|meta\s+analysis|pooled\s+analysis|systematic\s+review)\b", comb):
        return "Systematic Review"
    if re.search(r"\b(review|seminar|state\s+of\s+the\s+art|overview)\b", comb):
        return "Review"
    if re.search(r"\b(randomized\s+controlled\s+trial|clinical\s+trial|phase\s+[i1234]|double-blind|placebo-controlled)\b", comb):
        return "Clinical Trial"
    if re.search(r"\b(case\s+report|case\s+series)\b", comb):
        return "Case Report"
    if re.search(
        r"\b(proteome\s+atlas|cellular\s+hierarchy|single-cell|transcriptom|sc-rna|scrna|mouse\s+model|xenograft|in\s+vitro|cell\s+line|organoid|epigenetic\s+landscape|spatial\s+transcriptomics|molecular\s+atlas)\b",
        f"{t_low} {a_low}",
    ):
        return "Basic science"
    if re.search(
        r"\b(cohort\s+study|prospective\s+cohort|retrospective\s+cohort|observational\s+study|registry\s+study|population-based)\b",
        f"{pt_joined} {t_low} {a_low}",
    ):
        return "Cohort"
    return "Unclassified"


def _guideline_series_key(title: str) -> Optional[str]:
    t = re.sub(r"\b(19|20)\d{2}\b", "", (title or "").lower())
    t = re.sub(r"\b(update|updated|guideline|guidelines|clinical|practice|american|society|of|oncology)\b", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    if "systemic therapy" in t and "melanoma" in t:
        return "asco_systemic_therapy_melanoma"
    return t[:50] if len(t) >= 12 else None


def _clean_summary_text(source_text: str, max_len: int = 320) -> Tuple[str, str]:
    cleaned = re.sub(r"\s+", " ", (source_text or "")).strip()
    if not cleaned or len(cleaned) < 35:
        return "", ""
    cleaned = re.sub(r"^(background|purpose|objective|objectives|introduction|summary)\s*:\s*", "", cleaned, flags=re.I)
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    chosen: List[str] = []
    total = 0
    for s in sentences:
        sc = s.strip()
        if not sc:
            continue
        if total + len(sc) > max_len and chosen:
            break
        chosen.append(sc)
        total += len(sc) + 1
        if len(chosen) >= 2:
            break
    short_out = " ".join(chosen).strip()
    if len(short_out) > max_len:
        cut = short_out[:max_len].rsplit(" ", 1)[0].rstrip(",;:")
        short_out = cut + "."
    full_out = cleaned if len(cleaned) > len(short_out) + 20 else ""
    return short_out, full_out


def _match_explanation(title: str, abstract: str, kws: List[str], extra_tags: List[str]) -> str:
    hay = f"{title} {abstract}".lower()
    matched = [k for k in kws if k in hay]
    for topic in ["treatment", "surgery", "immunotherapy", "targeted", "survival", "diagnosis", "guideline"]:
        if topic in hay and topic not in matched:
            matched.append(topic)
        if len(matched) >= 3:
            break
    base = f"Matches: {', '.join(matched[:3])}" if matched else "Matches: general query"
    return " · ".join([base] + extra_tags) if extra_tags else base


def _infer_trial_stage(text: str) -> str:
    low = (text or "").lower()
    e = bool(re.search(r"\b(stage\s*(0|i|1|ii|2)\b|early[\s-]stage|localized|resectable|neoadjuvant|adjuvant|in\s+situ)\b", low))
    a = bool(re.search(r"\b(stage\s*(iii|3|iv|4)\b|advanced|metastatic|unresectable|recurrent)\b", low))
    if e and not a:
        return "early_localized"
    if a and not e:
        return "advanced_stage_iii_iv"
    return "mixed_stages" if (e and a) else "unspecified"


def _extract_trial_locations(proto: dict) -> Tuple[List[str], str, str]:
    locs = proto.get("contactsLocationsModule", {}).get("locations", [])
    rec_c, all_c, au_p, seen = [], [], [], set()
    for loc in locs:
        c = (loc.get("country") or "").strip()
        city = (loc.get("city") or "").strip()
        fac = (loc.get("facility") or "").strip()
        st = (loc.get("status") or "").upper()
        if c:
            if c not in all_c:
                all_c.append(c)
            if st in {"RECRUITING", "NOT_YET_RECRUITING"} and c not in rec_c:
                rec_c.append(c)
            if c.lower() == "australia":
                lbl = f"{city} ({fac})" if (city and fac) else (city or fac or "Australia")
                if lbl.lower() not in seen:
                    seen.add(lbl.lower())
                    au_p.append(lbl)
    chosen = rec_c or all_c
    if not chosen:
        return [], "Location pending", ""
    if "Australia" in chosen:
        chosen = ["Australia"] + [x for x in chosen if x != "Australia"]
    au_sum = ""
    if au_p:
        au_sum = f"Australia: {', '.join(au_p[:3])}" + (f" +{len(au_p)-3} more" if len(au_p) > 3 else "")
    disp = ", ".join(chosen) if len(chosen) <= 3 else f"{', '.join(chosen[:2])} +{len(chosen)-2} more"
    return chosen, disp, au_sum


@dataclass
class RawRecord:
    title: str
    url: str
    source_name: str
    category: str
    year_or_status: str
    abstract: str = ""
    full_text_url: str = ""
    doi: str = ""
    phases: str = ""
    early_phase_label: str = ""
    eligibility_caveat: str = ""
    au_locations_summary: str = ""
    trial_type: str = ""
    recruiting_status: str = ""
    countries: Optional[List[str]] = None
    stage_group: str = "unspecified"
    paper_type: str = ""
    pub_year: Optional[int] = None
    journal_name: str = ""
    last_updated: str = ""
    inclusion_text: str = ""
    condition_text: str = ""


@dataclass
class ScoredRecord:
    title: str
    url: str
    source_name: str
    category: str
    year_or_status: str
    score: int
    research_score: int
    score_reason: str
    plain_english: str
    full_summary: str = ""
    summary_label: str = ""
    abstract: str = ""
    full_text_url: str = ""
    doi: str = ""
    phases: str = ""
    early_phase_label: str = ""
    eligibility_caveat: str = ""
    au_locations_summary: str = ""
    trial_type: str = ""
    recruiting_status: str = ""
    countries: Optional[List[str]] = None
    is_australian: bool = False
    stage_group: str = "unspecified"
    paper_type: str = ""
    pub_year: Optional[int] = None
    journal_name: str = ""
    superseded: bool = False
    superseded_note: str = ""
    last_updated: str = ""
    questions_to_ask: Optional[List[str]] = None


def _parse_ctgov_study(st: dict) -> Optional[RawRecord]:
    proto = st.get("protocolSection", {})
    ident, status_mod, design = (
        proto.get("identificationModule", {}),
        proto.get("statusModule", {}),
        proto.get("designModule", {}),
    )
    desc, cond_mod, elig_mod = (
        proto.get("descriptionModule", {}),
        proto.get("conditionsModule", {}),
        proto.get("eligibilityModule", {}),
    )
    nct = ident.get("nctId", "")
    title = ident.get("briefTitle") or ident.get("officialTitle") or nct
    if not title:
        return None
    status_label = status_mod.get("overallStatus", "RECRUITING").replace("_", " ").title()
    trial_type = "Observational" if "OBSERVATIONAL" in (design.get("studyType") or "").upper() else "Treatment"
    raw_phases = [p for p in design.get("phases", []) if p and p != "NA"]
    phases = ", ".join(raw_phases)
    early_lbl = (
        "Early-phase trial (first tests in people)"
        if any("PHASE1" in p.upper() or "EARLY_PHASE1" in p.upper() for p in raw_phases)
        else ""
    )
    countries, c_disp, au_locs = _extract_trial_locations(proto)
    last_upd = (
        (status_mod.get("lastUpdatePostDateStruct") or {}).get("date")
        or status_mod.get("lastUpdateSubmitDate")
        or TODAY_STR
    )
    url = f"https://clinicaltrials.gov/study/{nct}" if nct else ""
    brief = (desc.get("briefSummary") or "").strip()
    detailed = (desc.get("detailedDescription") or "").strip()
    elig_txt = (elig_mod.get("eligibilityCriteria") or "").strip()
    cond_text = " ".join(cond_mod.get("conditions") or [])
    caveat = _extract_eligibility_caveat(title, cond_text, brief, elig_txt)
    meta = [p for p in (trial_type, status_label, phases, c_disp) if p]
    return RawRecord(
        title=title,
        url=url,
        source_name="ClinicalTrials.gov",
        category="trial",
        year_or_status=" · ".join(meta),
        abstract=brief if not detailed else f"{brief}\n\n{detailed}",
        full_text_url=url,
        phases=phases,
        early_phase_label=early_lbl,
        eligibility_caveat=caveat,
        au_locations_summary=au_locs,
        trial_type=trial_type,
        recruiting_status=status_label,
        countries=countries,
        stage_group=_infer_trial_stage(f"{title} {cond_text} {brief}"),
        last_updated=last_upd,
        inclusion_text=f"{cond_text} {_inclusion_only_text(elig_txt)}",
        condition_text=cond_text,
    )


def _fetch_trials_ctgov(cond: str, limit: int, au_only: bool = False) -> List[RawRecord]:
    out: List[RawRecord] = []
    try:
        params: Dict[str, Any] = {
            "query.cond": cond,
            "filter.overallStatus": "RECRUITING,NOT_YET_RECRUITING",
            "pageSize": max(limit, 8),
        }
        if au_only:
            params["query.locn"] = "Australia"
        r = requests.get("https://clinicaltrials.gov/api/v2/studies", params=params, headers=HEADERS, timeout=6)
        r.raise_for_status()
        for st in r.json().get("studies", []):
            rec = _parse_ctgov_study(st)
            if rec:
                if au_only:
                    if not rec.countries or "Australia" not in rec.countries:
                        rec.countries = ["Australia"] + (rec.countries or [])
                    if not rec.au_locations_summary:
                        rec.au_locations_summary = "Australia (Australian trial site)"
                out.append(rec)
    except Exception:
        pass
    return out


def _fetch_australian_guidelines(cond: str) -> List[RawRecord]:
    low = cond.lower()
    return [
        RawRecord(
            title=g["title"],
            url=g["url"],
            source_name=g["source_name"],
            category="literature",
            year_or_status=str(g["year"]),
            abstract=g["abstract"],
            full_text_url=g["url"],
            paper_type="Guideline",
            pub_year=int(g["year"]),
            journal_name=g["source_name"],
            last_updated=str(g["year"]),
        )
        for g in TRUSTED_GUIDELINES
        if _disease_matches(low, g["title"])
    ]


def _fetch_europe_pmc(cond: str, limit: int) -> List[RawRecord]:
    out: List[RawRecord] = []
    kws = _extract_keywords(cond)
    try:
        r = requests.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={
                "query": f'TITLE_ABS:"{cond}" AND (SRC:MED OR SRC:PMC)',
                "format": "json",
                "pageSize": max(limit, 8),
                "resultType": "core",
            },
            headers=HEADERS,
            timeout=6,
        )
        r.raise_for_status()
        for it in r.json().get("resultList", {}).get("result", []):
            title = html.unescape((it.get("title") or "").rstrip("."))
            abstract = re.sub(r"<[^>]+>", " ", html.unescape(it.get("abstractText") or "")).strip()
            yr = _clean_year(it.get("pubYear"))
            if not title or not _is_relevant_and_valid_year(title, abstract, yr, kws, cond):
                continue
            pmid, pmcid, doi = it.get("pmid", ""), it.get("pmcid", ""), it.get("doi", "")
            full_url = f"https://europepmc.org/article/PMC/{pmcid.replace('PMC', '')}" if pmcid else ""
            url = full_url or (
                f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else (f"https://doi.org/{doi}" if doi else "")
            )
            jinfo = it.get("journalInfo") or {}
            journal = it.get("journalTitle") or (jinfo.get("journal") or {}).get("title") or "Europe PMC"
            pts = (it.get("pubTypeList") or {}).get("pubType") or []
            if isinstance(pts, str):
                pts = [pts]
            out.append(
                RawRecord(
                    title=title,
                    url=url,
                    source_name="Europe PMC",
                    category="literature",
                    year_or_status=str(yr),
                    abstract=abstract,
                    full_text_url=full_url,
                    doi=doi,
                    paper_type=_classify_paper_type(title, abstract, pts),
                    pub_year=yr,
                    journal_name=journal,
                    last_updated=str(yr),
                )
            )
    except Exception:
        pass
    return out


def _fetch_pubmed(cond: str, limit: int) -> List[RawRecord]:
    out: List[RawRecord] = []
    kws = _extract_keywords(cond)
    try:
        es = requests.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            params={
                "db": "pubmed",
                "term": f'"{cond}"[Title/Abstract]',
                "retmode": "json",
                "retmax": max(limit, 8),
                "sort": "relevance",
            },
            headers=HEADERS,
            timeout=6,
        )
        es.raise_for_status()
        ids = es.json().get("esearchresult", {}).get("idlist", [])
        if not ids:
            return out
        ef = requests.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
            params={"db": "pubmed", "id": ",".join(ids), "retmode": "xml"},
            headers=HEADERS,
            timeout=6,
        )
        ef.raise_for_status()
        root = ET.fromstring(ef.text)
        for art in root.findall(".//PubmedArticle"):
            pmid = (art.findtext(".//MedlineCitation/PMID") or "").strip()
            t_el = art.find(".//ArticleTitle")
            title = "".join(t_el.itertext()).strip().rstrip(".") if t_el is not None else ""
            yr = _clean_year(
                art.findtext(".//Journal/JournalIssue/PubDate/Year")
                or art.findtext(".//Journal/JournalIssue/PubDate/MedlineDate")
                or ""
            )
            abs_p = [
                f"{ab.attrib['Label']}: {''.join(ab.itertext()).strip()}"
                if ab.attrib.get("Label")
                else "".join(ab.itertext()).strip()
                for ab in art.findall(".//Abstract/AbstractText")
                if "".join(ab.itertext()).strip()
            ]
            abstract = "\n\n".join(abs_p)
            if not title or not _is_relevant_and_valid_year(title, abstract, yr, kws, cond):
                continue
            pts = [
                (p.text or "").strip()
                for p in art.findall(".//PublicationTypeList/PublicationType")
                if (p.text or "").strip()
            ]
            journal = (art.findtext(".//Journal/ISOAbbreviation") or art.findtext(".//Journal/Title") or "PubMed").strip()
            out.append(
                RawRecord(
                    title=title,
                    url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    source_name="PubMed",
                    category="literature",
                    year_or_status=str(yr),
                    abstract=abstract,
                    paper_type=_classify_paper_type(title, abstract, pts),
                    pub_year=yr,
                    journal_name=journal,
                    last_updated=str(yr),
                )
            )
    except Exception:
        pass
    return out


def _decode_openalex_abstract(inv: Optional[Dict[str, List[int]]]) -> str:
    if not inv or not isinstance(inv, dict):
        return ""
    pos_words: List[Tuple[int, str]] = []
    for word, positions in inv.items():
        for p in positions:
            pos_words.append((p, word))
    pos_words.sort(key=lambda x: x[0])
    return " ".join(w for _, w in pos_words[:120])


def _fetch_openalex(cond: str, limit: int) -> List[RawRecord]:
    out: List[RawRecord] = []
    kws = _extract_keywords(cond)
    try:
        r = requests.get(
            "https://api.openalex.org/works",
            params={"search": cond, "filter": f"type:article,publication_year:2018-{CURRENT_YEAR}", "per-page": max(limit, 8)},
            headers=HEADERS,
            timeout=6,
        )
        r.raise_for_status()
        for w in r.json().get("results", []):
            title = html.unescape(w.get("display_name") or "")
            yr = _clean_year(w.get("publication_year"))
            abstract = _decode_openalex_abstract(w.get("abstract_inverted_index"))
            if not title or not _is_relevant_and_valid_year(title, abstract, yr, kws, cond):
                continue
            oa_url = (w.get("open_access") or {}).get("oa_url") or ""
            doi_raw = w.get("doi") or ""
            venue = ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or "OpenAlex"
            out.append(
                RawRecord(
                    title=title,
                    url=oa_url or doi_raw or w.get("id", ""),
                    source_name="OpenAlex",
                    category="literature",
                    year_or_status=str(yr),
                    abstract=abstract,
                    full_text_url=oa_url,
                    doi=doi_raw.replace("https://doi.org/", ""),
                    paper_type=_classify_paper_type(title, abstract, []),
                    pub_year=yr,
                    journal_name=venue,
                    last_updated=str(yr),
                )
            )
    except Exception:
        pass
    return out


def fetch_all(diag: str, trial_limit: int = 10, lit_limit: int = 15) -> List[RawRecord]:
    clean_diag = normalize_diagnosis(diag)
    records: List[RawRecord] = _fetch_australian_guidelines(clean_diag)
    ex = ThreadPoolExecutor(max_workers=5)
    try:
        futs = [
            ex.submit(_fetch_trials_ctgov, clean_diag, trial_limit, True),
            ex.submit(_fetch_trials_ctgov, clean_diag, trial_limit, False),
            ex.submit(_fetch_europe_pmc, clean_diag, lit_limit),
            ex.submit(_fetch_pubmed, clean_diag, lit_limit),
            ex.submit(_fetch_openalex, clean_diag, lit_limit),
        ]
        for fut in as_completed(futs, timeout=8):
            try:
                records.extend(fut.result(timeout=1))
            except Exception:
                pass
    except Exception:
        pass
    finally:
        ex.shutdown(wait=False)
    return records


def score_and_group(records: List[RawRecord], diag: str) -> Dict[str, List[ScoredRecord]]:
    clean_diag = normalize_diagnosis(diag)
    kws = _extract_keywords(clean_diag)
    trials, guidelines, literature = [], [], []
    seen: Set[str] = set()
    for rec in records:
        disease_matches = _disease_matches(clean_diag, rec.title, rec.condition_text if rec.category == "trial" else "")
        if not disease_matches:
            continue
        nt = re.sub(r"[^a-z0-9]", "", rec.title.lower())[:85]
        if not nt or nt in seen:
            continue
        seen.add(nt)
        t_low, a_low = rec.title.lower(), (rec.abstract or "").lower()
        kh = sum(1 for k in kws if k in t_low)
        ah = sum(1 for k in kws if k in a_low)
        unreq_rare = _detect_unrequested_rare_subtypes(rec.title, rec.inclusion_text or rec.abstract, clean_diag)
        if rec.category == "trial":
            cs = rec.countries or []
            is_au = any(c.lower() == "australia" for c in cs)
            is_rec = rec.recruiting_status.lower() == "recruiting"
            is_trt = rec.trial_type.lower() == "treatment"
            sc = (
                62.0
                + (16.0 if is_au else 0.0)
                + (8.0 if is_rec else 2.0)
                + (5.0 if is_trt else 0.0)
                + min(kh * 4.0 + ah * 1.5, 8.0)
                - (22.0 if unreq_rare else 0.0)
            )
            tags = ([f"rare subtype ({unreq_rare[0]})"] if unreq_rare else []) + (
                ["Australian site"] if is_au else []
            )
            isc = int(round(max(35.0, min(sc, 99.0))))
            short_s, full_s = _clean_summary_text(rec.abstract, 320)
            qs = _build_trial_questions(
                rec.title, rec.eligibility_caveat, rec.early_phase_label, is_au, rec.au_locations_summary, rec.phases
            )
            trials.append(
                ScoredRecord(
                    title=rec.title,
                    url=rec.url,
                    source_name=rec.source_name,
                    category="trial",
                    year_or_status=rec.year_or_status,
                    score=isc,
                    research_score=isc,
                    score_reason=" · ".join(["Matches: " + ", ".join(disease_matches)] + tags),
                    plain_english=short_s,
                    full_summary=full_s,
                    summary_label="Summary (from trial protocol)" if short_s else "",
                    abstract=rec.abstract,
                    full_text_url=rec.full_text_url,
                    phases=rec.phases,
                    early_phase_label=rec.early_phase_label,
                    eligibility_caveat=rec.eligibility_caveat,
                    au_locations_summary=rec.au_locations_summary,
                    trial_type=rec.trial_type or "Treatment",
                    recruiting_status=rec.recruiting_status or "Recruiting",
                    countries=cs,
                    is_australian=is_au,
                    stage_group=rec.stage_group,
                    last_updated=rec.last_updated or TODAY_STR,
                    questions_to_ask=qs,
                )
            )
        else:
            pt = rec.paper_type or _classify_paper_type(rec.title, rec.abstract)
            is_guide = pt in {"Guideline", "Systematic Review", "Review"}
            yr = rec.pub_year or _clean_year(rec.year_or_status) or 2020
            pat_base = {
                "Guideline": 84.0,
                "Systematic Review": 80.0,
                "Review": 77.0,
                "Clinical Trial": 76.0,
                "Cohort": 71.0,
                "Unclassified": 68.0,
                "Case Report": 60.0,
                "Basic science": 52.0,
            }.get(pt, 68.0)
            res_base = {
                "Basic science": 82.0,
                "Clinical Trial": 79.0,
                "Systematic Review": 78.0,
                "Guideline": 76.0,
                "Cohort": 74.0,
                "Review": 73.0,
                "Unclassified": 68.0,
                "Case Report": 60.0,
            }.get(pt, 68.0)
            au_boost = (
                8.0
                if (
                    "cancer council" in rec.source_name.lower()
                    or "eviq" in rec.source_name.lower()
                    or "cancer australia" in rec.source_name.lower()
                )
                else 0.0
            )
            rec_boost = (
                max(0.0, min((yr - 2018) * 1.0, 6.0))
                + min(kh * 3.0 + ah * 1.0, 6.0)
                - (24.0 if unreq_rare else 0.0)
            )
            p_sc = int(round(max(30.0, min(pat_base + au_boost + rec_boost, 98.0))))
            r_sc = int(round(max(30.0, min(res_base + au_boost + rec_boost, 98.0))))
            tags = [f"down-ranked ({unreq_rare[0]})"] if unreq_rare else []
            short_s, full_s = _clean_summary_text(rec.abstract, 320)
            sr = ScoredRecord(
                title=rec.title,
                url=rec.url,
                source_name=rec.source_name,
                category="guideline" if is_guide else "literature",
                year_or_status=str(yr),
                score=p_sc,
                research_score=r_sc,
                score_reason=" · ".join(["Matches: " + ", ".join(disease_matches)] + tags),
                plain_english=short_s,
                full_summary=full_s,
                summary_label="Summary (from abstract)" if short_s else "",
                abstract=rec.abstract,
                full_text_url=rec.full_text_url,
                doi=rec.doi,
                paper_type=pt,
                pub_year=yr,
                journal_name=rec.journal_name or rec.source_name,
                last_updated=str(yr),
            )
            (guidelines if is_guide else literature).append(sr)
    trials.sort(key=lambda x: (not x.is_australian, -x.score, x.title))
    guidelines.sort(key=lambda x: (-(x.pub_year or 0), -x.score, x.title))
    newest: Dict[str, int] = {}
    for g in guidelines:
        sk = _guideline_series_key(g.title)
        gy = g.pub_year or 0
        if sk and gy:
            if sk not in newest:
                newest[sk] = gy
            elif gy < newest[sk]:
                g.superseded = True
                g.superseded_note = f"Superseded (newer {newest[sk]} edition available)"
                g.score = max(30, g.score - 14)
                g.score_reason = f"{g.score_reason} · superseded"
    guidelines.sort(key=lambda x: (x.superseded, -(x.pub_year or 0), -x.score, x.title))
    literature.sort(key=lambda x: (-x.score, -(x.pub_year or 0), x.title))
    return {
        "Active Clinical Trials": trials,
        "Clinical Practice Guidelines & Reviews": guidelines,
        "Peer-Reviewed Literature": literature,
    }