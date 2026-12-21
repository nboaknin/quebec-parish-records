#!/usr/bin/env python3
"""Reusable, resumable CLI pipeline for BAnQ Quebec parish register digitization.

Supports any BAnQ civil-register parish notice tree or unit list:
  1. Polite, Radware-safe BAnQ notice metadata fetcher (checkpointed to units_manifest.json)
  2. Concurrent, Radware-free IIIF image downloader with ~2400px API resizing & local cache
  3. Modular, crash-safe extraction backends (gemini-flash, gemini-flash-lite, claude-opus,
     claude-sonnet; extensible for future ollama / gemini-batch backends)
  4. Optional Pass-2 Claude QA verification with smart Opus/Sonnet budget guard
  5. Split-act merging and clean CSV export matching the quebec-parish-records multiyear schema

Example (paths are relative to your own working folder; see tools/README.md):
  python3 tools/banq_digitize.py fetch \
    --notice-tree work/nicolet_tree.json \
    --cote 04T,CE401,S13 \
    --years 1800-1820 \
    --out work/nicolet_1800_1820
"""
import argparse
import base64
import csv
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from PIL import Image

# ---------------------------------------------------------------------------
# Constants, Known Parishes & Pricing (USD per 1M tokens)
# ---------------------------------------------------------------------------

KNOWN_PARISHES = {
    "04T,CE401,S13": {
        "parish": "Saint-Jean-Baptiste-de-Nicolet",
        "slug": "nicolet",
        "base_notice_id": 4425367,
    },
    "04T,CE403,S8": {
        "parish": "Saint-Frédéric-de-Drummondville",
        "slug": "drummondville",
        "base_notice_id": 4432482,
    },
}

# Backend registry: name -> (provider, model_id, extra_config, (in_usd_per_1m, out_usd_per_1m))
# Add future backends (e.g. "ollama", "gemini-batch") here and implement a runner function.
BACKENDS = {
    "gemini-flash": (
        "gemini",
        "gemini-3.8-flash",
        {"thinkingConfig": {"thinkingLevel": "low"}},
        (0.75, 3.75),  # ai.google.dev Dec 2026 pricing (doubles Jan 1, 2027)
    ),
    "gemini-flash-lite": (
        "gemini",
        "gemini-3.5-flash-lite",
        {"thinkingConfig": {"thinkingLevel": "minimal"}},
        (0.30, 2.50),
    ),
    "claude-opus": (
        "anthropic",
        "claude-opus-5-5",
        {"effort": "low"},
        (4.00, 20.00),
    ),
    "claude-sonnet": (
        "anthropic",
        "claude-sonnet-5-5",
        {"effort": "low"},
        (2.00, 10.00),
    ),
}

CSV_FIELDS = [
    "record_id", "parish", "cote", "year_label", "act_number", "act_type",
    "event_date_iso", "event_date_raw", "birth_or_death_date_iso", "birth_or_death_date_raw",
    "subject_given_names", "subject_surname", "subject_sex", "subject_age",
    "subject_occupation", "subject_residence", "legitimacy",
    "father_given_names", "father_surname", "father_occupation", "father_deceased",
    "mother_given_names", "mother_maiden_surname", "mother_deceased",
    "spouse_given_names", "spouse_surname", "spouse_father_name", "spouse_mother_name",
    "spouse_residence", "spouse_age",
    "witnesses_or_godparents", "officiating_priest", "margin_notes", "signed_by",
    "raw_excerpt", "confidence", "uncertain_words", "transcribed_by_model",
    "source_page_nums", "source_image_filenames", "source_notice_id",
    "source_page_url", "source_image_url",
]

PAGES_INDEX_FIELDS = [
    "page_num", "year_label", "page_in_year", "total_pages_in_year",
    "notice_id", "ref_item", "image_filename", "bitstream_id",
    "page_type", "folio_header", "n_acts_on_page", "transcribed_by_model",
    "page_notes", "source_page_url", "source_image_url",
]

COST_LOCK = threading.Lock()

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SCHEMA_BLOCK = """{
  "page_type": "acts" | "opening_certification_and_acts" | "closing_certification" | "index" | "cover" | "title_page" | "blank" | "other",
  "folio_header": "<handwritten folio/page header if visible, else ''>",
  "page_notes": "<brief note on legibility, ink fade, bleed-through, damage, or certification text>",
  "acts": [
    {
      "act_number": "<margin number if present, e.g. 'B. 1', 'M. 2', 'S. 3', else ''>",
      "act_type": "baptism" | "marriage" | "burial" | "continuation" | "certification" | "index" | "cover" | "title_page" | "blank" | "other",
      "continues_from_prev_page": false,
      "continues_next_page": false,
      "event_date_iso": "YYYY-MM-DD or '' (date of baptism, marriage, or burial)",
      "event_date_raw": "<exact French date wording as written>",
      "birth_or_death_date_iso": "YYYY-MM-DD or '' (birth date for baptism, death date for burial; compute from 'né ce jour'/'la veille'/'l'avant-veille'/'décédé hier', etc.)",
      "birth_or_death_date_raw": "<exact French birth/death date wording if stated>",
      "subject_given_names": "<child (baptism), deceased (burial), or groom (marriage)>",
      "subject_surname": "<surname of child/deceased/groom, preserving 'dit' names e.g. 'Lupien dit Baron'>",
      "subject_sex": "M" | "F" | "unknown",
      "subject_age": "<age/status as written, e.g. '65 ans', '3 mois', 'majeur', 'mineure', else ''>",
      "subject_occupation": "<occupation of deceased or groom if stated, else ''>",
      "subject_residence": "<parish/place of residence as written>",
      "legitimacy": "legitimate" | "illegitimate" | "foundling" | "unknown" | "",
      "father_given_names": "<father of child/deceased/groom; '' if unknown/not stated>",
      "father_surname": "<father's surname; '' if unknown/not stated>",
      "father_occupation": "<father's occupation as written>",
      "father_deceased": false,
      "mother_given_names": "<mother of child/deceased/groom; '' if unknown/not stated>",
      "mother_maiden_surname": "<mother's maiden surname preserving 'dit' names>",
      "mother_deceased": false,
      "spouse_given_names": "<bride (marriage) OR surviving/deceased spouse (burial); '' for baptism>",
      "spouse_surname": "<bride's maiden surname (marriage) OR spouse's surname (burial)>",
      "spouse_father_name": "<bride's father full name (marriage), note 'feu' if deceased>",
      "spouse_mother_name": "<bride's mother full name (marriage), note 'feue' if deceased>",
      "spouse_residence": "<bride's parish/residence (marriage) if stated>",
      "spouse_age": "<bride's age/status (marriage) e.g. 'mineure', '21 ans'>",
      "witnesses_or_godparents": "<semicolon-separated names with roles, e.g. 'Parrain: ...; Marraine: ...' or 'Témoins: ...'>",
      "officiating_priest": "<officiating priest name/signature as written>",
      "margin_notes": "<exact text of any margin heading or note>",
      "signed_by": "<names of people who signed, if noted>",
      "raw_excerpt": "<brief verbatim French excerpt of key identifying lines (<=250 chars)>",
      "confidence": "high" | "medium" | "low",
      "uncertain_words": ["<list of uncertain words/names, empty array if confident>"]
    }
  ]
}"""

PRIMARY_PROMPT = """You are transcribing ONE page of a historical Catholic parish register (état civil — Baptêmes, Mariages, Sépultures) from {parish} (Québec, Canada), BAnQ cote {cote}, register year {year_label} (page {page_in_year} of {total_pages_in_year} in this year).
{century_hint}

Return ONLY a valid JSON object (no markdown fences, no commentary) with this exact structure:
{schema}

Important rules:
1. Transcribe EVERY act on this page in reading order (left page top-to-bottom, then right page top-to-bottom if a two-page spread).
2. If an act starts at the bottom of the previous page and finishes at the top of this page, set act_type="continuation" and continues_from_prev_page=true, capturing all details visible on this page.
3. If an act starts on this page and continues onto the next page, set continues_next_page=true.
4. Preserve historical French spelling and "dit" names carefully. Never guess or invent names; mark genuinely illegible words with "(?)" and list them in uncertain_words.
5. For blank, cover, or title pages, return acts: [] with appropriate page_type and page_notes.
6. For certifications ("Ce présent registre contenant ... feuillets ..."), include one act with act_type="certification" and summarize in raw_excerpt/page_notes.
"""

QA_PROMPT = """You are performing a careful paleographic QA verification on ONE page of a historical Catholic parish register (état civil — Baptêmes, Mariages, Sépultures) from {parish} (Québec, Canada), BAnQ cote {cote}, register year {year_label} (page {page_in_year} of {total_pages_in_year} in this year).
{century_hint}

Below is a draft JSON transcription produced by a fast model (Gemini Flash). Fast models frequently misread 18th-century French cursive surnames, dit-names, parent names, dates, or occasionally skip/merge short acts.

Compare the draft JSON carefully against the original manuscript scan attached:
1. Verify EVERY act on the page in reading order (check margins and both left/right pages if a two-page spread). Add any missed acts and remove any hallucinated ones.
2. Re-read EVERY surname, dit-name, given name, father/mother name, spouse name, godparent/witness, officiating priest, and date directly from the manuscript image. Correct every misreading!
3. Pay special attention to common Quebec/Nicolet 18th-century surnames and cursive letterforms (e.g., s/f, u/n, r/v, L/S, C/G, B/P, D/O, dit-names, abbreviated given names like J. Bte, M., F., Ch.).
4. Check continues_from_prev_page and continues_next_page flags carefully so split acts merge cleanly.
5. Preserve historical French spelling as written; mark genuinely illegible words with "(?)" and list them in uncertain_words.

Return ONLY the final corrected valid JSON object (no markdown fences, no commentary) using this exact structure:
{schema}

DRAFT TRANSCRIPTION TO VERIFY AND CORRECT:
{draft_json}
"""


def century_hint(year_label: str) -> str:
    m = re.search(r"\d{4}", str(year_label))
    y = int(m.group(0)) if m else 1800
    if y < 1800:
        return (
            "The handwriting is 18th-century French cursive (often faded, abbreviated, "
            "with old spellings such as 'ou' for 'u' and long 's'). Read every surname, "
            "dit-name, parent name, and date very carefully."
        )
    return (
        "The handwriting is 19th-century French (Québec) cursive, often a two-page spread; "
        "surnames are usually written in the margin."
    )


# ---------------------------------------------------------------------------
# Helpers: Tree Parsing, Cost Logging, JSON Extraction
# ---------------------------------------------------------------------------

def parse_years_arg(years_str: str):
    m = re.match(r"^\s*(\d{4})\s*[-–]\s*(\d{4})\s*$", years_str)
    if m:
        return int(m.group(1)), int(m.group(2))
    m2 = re.match(r"^\s*(\d{4})\s*$", years_str)
    if m2:
        y = int(m2.group(1))
        return y, y
    raise ValueError(f"Invalid --years value: {years_str!r} (expected YYYY-YYYY or YYYY)")


def parse_notice_tree(path: str):
    """Parse either a raw BAnQ notice_treeview JSON or a pre-parsed units list JSON.
    Returns a list of dicts with keys: tree_idx, label, part, ref, y0, y1, kind.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, list):
        units = []
        for idx, item in enumerate(data):
            u = dict(item)
            u.setdefault("tree_idx", idx)
            units.append(u)
        return units

    leaves = []

    def walk(nodes, parts):
        for n in nodes:
            des = (n.get("designation") or "").strip()
            if n.get("type") == "f":
                full = " / ".join(parts + [des])
                m = re.search(r"(\d{4})(?:\s*[-–]\s*(\d{4}))?", full)
                y0 = int(m.group(1)) if m else 0
                y1 = int(m.group(2)) if (m and m.group(2)) else y0
                low = full.lower()
                if "index" in low:
                    kind = "index"
                elif "annexe" in low:
                    kind = "annexe"
                else:
                    kind = "register"
                leaves.append({
                    "tree_idx": len(leaves),
                    "label": " / ".join(parts) if parts else des,
                    "part": des if parts else "",
                    "ref": n.get("ref", ""),
                    "y0": y0,
                    "y1": y1,
                    "kind": kind,
                })
            else:
                walk(n.get("fils") or [], parts + [des])

    for r in data.get("root") or []:
        walk(r.get("fils") or [], [])
    return leaves


def extract_json(text: str):
    t = text.strip()
    fence = chr(96) * 3
    if t.startswith(fence):
        t = re.sub(r"^" + fence + r"(?:json)?\s*", "", t)
        t = re.sub(r"\s*" + fence + r"$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i != -1 and j != -1:
        t = t[i:j + 1]
    return json.loads(t)


def log_cost(cost_log_path: str, entry: dict):
    with COST_LOCK:
        rows = []
        if os.path.exists(cost_log_path):
            try:
                with open(cost_log_path, encoding="utf-8") as f:
                    rows = json.load(f)
            except Exception:
                rows = []
        rows.append(entry)
        tmp = cost_log_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=1, ensure_ascii=False)
        os.replace(tmp, cost_log_path)


def sum_logged_cost(cost_log_path: str, pass_name: str = None, provider: str = None) -> float:
    if not os.path.exists(cost_log_path):
        return 0.0
    try:
        with open(cost_log_path, encoding="utf-8") as f:
            rows = json.load(f)
    except Exception:
        return 0.0
    total = 0.0
    for r in rows:
        if pass_name and r.get("pass") != pass_name:
            continue
        if provider and r.get("provider") != provider:
            continue
        total += float(r.get("usd", 0.0))
    return total


# ---------------------------------------------------------------------------
# Step 1: Polite, Radware-Safe BAnQ Notice Fetcher
# ---------------------------------------------------------------------------

def parse_banq_notice_html(html: str, fallback_nid: str = "", fallback_ref: str = "", fallback_label: str = ""):
    m = re.search(
        r'<script type="application/json" data-drupal-selector="drupal-settings-json">(.*?)<\/script>',
        html,
        re.S,
    )
    if not m:
        return None
    d = json.loads(m.group(1))
    bs = d.get("bitstreams_liste") or []
    ref = d.get("notice_ref_item") or fallback_ref
    title = d.get("notice_titre") or ""
    handle = d.get("notice_handle") or ""
    nid = handle.split("/")[-1] if "/" in handle else fallback_nid
    if not nid:
        mc = re.search(r"/patrimoine/details/52327/(\d+)", html)
        if mc:
            nid = mc.group(1)
    notice_url = f"https://numerique.banq.qc.ca/patrimoine/details/52327/{nid}" if nid else ""
    pages = []
    for idx, b in enumerate(bs, 1):
        bid = b.get("id")
        pages.append({
            "year_label": fallback_label,
            "ref_item": ref,
            "notice_id": str(nid),
            "banq_notice_url": notice_url,
            "page_in_year": idx,
            "total_pages_in_year": len(bs),
            "bitstream_id": bid,
            "image_filename": b.get("fichier"),
            "mime_type": b.get("mimeType"),
            "expected_size": b.get("taille"),
            "iiif_url": f"https://img.banq.qc.ca/iiif/2/{bid}/full/full/0/default.jpg",
        })
    return {
        "year_label": fallback_label,
        "ref_item": ref,
        "notice_id": str(nid),
        "banq_notice_url": notice_url,
        "title": title,
        "n_pages": len(bs),
        "pages": pages,
    }


def fetch_html_polite(url: str, cache_path: str, sleep_s: float = 8.5, max_attempts: int = 4):
    if os.path.exists(cache_path):
        s = open(cache_path, encoding="utf-8", errors="ignore").read()
        if "Radware" not in s[:4000] and "drupal-settings-json" in s:
            return s, "cached"

    for attempt in range(1, max_attempts + 1):
        tmp = cache_path + ".part"
        subprocess.run(
            ["curl", "-sSL", "--max-time", "40", "-A", "Mozilla/5.0", "-o", tmp, url],
            check=False,
        )
        s = open(tmp, encoding="utf-8", errors="ignore").read() if os.path.exists(tmp) else ""
        if "Radware" not in s[:4000] and "drupal-settings-json" in s:
            os.replace(tmp, cache_path)
            time.sleep(sleep_s)
            return s, f"fetched(try {attempt})"
        if os.path.exists(tmp):
            os.remove(tmp)
        wait = min(180, int(60 * (1.5 ** (attempt - 1))))
        print(f"    [Radware/retry {attempt}/{max_attempts} on {url}, sleeping {wait}s]", flush=True)
        time.sleep(wait)
    return None, "blocked"


def step_fetch_manifest(args, target_units, parish_name, base_notice_id):
    out_dir = args.out
    notice_dir = os.path.join(out_dir, "notices")
    os.makedirs(notice_dir, exist_ok=True)
    manifest_path = os.path.join(out_dir, "units_manifest.json")

    resolved_by_ref = {}
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding="utf-8") as f:
            prev = json.load(f)
        for u in prev.get("units", []):
            if u.get("status") == "ok" and u.get("ref_item"):
                resolved_by_ref[u["ref_item"]] = u

    print(
        f"\n=== STEP 1: BAnQ Notice Fetch ({len(target_units)} units, "
        f"{len(resolved_by_ref)} already cached in manifest) ===",
        flush=True,
    )

    units_out = []
    blocked_units = []
    nid_offset = 0  # Tracks any shift between tree_idx and sequential BAnQ notice IDs

    def save_checkpoint():
        all_pages = []
        for u in units_out:
            if u.get("status") == "ok":
                for p in u["pages"]:
                    pc = dict(p)
                    pc["page_num"] = len(all_pages) + 1
                    all_pages.append(pc)
        manifest = {
            "parish": parish_name,
            "cote": args.cote,
            "years": args.years,
            "base_notice_id": base_notice_id,
            "total_target_units": len(target_units),
            "resolved_units": sum(1 for u in units_out if u.get("status") == "ok"),
            "blocked_units": len(blocked_units),
            "total_pages": len(all_pages),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "units": units_out,
            "blocked": blocked_units,
            "pages": all_pages,
        }
        tmp = manifest_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
        os.replace(tmp, manifest_path)
        return manifest

    for idx, u in enumerate(target_units, 1):
        ref = u["ref"]
        label = u["label"]
        if ref in resolved_by_ref:
            entry = resolved_by_ref[ref]
            units_out.append(entry)
            if base_notice_id and entry.get("notice_id", "").isdigit():
                nid_offset = int(entry["notice_id"]) - (base_notice_id + u["tree_idx"])
            print(
                f"  [{idx:02d}/{len(target_units)}] {label} ({ref}): cached-manifest "
                f"(nid={entry['notice_id']}, {entry['n_pages']}p)",
                flush=True,
            )
            continue

        info = None
        status = "blocked"
        # Strategy A: direct sequential notice ID (Radware-friendliest on BAnQ)
        if base_notice_id:
            guess_nid = base_notice_id + u["tree_idx"] + nid_offset
            url = f"https://numerique.banq.qc.ca/patrimoine/details/52327/{guess_nid}"
            cache_fn = os.path.join(notice_dir, f"nid_{guess_nid}.html")
            html, status = fetch_html_polite(url, cache_fn, sleep_s=args.sleep)
            if html:
                parsed = parse_banq_notice_html(html, str(guess_nid), ref, label)
                if parsed and parsed["ref_item"] == ref:
                    info = parsed
                elif parsed:
                    print(
                        f"    [offset mismatch on nid={guess_nid}: got {parsed['ref_item']}, want {ref}]",
                        flush=True,
                    )
                    # Scan small nearby window (+/-3) before falling back to ?ref=
                    for delta in (1, -1, 2, -2, 3, -3):
                        alt_nid = guess_nid + delta
                        alt_url = f"https://numerique.banq.qc.ca/patrimoine/details/52327/{alt_nid}"
                        alt_fn = os.path.join(notice_dir, f"nid_{alt_nid}.html")
                        alt_html, alt_st = fetch_html_polite(alt_url, alt_fn, sleep_s=args.sleep)
                        if alt_html:
                            alt_p = parse_banq_notice_html(alt_html, str(alt_nid), ref, label)
                            if alt_p and alt_p["ref_item"] == ref:
                                info = alt_p
                                status = alt_st
                                nid_offset += delta
                                break

        # Strategy B: fallback to parent_notice_id?ref=...
        if info is None and base_notice_id:
            safe_ref = ref.replace(",", "_").replace("/", "_")
            url = f"https://numerique.banq.qc.ca/patrimoine/details/52327/{base_notice_id}?ref={ref}"
            cache_fn = os.path.join(notice_dir, f"ref_{safe_ref}.html")
            html, status = fetch_html_polite(url, cache_fn, sleep_s=args.sleep)
            if html:
                info = parse_banq_notice_html(html, "", ref, label)

        if info and info["n_pages"] > 0:
            entry = dict(info)
            entry["status"] = "ok"
            entry["tree_idx"] = u["tree_idx"]
            units_out.append(entry)
            cumul = sum(x["n_pages"] for x in units_out if x.get("status") == "ok")
            print(
                f"  [{idx:02d}/{len(target_units)}] {label} ({ref}): {status} -> "
                f"nid={entry['notice_id']}, {entry['n_pages']}p (cumul={cumul}p)",
                flush=True,
            )
        else:
            print(f"  [{idx:02d}/{len(target_units)}] {label} ({ref}): BLOCKED/EMPTY ({status})", flush=True)
            blocked_units.append({"year_label": label, "ref": ref, "tree_idx": u["tree_idx"], "status": status})

        save_checkpoint()

    manifest = save_checkpoint()
    print(
        f"Step 1 complete: {manifest['resolved_units']}/{len(target_units)} units, "
        f"{manifest['total_pages']} pages, {len(blocked_units)} blocked.",
        flush=True,
    )
    return manifest


# ---------------------------------------------------------------------------
# Step 2: IIIF Image Downloader & 2400px API Resizer
# ---------------------------------------------------------------------------

def validate_jpeg(path: str):
    if not os.path.exists(path) or os.path.getsize(path) < 1000:
        return False, "too_small"
    try:
        with Image.open(path) as im:
            im.verify()
        return True, "ok"
    except Exception as e:
        return False, str(e)[:100]


def resize_for_api(src: str, dst: str, max_edge: int = 2400):
    if os.path.exists(dst) and os.path.getsize(dst) > 1000:
        return
    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        if max(w, h) > max_edge:
            sc = max_edge / max(w, h)
            im = im.resize((int(w * sc), int(h * sc)), Image.LANCZOS)
        tmp = dst + ".tmp"
        im.save(tmp, format="JPEG", quality=92, optimize=True)
        os.replace(tmp, dst)


def download_one_iiif(page: dict, img_dir: str, api_dir: str, max_edge: int):
    fn = page["image_filename"]
    dst = os.path.join(img_dir, fn)
    api_dst = os.path.join(api_dir, fn)
    if os.path.exists(dst):
        ok, _ = validate_jpeg(dst)
        if ok:
            resize_for_api(dst, api_dst, max_edge)
            return page["page_num"], "cached", fn

    url = page["iiif_url"]
    for attempt in range(1, 6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            if len(data) < 2000 or not data.startswith(b"\xff\xd8"):
                time.sleep(3 * attempt)
                continue
            tmp = dst + ".part"
            with open(tmp, "wb") as f:
                f.write(data)
            ok, reason = validate_jpeg(tmp)
            if ok:
                os.replace(tmp, dst)
                resize_for_api(dst, api_dst, max_edge)
                return page["page_num"], "downloaded", fn
            os.remove(tmp)
            print(f"  [p{page['page_num']:04d}] invalid JPEG: {reason}", flush=True)
            time.sleep(4 * attempt)
        except Exception as e:
            wait = min(45, 4 * attempt)
            print(f"  [p{page['page_num']:04d}] IIIF err: {e} (try {attempt}), sleep {wait}s", flush=True)
            time.sleep(wait)
    return page["page_num"], "FAILED", fn


def step_download_images(args, manifest):
    img_dir = os.path.join(args.out, "images")
    api_dir = os.path.join(args.out, "api_images")
    os.makedirs(img_dir, exist_ok=True)
    os.makedirs(api_dir, exist_ok=True)
    pages = manifest["pages"]
    print(f"\n=== STEP 2: IIIF Image Download ({len(pages)} pages, max_edge={args.max_edge}px) ===", flush=True)
    t0 = time.time()
    counts = Counter()
    failed = []
    dl_workers = min(6, max(2, args.dl_workers))
    with ThreadPoolExecutor(max_workers=dl_workers) as ex:
        futs = {ex.submit(download_one_iiif, p, img_dir, api_dir, args.max_edge): p for p in pages}
        done = 0
        for fut in as_completed(futs):
            pnum, st, fn = fut.result()
            counts[st] += 1
            if st == "FAILED":
                failed.append((pnum, fn))
            done += 1
            if done % 30 == 0 or done == len(pages):
                print(
                    f"  [{done}/{len(pages)}] cached={counts['cached']} "
                    f"downloaded={counts['downloaded']} failed={counts['FAILED']} ({time.time()-t0:.1f}s)",
                    flush=True,
                )
    if failed:
        print(f"WARNING: {len(failed)} IIIF downloads failed: {failed[:10]}", flush=True)
    return failed


# ---------------------------------------------------------------------------
# Step 3 & 4: Vision Model Callers (Gemini + Anthropic Claude)
# ---------------------------------------------------------------------------

def call_gemini_api(model_id: str, extra_cfg: dict, prompt: str, img_path: str, retries: int = 5):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SystemExit("GEMINI_API_KEY environment variable not set")
    with open(img_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    gen = {"responseMimeType": "application/json", "maxOutputTokens": 32000, "temperature": 0}
    if extra_cfg.get("thinkingConfig"):
        gen["thinkingConfig"] = extra_cfg["thinkingConfig"]
    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
            ],
        }],
        "generationConfig": gen,
    }
    data = json.dumps(body).encode()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
    for attempt in range(retries):
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"x-goog-api-key": key, "content-type": "application/json"},
        )
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                resp = json.load(r)
            return resp, time.time() - t0, attempt
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="ignore")[:400]
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                wait = min(60, 4 * (2 ** attempt))
                time.sleep(wait)
                continue
            raise RuntimeError(f"Gemini HTTP {e.code}: {msg}")
        except Exception:
            if attempt < retries - 1:
                time.sleep(4 * (attempt + 1))
                continue
            raise


def call_anthropic_api(model_id: str, extra_cfg: dict, prompt: str, img_path: str, retries: int = 5):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY environment variable not set")
    with open(img_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    body = {
        "model": model_id,
        "max_tokens": 16000,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
            ],
        }],
    }
    if extra_cfg.get("effort"):
        body["output_config"] = {"effort": extra_cfg["effort"]}
    data = json.dumps(body).encode()
    for attempt in range(retries):
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=data,
            method="POST",
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                resp = json.load(r)
            return resp, time.time() - t0, attempt
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="ignore")[:400]
            if e.code in (429, 500, 502, 503, 529) and attempt < retries - 1:
                wait = min(60, 4 * (2 ** attempt))
                time.sleep(wait)
                continue
            raise RuntimeError(f"Anthropic HTTP {e.code}: {msg}")
        except Exception:
            if attempt < retries - 1:
                time.sleep(4 * (attempt + 1))
                continue
            raise


def run_single_inference(backend_name: str, prompt: str, img_path: str):
    provider, model_id, extra_cfg, (p_in, p_out) = BACKENDS[backend_name]
    if provider == "gemini":
        resp, lat, retries = call_gemini_api(model_id, extra_cfg, prompt, img_path)
        usage = resp.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        # Gemini bills output + thoughts at the output rate
        out_tok = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
        cand = (resp.get("candidates") or [{}])[0]
        text = "".join(
            p.get("text", "")
            for p in (cand.get("content") or {}).get("parts") or []
            if not p.get("thought")
        )
        actual_model = resp.get("modelVersion") or model_id
    elif provider == "anthropic":
        resp, lat, retries = call_anthropic_api(model_id, extra_cfg, prompt, img_path)
        usage = resp.get("usage") or {}
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        text = "".join(
            b.get("text", "")
            for b in resp.get("content") or []
            if b.get("type") == "text"
        )
        actual_model = resp.get("model") or model_id
    else:
        raise ValueError(f"Unsupported provider: {provider}")

    usd = (in_tok * p_in + out_tok * p_out) / 1_000_000.0
    return {
        "provider": provider,
        "backend": backend_name,
        "model": actual_model,
        "latency_s": round(lat, 2),
        "retries": retries,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "usage": usage,
        "usd": round(usd, 6),
        "text": text,
    }


def step_transcribe_primary(args, manifest):
    backend_name = args.backend
    raw_dir = os.path.join(args.out, "raw", backend_name)
    os.makedirs(raw_dir, exist_ok=True)
    api_dir = os.path.join(args.out, "api_images")
    cost_log_path = os.path.join(args.out, "cost_log.json")
    pages = manifest["pages"]
    parish = manifest["parish"]
    cote = manifest["cote"]

    print(
        f"\n=== STEP 3: Pass 1 Primary Transcription ({backend_name}, {len(pages)} pages, workers={args.workers}) ===",
        flush=True,
    )
    t0 = time.time()

    def do_page(page):
        pnum = page["page_num"]
        cache_path = os.path.join(raw_dir, f"p{pnum:04d}.json")
        if os.path.exists(cache_path) and not args.force:
            with open(cache_path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("json_ok") and isinstance(d.get("parsed"), dict):
                return {"page_num": pnum, "cached": True, "usd": 0.0, "n_acts": len(d["parsed"].get("acts") or []), "ok": True}

        img_path = os.path.join(api_dir, page["image_filename"])
        if not os.path.exists(img_path):
            return {"page_num": pnum, "cached": False, "usd": 0.0, "n_acts": 0, "ok": False, "error": "missing_image"}

        prompt = PRIMARY_PROMPT.format(
            parish=parish,
            cote=cote,
            year_label=page["year_label"],
            page_in_year=page["page_in_year"],
            total_pages_in_year=page["total_pages_in_year"],
            century_hint=century_hint(page["year_label"]),
            schema=SCHEMA_BLOCK,
        )

        last_err = ""
        for parse_try in range(2):
            try:
                res = run_single_inference(backend_name, prompt, img_path)
                log_cost(cost_log_path, {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "pass": "pass1",
                    "page_num": pnum,
                    "year_label": page["year_label"],
                    "provider": res["provider"],
                    "backend": backend_name,
                    "model": res["model"],
                    "input_tokens": res["input_tokens"],
                    "output_tokens": res["output_tokens"],
                    "usd": res["usd"],
                    "latency_s": res["latency_s"],
                })
                parsed = extract_json(res["text"])
                rec = {
                    "page_num": pnum,
                    "year_label": page["year_label"],
                    "image_filename": page["image_filename"],
                    "backend": backend_name,
                    "model": res["model"],
                    "latency_s": res["latency_s"],
                    "input_tokens": res["input_tokens"],
                    "output_tokens": res["output_tokens"],
                    "usd": res["usd"],
                    "json_ok": True,
                    "parsed": parsed,
                }
                tmp = cache_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(rec, f, ensure_ascii=False, indent=1)
                os.replace(tmp, cache_path)
                return {
                    "page_num": pnum,
                    "cached": False,
                    "usd": res["usd"],
                    "n_acts": len(parsed.get("acts") or []),
                    "ok": True,
                }
            except Exception as e:
                last_err = str(e)[:300]
                time.sleep(2)
        return {"page_num": pnum, "cached": False, "usd": 0.0, "n_acts": 0, "ok": False, "error": last_err}

    done = 0
    fresh = 0
    cached = 0
    failed = []
    run_usd = 0.0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(do_page, p): p for p in pages}
        for fut in as_completed(futs):
            r = fut.result()
            done += 1
            if r["cached"]:
                cached += 1
            elif r["ok"]:
                fresh += 1
                run_usd += r["usd"]
            else:
                failed.append((r["page_num"], r.get("error", "")))
            if done % 25 == 0 or done == len(pages):
                elapsed = time.time() - t0
                rate = (fresh / (elapsed / 60.0)) if elapsed > 0 and fresh > 0 else 0.0
                print(
                    "  [%d/%d] fresh=%d cached=%d failed=%d run_usd=$%.3f elapsed=%.1fs (%.1f fresh pp/min)"
                    % (done, len(pages), fresh, cached, len(failed), run_usd, elapsed, rate),
                    flush=True,
                )
    elapsed = time.time() - t0
    print(
        "Step 3 complete in %.1fs: fresh=%d, cached=%d, failed=%d, run_usd=$%.4f"
        % (elapsed, fresh, cached, len(failed), run_usd),
        flush=True,
    )
    return {"elapsed_s": round(elapsed, 2), "fresh": fresh, "cached": cached, "failed": failed}


def is_content_page(parsed: dict) -> bool:
    if not isinstance(parsed, dict):
        return True
    pt = (parsed.get("page_type") or "").lower()
    acts = parsed.get("acts") or []
    if pt in ("blank", "cover", "title_page") and len(acts) == 0:
        return False
    if len(acts) == 0 and pt not in ("acts", "opening_certification_and_acts", "closing_certification"):
        return False
    return True


def step_qa_pass(args, manifest):
    qa_backend = args.qa_backend
    if not qa_backend or qa_backend.lower() == "none":
        return {"skipped": True}

    pass1_dir = os.path.join(args.out, "raw", args.backend)
    qa_dir = os.path.join(args.out, "raw", "qa")
    os.makedirs(qa_dir, exist_ok=True)
    api_dir = os.path.join(args.out, "api_images")
    cost_log_path = os.path.join(args.out, "cost_log.json")
    pages = manifest["pages"]
    parish = manifest["parish"]
    cote = manifest["cote"]
    budget = float(args.qa_budget)

    # Identify content pages vs blank/cover pages
    content_pages = []
    skipped_blank = 0
    for p in pages:
        pnum = p["page_num"]
        p1_path = os.path.join(pass1_dir, f"p{pnum:04d}.json")
        if not os.path.exists(p1_path):
            continue
        with open(p1_path, encoding="utf-8") as f:
            p1 = json.load(f)
        if is_content_page(p1.get("parsed")):
            n_acts = len((p1.get("parsed") or {}).get("acts") or [])
            content_pages.append((p, p1, n_acts))
        else:
            skipped_blank += 1

    # Check already-done QA pages & spent budget
    already_spent = sum_logged_cost(cost_log_path, pass_name="qa")
    remaining_pages = []
    cached_qa = 0
    for p, p1, n_acts in content_pages:
        q_path = os.path.join(qa_dir, f"p{p['page_num']:04d}.json")
        if os.path.exists(q_path) and not args.force:
            cached_qa += 1
        else:
            remaining_pages.append((p, p1, n_acts))

    # Smart budget allocation:
    # Estimate Opus QA ~$0.095/page, Sonnet QA ~$0.042/page
    est_opus = 0.095
    est_sonnet = 0.042
    rem_budget = max(0.0, budget - already_spent)
    n_rem = len(remaining_pages)

    plan = {}  # page_num -> backend_name
    if qa_backend == "claude-sonnet":
        for p, _, _ in remaining_pages:
            plan[p["page_num"]] = "claude-sonnet"
    else:
        # Default / claude-opus: if all remaining fit under budget with Opus, use Opus for all!
        if n_rem * est_opus <= rem_budget:
            for p, _, _ in remaining_pages:
                plan[p["page_num"]] = "claude-opus"
        else:
            # Hybrid Opus + Sonnet allocation so EVERY content page gets QA within budget!
            # Solve: n_opus * est_opus + (n_rem - n_opus) * est_sonnet <= rem_budget
            max_opus = int(max(0, (rem_budget - n_rem * est_sonnet) / (est_opus - est_sonnet)))
            # Prioritize earliest years (hardest 1740s-1760s handwriting) and densest pages for Opus
            ranked = sorted(
                remaining_pages,
                key=lambda x: (int(re.search(r"\d{4}", x[0]["year_label"]).group(0)), -x[2], x[0]["page_num"]),
            )
            for idx, (p, _, _) in enumerate(ranked):
                plan[p["page_num"]] = "claude-opus" if idx < max_opus else "claude-sonnet"

    n_opus_plan = sum(1 for v in plan.values() if v == "claude-opus")
    n_sonnet_plan = sum(1 for v in plan.values() if v == "claude-sonnet")
    print(
        f"\n=== STEP 4: Pass 2 Claude QA ({len(content_pages)} content pages, {skipped_blank} blank/cover skipped, "
        f"{cached_qa} cached) ===",
        flush=True,
    )
    print(
        "  Budget cap: $%.2f (already spent: $%.2f, remaining: $%.2f) -> planned %d claude-opus + %d claude-sonnet"
        % (budget, already_spent, rem_budget, n_opus_plan, n_sonnet_plan),
        flush=True,
    )

    t0 = time.time()
    spent_lock = threading.Lock()
    state = {"spent": already_spent, "budget_hit": False}

    def do_qa(item):
        page, p1, _ = item
        pnum = page["page_num"]
        q_path = os.path.join(qa_dir, f"p{pnum:04d}.json")
        if os.path.exists(q_path) and not args.force:
            return {"page_num": pnum, "cached": True, "usd": 0.0, "ok": True, "backend": "cached"}

        with spent_lock:
            if state["spent"] >= budget:
                state["budget_hit"] = True
                return {"page_num": pnum, "cached": False, "usd": 0.0, "ok": False, "error": "budget_cap_reached"}
            # Dynamic downgrade from opus to sonnet if approaching cap
            chosen_backend = plan.get(pnum, qa_backend)
            if chosen_backend == "claude-opus" and (budget - state["spent"]) < 0.25:
                chosen_backend = "claude-sonnet"

        img_path = os.path.join(api_dir, page["image_filename"])
        draft_json = json.dumps(p1["parsed"], ensure_ascii=False, indent=1)
        prompt = QA_PROMPT.format(
            parish=parish,
            cote=cote,
            year_label=page["year_label"],
            page_in_year=page["page_in_year"],
            total_pages_in_year=page["total_pages_in_year"],
            century_hint=century_hint(page["year_label"]),
            schema=SCHEMA_BLOCK,
            draft_json=draft_json,
        )

        last_err = ""
        for parse_try in range(2):
            try:
                res = run_single_inference(chosen_backend, prompt, img_path)
                with spent_lock:
                    state["spent"] += res["usd"]
                log_cost(cost_log_path, {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "pass": "qa",
                    "page_num": pnum,
                    "year_label": page["year_label"],
                    "provider": res["provider"],
                    "backend": chosen_backend,
                    "model": res["model"],
                    "input_tokens": res["input_tokens"],
                    "output_tokens": res["output_tokens"],
                    "usd": res["usd"],
                    "latency_s": res["latency_s"],
                })
                parsed = extract_json(res["text"])
                rec = {
                    "page_num": pnum,
                    "year_label": page["year_label"],
                    "image_filename": page["image_filename"],
                    "backend": chosen_backend,
                    "model": res["model"],
                    "pass1_model": p1.get("model"),
                    "latency_s": res["latency_s"],
                    "input_tokens": res["input_tokens"],
                    "output_tokens": res["output_tokens"],
                    "usd": res["usd"],
                    "json_ok": True,
                    "parsed": parsed,
                }
                tmp = q_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(rec, f, ensure_ascii=False, indent=1)
                os.replace(tmp, q_path)
                return {"page_num": pnum, "cached": False, "usd": res["usd"], "ok": True, "backend": chosen_backend}
            except Exception as e:
                last_err = str(e)[:300]
                time.sleep(3)
        return {"page_num": pnum, "cached": False, "usd": 0.0, "ok": False, "error": last_err, "backend": chosen_backend}

    # Execute Opus-planned pages first (earliest/hardest), then Sonnet-planned pages
    ordered_rem = sorted(remaining_pages, key=lambda x: (0 if plan.get(x[0]["page_num"]) == "claude-opus" else 1, x[0]["page_num"]))
    qa_workers = min(5, max(2, args.qa_workers))
    done = 0
    fresh = 0
    failed = []
    by_backend = Counter()
    with ThreadPoolExecutor(max_workers=qa_workers) as ex:
        futs = {ex.submit(do_qa, item): item for item in ordered_rem}
        for fut in as_completed(futs):
            r = fut.result()
            done += 1
            if r["ok"]:
                fresh += 1
                by_backend[r["backend"]] += 1
            else:
                failed.append((r["page_num"], r.get("error", "")))
            if done % 20 == 0 or done == len(ordered_rem):
                elapsed = time.time() - t0
                print(
                    "  [%d/%d] ok=%d failed=%d models=%s total_qa_usd=$%.2f/$%.2f (%.1fs)"
                    % (done, len(ordered_rem), fresh, len(failed), dict(by_backend), state["spent"], budget, elapsed),
                    flush=True,
                )
    elapsed = time.time() - t0
    print(
        "Step 4 complete in %.1fs: fresh=%d, cached=%d, failed=%d, total_qa_usd=$%.4f"
        % (elapsed, fresh, cached_qa, len(failed), state["spent"]),
        flush=True,
    )
    return {
        "elapsed_s": round(elapsed, 2),
        "content_pages": len(content_pages),
        "skipped_blank": skipped_blank,
        "fresh": fresh,
        "cached": cached_qa,
        "failed": failed,
        "total_qa_usd": round(state["spent"], 4),
        "budget_hit": state["budget_hit"],
    }


# ---------------------------------------------------------------------------
# Step 5: QA Diff Analysis, Split-Act Merging & CSV Export
# ---------------------------------------------------------------------------

def norm_cmp(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().lower()


def compute_qa_diff(out_dir: str, manifest: dict, pass1_backend: str):
    p1_dir = os.path.join(out_dir, "raw", pass1_backend)
    qa_dir = os.path.join(out_dir, "raw", "qa")
    stats = {
        "pages_compared": 0,
        "pages_modified": 0,
        "pass1_acts": 0,
        "qa_acts": 0,
        "acts_added_or_removed_pages": 0,
        "subject_surname_fixes": 0,
        "father_surname_fixes": 0,
        "mother_surname_fixes": 0,
        "spouse_surname_fixes": 0,
        "date_fixes": 0,
        "given_name_fixes": 0,
        "sample_surname_corrections": [],
    }
    for p in manifest["pages"]:
        pnum = p["page_num"]
        p1_f = os.path.join(p1_dir, f"p{pnum:04d}.json")
        qa_f = os.path.join(qa_dir, f"p{pnum:04d}.json")
        if not (os.path.exists(p1_f) and os.path.exists(qa_f)):
            continue
        p1 = json.load(open(p1_f, encoding="utf-8")).get("parsed") or {}
        qa = json.load(open(qa_f, encoding="utf-8")).get("parsed") or {}
        a1 = p1.get("acts") or []
        a2 = qa.get("acts") or []
        stats["pages_compared"] += 1
        stats["pass1_acts"] += len(a1)
        stats["qa_acts"] += len(a2)
        page_changed = False
        if len(a1) != len(a2):
            stats["acts_added_or_removed_pages"] += 1
            page_changed = True
        for x, y in zip(a1, a2):
            if norm_cmp(x.get("subject_surname")) != norm_cmp(y.get("subject_surname")):
                stats["subject_surname_fixes"] += 1
                page_changed = True
                if len(stats["sample_surname_corrections"]) < 25 and x.get("subject_surname") and y.get("subject_surname"):
                    stats["sample_surname_corrections"].append({
                        "page": pnum,
                        "year": p["year_label"],
                        "field": "subject_surname",
                        "before": x.get("subject_surname"),
                        "after": y.get("subject_surname"),
                    })
            if norm_cmp(x.get("father_surname")) != norm_cmp(y.get("father_surname")):
                stats["father_surname_fixes"] += 1
                page_changed = True
            if norm_cmp(x.get("mother_maiden_surname")) != norm_cmp(y.get("mother_maiden_surname")):
                stats["mother_surname_fixes"] += 1
                page_changed = True
                if len(stats["sample_surname_corrections"]) < 25 and x.get("mother_maiden_surname") and y.get("mother_maiden_surname"):
                    stats["sample_surname_corrections"].append({
                        "page": pnum,
                        "year": p["year_label"],
                        "field": "mother_maiden_surname",
                        "before": x.get("mother_maiden_surname"),
                        "after": y.get("mother_maiden_surname"),
                    })
            if norm_cmp(x.get("spouse_surname")) != norm_cmp(y.get("spouse_surname")):
                stats["spouse_surname_fixes"] += 1
                page_changed = True
            if norm_cmp(x.get("event_date_iso")) != norm_cmp(y.get("event_date_iso")):
                stats["date_fixes"] += 1
                page_changed = True
            if norm_cmp(x.get("subject_given_names")) != norm_cmp(y.get("subject_given_names")):
                stats["given_name_fixes"] += 1
                page_changed = True
        if page_changed:
            stats["pages_modified"] += 1

    with open(os.path.join(out_dir, "qa_diff_summary.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2, ensure_ascii=False)
    return stats


def merge_field(a, b, sep="; "):
    a = (str(a) if a is not None else "").strip()
    b = (str(b) if b is not None else "").strip()
    if not a:
        return b
    if not b or b in a:
        return a
    return f"{a}{sep}{b}"


def step_export(args, manifest, slug_prefix: str):
    out_dir = args.out
    p1_dir = os.path.join(out_dir, "raw", args.backend)
    qa_dir = os.path.join(out_dir, "raw", "qa")
    parish = manifest["parish"]
    cote = manifest["cote"]

    print("\n=== STEP 5: Split-Act Merging & CSV Export ===", flush=True)
    records = []
    pages_index = []
    merged_count = 0
    orphan_cont = 0
    pending = None

    for p in manifest["pages"]:
        pnum = p["page_num"]
        qa_f = os.path.join(qa_dir, f"p{pnum:04d}.json")
        p1_f = os.path.join(p1_dir, f"p{pnum:04d}.json")
        if os.path.exists(qa_f):
            chosen = json.load(open(qa_f, encoding="utf-8"))
        elif os.path.exists(p1_f):
            chosen = json.load(open(p1_f, encoding="utf-8"))
        else:
            raise RuntimeError(f"Missing transcription for page {pnum} ({p['image_filename']})")

        parsed = chosen["parsed"]
        model = chosen["model"]
        acts = parsed.get("acts") or []
        notice_url = p["banq_notice_url"]
        img_url = p["iiif_url"]
        fn = p["image_filename"]

        pages_index.append({
            "page_num": pnum,
            "year_label": p["year_label"],
            "page_in_year": p["page_in_year"],
            "total_pages_in_year": p["total_pages_in_year"],
            "notice_id": p["notice_id"],
            "ref_item": p["ref_item"],
            "image_filename": fn,
            "bitstream_id": p["bitstream_id"],
            "page_type": parsed.get("page_type", ""),
            "folio_header": parsed.get("folio_header", ""),
            "n_acts_on_page": len(acts),
            "transcribed_by_model": model,
            "page_notes": parsed.get("page_notes", ""),
            "source_page_url": notice_url,
            "source_image_url": img_url,
        })

        for act in acts:
            is_cont = (act.get("act_type") == "continuation") or bool(act.get("continues_from_prev_page"))
            # Merge into pending act if same year_label (or last record of same year_label if marked continuation)
            target_prev = None
            if is_cont:
                if pending is not None and pending["year_label"] == p["year_label"]:
                    target_prev = pending
                elif records and records[-1]["year_label"] == p["year_label"] and act.get("act_type") == "continuation":
                    target_prev = records[-1]

            if target_prev is not None:
                for k in (
                    "event_date_iso", "event_date_raw", "birth_or_death_date_iso", "birth_or_death_date_raw",
                    "subject_given_names", "subject_surname", "subject_age", "subject_occupation",
                    "subject_residence", "father_given_names", "father_surname", "father_occupation",
                    "mother_given_names", "mother_maiden_surname", "spouse_given_names", "spouse_surname",
                    "spouse_father_name", "spouse_mother_name", "spouse_residence", "spouse_age",
                    "officiating_priest",
                ):
                    if not target_prev.get(k) and act.get(k):
                        target_prev[k] = act.get(k)
                if target_prev.get("subject_sex") in ("", "unknown") and act.get("subject_sex") in ("M", "F"):
                    target_prev["subject_sex"] = act["subject_sex"]
                target_prev["witnesses_or_godparents"] = merge_field(
                    target_prev.get("witnesses_or_godparents"), act.get("witnesses_or_godparents")
                )
                target_prev["signed_by"] = merge_field(target_prev.get("signed_by"), act.get("signed_by"))
                target_prev["margin_notes"] = merge_field(target_prev.get("margin_notes"), act.get("margin_notes"))
                target_prev["raw_excerpt"] = merge_field(
                    target_prev.get("raw_excerpt"), act.get("raw_excerpt"), sep=" / "
                )
                uw = list(target_prev.get("_uw") or []) + list(act.get("uncertain_words") or [])
                target_prev["_uw"] = sorted(set(str(x) for x in uw if x))
                if str(pnum) not in target_prev["_pnums"]:
                    target_prev["_pnums"].append(str(pnum))
                    target_prev["_fns"].append(fn)
                if "opus" in model and "opus" not in target_prev["transcribed_by_model"]:
                    target_prev["transcribed_by_model"] = model
                merged_count += 1
                if not act.get("continues_next_page"):
                    pending = None
                continue

            if act.get("act_type") == "continuation":
                orphan_cont += 1
                act_type = "other"
            else:
                act_type = (act.get("act_type") or "other").strip().lower()

            rec = {
                "record_id": f"{slug_prefix.upper()}-{p['year_label']}-{len(records)+1:04d}",
                "parish": parish,
                "cote": cote,
                "year_label": p["year_label"],
                "act_number": act.get("act_number") or "",
                "act_type": act_type,
                "event_date_iso": act.get("event_date_iso") or "",
                "event_date_raw": act.get("event_date_raw") or "",
                "birth_or_death_date_iso": act.get("birth_or_death_date_iso") or "",
                "birth_or_death_date_raw": act.get("birth_or_death_date_raw") or "",
                "subject_given_names": act.get("subject_given_names") or "",
                "subject_surname": act.get("subject_surname") or "",
                "subject_sex": act.get("subject_sex") or "",
                "subject_age": act.get("subject_age") or "",
                "subject_occupation": act.get("subject_occupation") or "",
                "subject_residence": act.get("subject_residence") or "",
                "legitimacy": act.get("legitimacy") or "",
                "father_given_names": act.get("father_given_names") or "",
                "father_surname": act.get("father_surname") or "",
                "father_occupation": act.get("father_occupation") or "",
                "father_deceased": str(bool(act.get("father_deceased"))).lower() if act.get("father_deceased") is not None else "false",
                "mother_given_names": act.get("mother_given_names") or "",
                "mother_maiden_surname": act.get("mother_maiden_surname") or "",
                "mother_deceased": str(bool(act.get("mother_deceased"))).lower() if act.get("mother_deceased") is not None else "false",
                "spouse_given_names": act.get("spouse_given_names") or "",
                "spouse_surname": act.get("spouse_surname") or "",
                "spouse_father_name": act.get("spouse_father_name") or "",
                "spouse_mother_name": act.get("spouse_mother_name") or "",
                "spouse_residence": act.get("spouse_residence") or "",
                "spouse_age": act.get("spouse_age") or "",
                "witnesses_or_godparents": act.get("witnesses_or_godparents") or "",
                "officiating_priest": act.get("officiating_priest") or "",
                "margin_notes": act.get("margin_notes") or "",
                "signed_by": act.get("signed_by") or "",
                "raw_excerpt": act.get("raw_excerpt") or "",
                "confidence": act.get("confidence") or "",
                "_uw": [str(x) for x in (act.get("uncertain_words") or []) if x],
                "transcribed_by_model": model,
                "_pnums": [str(pnum)],
                "_fns": [fn],
                "source_notice_id": p["notice_id"],
                "source_page_url": notice_url,
                "source_image_url": img_url,
            }
            records.append(rec)
            pending = rec if act.get("continues_next_page") else None

    for r in records:
        r["uncertain_words"] = "; ".join(r.pop("_uw", []))
        r["source_page_nums"] = ";".join(r.pop("_pnums", []))
        r["source_image_filenames"] = ";".join(r.pop("_fns", []))

    rec_csv = os.path.join(out_dir, "records.csv")
    with open(rec_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(records)

    pages_csv = os.path.join(out_dir, "pages_index.csv")
    with open(pages_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=PAGES_INDEX_FIELDS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(pages_index)

    qa_diff = compute_qa_diff(out_dir, manifest, args.backend)

    # Compute exact cost breakdown from cost_log.json
    cost_log_path = os.path.join(out_dir, "cost_log.json")
    cost_rows = json.load(open(cost_log_path, encoding="utf-8")) if os.path.exists(cost_log_path) else []
    cost_by_pass_model = {}
    for cr in cost_rows:
        k = f"{cr.get('pass')}:{cr.get('model')}"
        s = cost_by_pass_model.setdefault(k, {"calls": 0, "in_tokens": 0, "out_tokens": 0, "usd": 0.0})
        s["calls"] += 1
        s["in_tokens"] += int(cr.get("input_tokens") or 0)
        s["out_tokens"] += int(cr.get("output_tokens") or 0)
        s["usd"] = round(s["usd"] + float(cr.get("usd") or 0.0), 6)

    type_counts = Counter(r["act_type"] for r in records)
    total_usd = round(sum(v["usd"] for v in cost_by_pass_model.values()), 4)
    summary = {
        "parish": parish,
        "cote": cote,
        "years": args.years,
        "resolved_units": manifest["resolved_units"],
        "total_target_units": manifest["total_target_units"],
        "blocked_units": manifest["blocked_units"],
        "total_pages": len(pages_index),
        "total_records": len(records),
        "act_types": dict(type_counts),
        "bms_total": type_counts["baptism"] + type_counts["marriage"] + type_counts["burial"],
        "split_acts_merged": merged_count,
        "orphan_continuations_converted": orphan_cont,
        "cost_by_pass_model": cost_by_pass_model,
        "total_usd": total_usd,
        "usd_per_page": round(total_usd / max(1, len(pages_index)), 4),
        "qa_diff": qa_diff,
    }
    with open(os.path.join(out_dir, "run_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    print(
        "Exported %d records (%d B/M/S, %d split acts merged) across %d pages -> %s"
        % (len(records), summary["bms_total"], merged_count, len(pages_index), rec_csv),
        flush=True,
    )
    print("Total API spend: $%.4f ($%.4f/page)" % (total_usd, summary["usd_per_page"]), flush=True)
    return summary


# ---------------------------------------------------------------------------
# Auto-flagger: find Pass-1 pages that look messy enough to deserve a fresh
# Claude re-transcription (no API calls; reads cached Pass-1 JSON only)
# ---------------------------------------------------------------------------

FLAG_REASONS = {
    # reason: (weight, description)
    "missing_transcription": (4, "no cached Pass-1 JSON for this page"),
    "parse_error": (4, "Pass-1 JSON missing/invalid (json_ok false, unparsable, or bad acts list)"),
    "truncated_output": (4, "Pass-1 output looks truncated / hit the output-token limit"),
    "zero_acts": (3, "0 acts although page_type suggests acts/certification"),
    "date_out_of_range": (2, "act event year outside the register unit's year range (+/- tolerance)"),
    "low_confidence": (2, "at least one act with confidence == low"),
    "question_mark": (2, "(?) uncertainty marker in an act"),
    "illegible": (2, "[illisible]/illegible marker or page_notes describing illegible/unreadable text"),
    "missing_fields": (2, "high share of missing name/parent fields on standard B/M/S acts"),
    "child_father_surname_mismatch": (2, "baptism: child's surname differs from father's surname (not a dit-name variant)"),
    "garbled_surname": (2, "surname with digits, bracket junk, or non-French letter clusters"),
}

NON_CONTENT_PAGE_TYPES = ("blank", "cover", "title_page", "index")
SURNAME_KEYS = ("subject_surname", "father_surname", "mother_maiden_surname", "spouse_surname")
EXPECTED_FIELDS = {
    "baptism": ("subject_given_names", "subject_surname", "father_given_names", "father_surname",
                "mother_given_names", "mother_maiden_surname"),
    "marriage": ("subject_given_names", "subject_surname", "spouse_given_names", "spouse_surname"),
    "burial": ("subject_given_names", "subject_surname"),
}
MISSING_TOKENS = {"", "[...]", "(?)", "[?]", "...", "[?]"}
# Identity fields whose uncertainty matters for genealogy (witness/godparent/signature doubts are ignored)
CORE_FIELDS = ("event_date_iso", "event_date_raw", "birth_or_death_date_raw", "subject_given_names", "subject_surname",
               "father_given_names", "father_surname", "mother_given_names", "mother_maiden_surname",
               "spouse_given_names", "spouse_surname", "spouse_father_name", "spouse_mother_name")
QMARK_RE = re.compile(r"\(\s*\?\s*\)|\[\s*\?\s*\]")
ILLEGIBLE_RE = re.compile(r"illisib|illegib|unreadable|ind[ée]chiffrable", re.I)


def _strip_accents(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in s if not unicodedata.combining(c))


def _letters(s) -> str:
    return re.sub(r"[^a-z]", "", _strip_accents(s).lower())


def _is_missing(v) -> bool:
    return str(v or "").strip() in MISSING_TOKENS


def _surname_variants(v) -> set:
    """Normalized surname plus its dit-name parts, e.g. 'Lupien dit Baron' -> {lupienditbaron, lupien, baron}."""
    v = str(v or "")
    v = QMARK_RE.sub(" ", v)
    v = v.replace("(", " ").replace(")", " ").replace("[", " ").replace("]", " ")
    out = set()
    whole = _letters(v)
    if whole:
        out.add(whole)
    for part in re.split(r"\bdit[e]?\b|/|,", _strip_accents(v), flags=re.I):
        p = _letters(part)
        if p:
            out.add(p)
    # also split concatenated 'dit' after accent stripping (e.g. 'lupienditbaron')
    for tok in list(out):
        if "dit" in tok[2:-2]:
            for part in re.split(r"dit[e]?", tok):
                if len(part) >= 3:
                    out.add(part)
    return out


def surnames_compatible(a, b) -> bool:
    import difflib
    va, vb = _surname_variants(a), _surname_variants(b)
    if va & vb:
        return True
    for x in va:
        for y in vb:
            if len(x) >= 4 and len(y) >= 4 and (x in y or y in x):
                return True
            if difflib.SequenceMatcher(None, x, y).ratio() >= 0.75:
                return True
    return False


def is_garbled_surname(v) -> bool:
    s = _strip_accents(v).strip()
    if not s or s in MISSING_TOKENS:
        return False
    if re.fullmatch(r"[\[\(]?\s*(\.\.\.|omitted[^\]\)]*|not written)\s*[\]\)]?", s, flags=re.I):
        return False
    core = re.sub(r"\(\s*\?\s*\)", "", s)  # (?) is an uncertainty marker, handled separately
    if re.search(r"\d", core):
        return True
    if re.search(r"[\[\]{}<>_=*#@\\|$%+~^]", core):
        return True
    low = core.lower()
    if re.search(r"[bcdfghjklmnpqrstvwxz]{5,}", low):
        return True
    if re.search(r"[bcdfghjklmnpqrstvwxz]{3,}[kwx]|[kwx][bcdfghjklmnpqrstvwxz]{3,}", low):
        return True
    if re.search(r"([^aeiouy\W])\1\1", low):
        return True
    if re.search(r"[a-z]\?[a-z]", low):
        return True
    return False


def _unit_year_bounds(year_label: str, observed_years: Counter, tol: int):
    ys = [int(x) for x in re.findall(r"\d{4}", str(year_label))]
    if not ys:
        return None
    y0, y1 = min(ys), max(ys)
    # Some BAnQ units are labelled with a single year but actually span several
    # (e.g. Nicolet "1764" covers 1764-1771). Extend the range across contiguous
    # years that carry a meaningful share of the unit's dated acts.
    total = sum(observed_years.values())
    if total:
        thresh = max(3, int(0.03 * total))
        while observed_years.get(y1 + 1, 0) >= thresh:
            y1 += 1
        while observed_years.get(y0 - 1, 0) >= thresh:
            y0 -= 1
    return y0 - tol, y1 + tol


def _act_event_year(act: dict):
    m = re.match(r"\s*(\d{4})", str(act.get("event_date_iso") or ""))
    return int(m.group(1)) if m else None


def load_pass1_records(out_dir: str, backend: str, pages: list) -> dict:
    p1_dir = os.path.join(out_dir, "raw", backend)
    recs = {}
    for p in pages:
        path = os.path.join(p1_dir, "p%04d.json" % p["page_num"])
        if not os.path.exists(path):
            recs[p["page_num"]] = None
            continue
        try:
            with open(path, encoding="utf-8") as f:
                recs[p["page_num"]] = json.load(f)
        except Exception as e:
            recs[p["page_num"]] = {"_load_error": str(e)[:200]}
    return recs


def compute_page_flags(out_dir: str, manifest: dict, backend: str, *, min_score: int = 2,
                       reasons_filter=None, missing_share: float = 0.34, year_tolerance: int = 1) -> dict:
    """Score every page from its cached Pass-1 output. Pure read-only."""
    pages = manifest["pages"]
    recs = load_pass1_records(out_dir, backend, pages)
    enabled = set(reasons_filter) if reasons_filter else set(FLAG_REASONS)

    # observed event years per unit (for multi-year units labelled with one year)
    unit_years = {}
    for p in pages:
        rec = recs.get(p["page_num"])
        parsed = (rec or {}).get("parsed") if isinstance(rec, dict) else None
        c = unit_years.setdefault(p["year_label"], Counter())
        if isinstance(parsed, dict):
            for a in parsed.get("acts") or []:
                if isinstance(a, dict):
                    y = _act_event_year(a)
                    if y:
                        c[y] += 1
    bounds = {yl: _unit_year_bounds(yl, c, year_tolerance) for yl, c in unit_years.items()}

    results = []
    for p in pages:
        pnum = p["page_num"]
        rec = recs.get(pnum)
        reasons = {}  # reason -> detail list

        def add(reason, detail=None):
            reasons.setdefault(reason, [])
            if detail is not None and len(reasons[reason]) < 6:
                reasons[reason].append(detail)

        parsed = None
        if rec is None:
            add("missing_transcription")
        elif not isinstance(rec, dict) or rec.get("_load_error") or not rec.get("json_ok", True) \
                or not isinstance(rec.get("parsed"), dict):
            add("parse_error", (rec or {}).get("_load_error") if isinstance(rec, dict) else "bad record")
        else:
            parsed = rec["parsed"]

        content = True
        if parsed is not None:
            pt = str(parsed.get("page_type") or "").lower()
            acts = parsed.get("acts")
            if not isinstance(acts, list):
                add("parse_error", "acts is not a list")
                acts = []
            acts = [a for a in acts if isinstance(a, dict)]
            if pt in NON_CONTENT_PAGE_TYPES and not [a for a in acts if a.get("act_type") in EXPECTED_FIELDS or a.get("act_type") == "continuation"]:
                content = False

            out_tok = int(rec.get("output_tokens") or 0)
            if out_tok >= 31000:
                add("truncated_output", "output_tokens=%d" % out_tok)
            if acts and isinstance(acts[-1], dict):
                last = acts[-1]
                if "confidence" not in last or "act_type" not in last:
                    add("truncated_output", "last act missing required keys")

            real_acts = [a for a in acts if (a.get("act_type") or "") in ("baptism", "marriage", "burial", "continuation")]
            non_act_types = ("certification", "cover", "title_page", "index", "blank")
            if content and not real_acts and pt not in NON_CONTENT_PAGE_TYPES and pt != "closing_certification":
                if acts and all((a.get("act_type") or "") in non_act_types for a in acts):
                    pass  # certification-only page (e.g. yearly opening paraphe): legitimately no B/M/S acts
                elif pt == "acts" or not acts:
                    add("zero_acts", "page_type=%s, acts=%d" % (pt, len(acts)))

            b = bounds.get(p["year_label"])
            for i, a in enumerate(acts):
                at = (a.get("act_type") or "").lower()
                y = _act_event_year(a)
                if b and y and at in ("baptism", "marriage", "burial", "continuation") and not (b[0] <= y <= b[1]):
                    add("date_out_of_range", "act %d: %s (unit %s)" % (i + 1, a.get("event_date_iso"), p["year_label"]))
                if str(a.get("confidence") or "").lower() == "low":
                    add("low_confidence", "act %d" % (i + 1))
                core = " ".join(str(a.get(k) or "") for k in CORE_FIELDS)
                blob = json.dumps({k: v for k, v in a.items() if k != "uncertain_words"}, ensure_ascii=False)
                if QMARK_RE.search(core):
                    add("question_mark", "act %d" % (i + 1))
                if ILLEGIBLE_RE.search(blob):
                    add("illegible", "act %d" % (i + 1))
                if "[...]" in core:
                    add("illegible", "act %d: [...]" % (i + 1))

                if at == "baptism":
                    s, fs = a.get("subject_surname"), a.get("father_surname")
                    legit = str(a.get("legitimacy") or "").lower()
                    if not _is_missing(s) and not _is_missing(fs) and legit not in ("illegitimate", "foundling") \
                            and not surnames_compatible(s, fs):
                        add("child_father_surname_mismatch", "act %d: %r vs father %r" % (i + 1, s, fs))
                for k in SURNAME_KEYS:
                    if is_garbled_surname(a.get(k)):
                        add("garbled_surname", "act %d %s=%r" % (i + 1, k, a.get(k)))

            notes = str(parsed.get("page_notes") or "")
            if ILLEGIBLE_RE.search(notes):
                add("illegible", "page_notes: " + notes[:80])

            # missing-field share over standard acts (skip continuations, foundlings, illegitimate births)
            miss = tot = 0
            for a in acts:
                at = (a.get("act_type") or "").lower()
                if at not in EXPECTED_FIELDS:
                    continue
                legit = str(a.get("legitimacy") or "").lower()
                if at == "baptism" and legit in ("illegitimate", "foundling"):
                    continue
                subj = _letters(a.get("subject_surname")) + " " + _strip_accents(a.get("raw_excerpt")).lower()
                if "inconnu" in subj or "parents inconnus" in subj:
                    continue
                for k in EXPECTED_FIELDS[at]:
                    tot += 1
                    if _is_missing(a.get(k)):
                        miss += 1
            if tot >= 3 and miss / tot >= missing_share:
                add("missing_fields", "%d/%d expected name fields missing" % (miss, tot))
        else:
            content = True

        reasons = {r: d for r, d in reasons.items() if r in enabled}
        score = sum(FLAG_REASONS[r][0] for r in reasons)
        flagged = bool(reasons) and score >= min_score
        results.append({
            "page_num": pnum,
            "year_label": p["year_label"],
            "image_filename": p.get("image_filename"),
            "content_page": content,
            "score": score,
            "flagged": flagged,
            "reasons": sorted(reasons),
            "details": reasons,
        })

    n_pages = len(results)
    n_content = sum(1 for r in results if r["content_page"])
    flagged = [r for r in results if r["flagged"]]
    by_reason = Counter()
    by_reason_sole = Counter()
    for r in flagged:
        for rr in r["reasons"]:
            by_reason[rr] += 1
        if len(r["reasons"]) == 1:
            by_reason_sole[r["reasons"][0]] += 1
    return {
        "pass1_backend": backend,
        "min_flag_score": min_score,
        "reasons_enabled": sorted(enabled),
        "missing_share_threshold": missing_share,
        "year_tolerance": year_tolerance,
        "total_pages": n_pages,
        "content_pages": n_content,
        "flagged_pages": len(flagged),
        "flagged_pct_of_all": round(100.0 * len(flagged) / n_pages, 1) if n_pages else 0.0,
        "flagged_pct_of_content": round(100.0 * len(flagged) / n_content, 1) if n_content else 0.0,
        "by_reason": dict(by_reason.most_common()),
        "by_reason_only_reason": dict(by_reason_sole.most_common()),
        "reason_weights": {k: v[0] for k, v in FLAG_REASONS.items()},
        "unit_year_bounds": {k: list(v) if v else None for k, v in bounds.items()},
        "pages": results,
    }


def parse_flag_reasons(s: str):
    if not s:
        return None
    out = [x.strip() for x in s.split(",") if x.strip()]
    bad = [x for x in out if x not in FLAG_REASONS]
    if bad:
        raise SystemExit("Unknown --flag-reasons: %s (valid: %s)" % (", ".join(bad), ", ".join(FLAG_REASONS)))
    return out


def flag_kwargs(args) -> dict:
    return {
        "min_score": args.min_flag_score,
        "reasons_filter": parse_flag_reasons(args.flag_reasons),
        "missing_share": args.missing_share,
        "year_tolerance": args.year_tolerance,
    }


def print_flag_report(rep: dict, show_pages: bool = True):
    print(
        "\n=== Auto-flag report (Pass-1 %s, min score %d) ===" % (rep["pass1_backend"], rep["min_flag_score"]),
        flush=True,
    )
    print(
        "  Flagged %d / %d pages (%.1f%% of all pages; %.1f%% of %d content pages)"
        % (rep["flagged_pages"], rep["total_pages"], rep["flagged_pct_of_all"],
           rep["flagged_pct_of_content"], rep["content_pages"]),
        flush=True,
    )
    print("  Breakdown by reason (pages carrying the reason; sole reason):", flush=True)
    for r, c in rep["by_reason"].items():
        print("    %-30s %4d   (sole: %d)  [weight %d] %s" % (
            r, c, rep["by_reason_only_reason"].get(r, 0), FLAG_REASONS[r][0], FLAG_REASONS[r][1]), flush=True)
    if show_pages:
        fl = [p for p in rep["pages"] if p["flagged"]]
        print("  Flagged pages: " + ", ".join("p%04d(%d)" % (p["page_num"], p["score"]) for p in fl), flush=True)


def step_flag(args, manifest):
    rep = compute_page_flags(args.out, manifest, args.backend, **flag_kwargs(args))
    print_flag_report(rep)
    if args.dry_run:
        print("  (dry run: nothing written)", flush=True)
        return rep
    path = args.flag_report or os.path.join(args.out, "flag_report.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, ensure_ascii=False)
    print("  Wrote %s" % path, flush=True)
    return rep


# ---------------------------------------------------------------------------
# Gemini Batch API (50% of standard price) for Pass-1, via REST (same urllib
# approach as the online caller; the google-genai SDK is not required).
#   submit : POST /v1beta/models/{model}:batchGenerateContent  (inline requests, <20 MB)
#   poll   : GET  /v1beta/batches/{id}  -> metadata.state JOB_STATE_*
#   result : response.inlinedResponses.inlinedResponses[] (or .response.responsesFile)
# Job ids + page lists are checkpointed to <out>/batch_jobs.json so an interrupted
# run resumes polling instead of re-submitting.
# ---------------------------------------------------------------------------

GEMINI_BASE = "https://generativelanguage.googleapis.com"
BATCH_TERMINAL = ("JOB_STATE_SUCCEEDED", "BATCH_STATE_SUCCEEDED", "JOB_STATE_FAILED", "BATCH_STATE_FAILED",
                  "JOB_STATE_CANCELLED", "BATCH_STATE_CANCELLED", "JOB_STATE_EXPIRED", "BATCH_STATE_EXPIRED")
BATCH_OK = ("JOB_STATE_SUCCEEDED", "BATCH_STATE_SUCCEEDED")


def _gemini_request(method: str, url: str, body=None, retries: int = 5, timeout: int = 300):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SystemExit("GEMINI_API_KEY environment variable not set")
    data = json.dumps(body).encode() if body is not None else None
    last = ""
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"x-goog-api-key": key, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="ignore")[:400]
            last = "HTTP %d: %s" % (e.code, msg)
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(min(60, 4 * (2 ** attempt)))
                continue
            raise RuntimeError("Gemini %s %s -> %s" % (method, url.split("?")[0], last))
        except Exception as e:
            last = str(e)[:300]
            if attempt < retries - 1:
                time.sleep(4 * (attempt + 1))
                continue
            raise
    raise RuntimeError(last)


def gemini_generate_body(extra_cfg: dict, prompt: str, img_path: str) -> dict:
    with open(img_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    gen = {"responseMimeType": "application/json", "maxOutputTokens": 32000, "temperature": 0}
    if extra_cfg.get("thinkingConfig"):
        gen["thinkingConfig"] = extra_cfg["thinkingConfig"]
    return {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
            ],
        }],
        "generationConfig": gen,
    }


def _batch_state_of(job: dict) -> str:
    md = job.get("metadata") or {}
    st = md.get("state") or job.get("state") or ""
    if isinstance(st, dict):
        st = st.get("name", "")
    return str(st)


def _batch_name_of(resp: dict) -> str:
    for k in ("name",):
        v = resp.get(k)
        if isinstance(v, str) and v:
            return v if v.startswith("batches/") else "batches/" + v
    md = resp.get("metadata") or {}
    v = md.get("name")
    if isinstance(v, str) and v:
        return v if v.startswith("batches/") else "batches/" + v
    return ""


def _batch_inline_responses(job: dict):
    for container in (job.get("response") or {}, job.get("dest") or {}, job.get("output") or {}, job):
        if not isinstance(container, dict):
            continue
        ir = container.get("inlinedResponses")
        if isinstance(ir, dict):
            ir = ir.get("inlinedResponses")
        if isinstance(ir, list):
            return ir
    return None


def _batch_responses_file(job: dict):
    for container in (job.get("response") or {}, job.get("dest") or {}, job.get("output") or {}, job):
        if isinstance(container, dict):
            rf = container.get("responsesFile") or container.get("fileName")
            if isinstance(rf, str) and rf:
                return rf
    return None


def _download_batch_file(name: str) -> list:
    key = os.environ.get("GEMINI_API_KEY")
    url = "%s/download/v1beta/%s:download?alt=media" % (GEMINI_BASE, name)
    req = urllib.request.Request(url, headers={"x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=600) as r:
        raw = r.read().decode("utf-8", errors="replace")
    rows = []
    for line in raw.splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _resp_text_usage(resp: dict):
    usage = resp.get("usageMetadata") or {}
    in_tok = int(usage.get("promptTokenCount") or 0)
    out_tok = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
    cand = (resp.get("candidates") or [{}])[0]
    text = "".join(
        p.get("text", "")
        for p in (cand.get("content") or {}).get("parts") or []
        if not p.get("thought")
    )
    finish = cand.get("finishReason")
    return text, in_tok, out_tok, resp.get("modelVersion"), finish


def _atomic_json(path: str, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _pass1_cached_ok(path: str) -> bool:
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return bool(d.get("json_ok")) and isinstance(d.get("parsed"), dict)
    except Exception:
        return False


def step_transcribe_batch(args, manifest):
    backend_name = args.backend
    provider, model_id, extra_cfg, (p_in, p_out) = BACKENDS[backend_name]
    if provider != "gemini":
        raise SystemExit("--batch is only supported for Gemini backends (gemini-flash, gemini-flash-lite)")
    discount = float(args.batch_discount)
    raw_dir = os.path.join(args.out, "raw", backend_name)
    os.makedirs(raw_dir, exist_ok=True)
    api_dir = os.path.join(args.out, "api_images")
    cost_log_path = os.path.join(args.out, "cost_log.json")
    state_path = os.path.join(args.out, "batch_jobs.json")
    pages = manifest["pages"]
    page_by_num = {p["page_num"]: p for p in pages}
    parish, cote = manifest["parish"], manifest["cote"]

    state = {"jobs": []}
    if os.path.exists(state_path):
        try:
            with open(state_path, encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = {"jobs": []}

    def save_state():
        _atomic_json(state_path, state)

    def prompt_for(page):
        return PRIMARY_PROMPT.format(
            parish=parish, cote=cote, year_label=page["year_label"],
            page_in_year=page["page_in_year"], total_pages_in_year=page["total_pages_in_year"],
            century_hint=century_hint(page["year_label"]), schema=SCHEMA_BLOCK,
        )

    print("\n=== STEP 3 (BATCH): Pass 1 %s via Gemini Batch API (%d pages, price x%.2f) ==="
          % (backend_name, len(pages), discount), flush=True)

    # Pages still pending inside previously submitted, not-yet-collected jobs
    inflight = set()
    for j in state["jobs"]:
        if not j.get("collected"):
            inflight.update(j.get("pages") or [])
    if inflight:
        print("  Resuming %d unfinished batch job(s) covering %d pages (no re-submit)"
              % (sum(1 for j in state["jobs"] if not j.get("collected")), len(inflight)), flush=True)

    todo = []
    cached = 0
    for p in pages:
        pnum = p["page_num"]
        if pnum in inflight:
            continue
        if not args.force and _pass1_cached_ok(os.path.join(raw_dir, "p%04d.json" % pnum)):
            cached += 1
            continue
        if not os.path.exists(os.path.join(api_dir, p["image_filename"])):
            print("  [p%04d] missing API image, skipped" % pnum, flush=True)
            continue
        todo.append(p)
    print("  cached=%d inflight=%d to_submit=%d" % (cached, len(inflight), len(todo)), flush=True)

    # Chunk by estimated request size (base64 inflates by ~4/3); inline batches must stay < 20 MB.
    max_bytes = int(args.batch_max_mb * 1024 * 1024)
    chunks, cur, cur_size = [], [], 0
    for p in todo:
        sz = int(os.path.getsize(os.path.join(api_dir, p["image_filename"])) * 4 / 3) + len(prompt_for(p)) + 500
        if cur and (cur_size + sz > max_bytes or len(cur) >= args.batch_max_pages):
            chunks.append(cur)
            cur, cur_size = [], 0
        cur.append(p)
        cur_size += sz
    if cur:
        chunks.append(cur)

    if args.batch_dry_run:
        print("  DRY RUN: would submit %d batch job(s): %s" % (
            len(chunks), [len(c) for c in chunks]), flush=True)
        est_pages = len(todo)
        return {"dry_run": True, "jobs_to_submit": len(chunks), "pages_to_submit": est_pages}

    for ci, chunk in enumerate(chunks):
        reqs = []
        for p in chunk:
            body = gemini_generate_body(extra_cfg, prompt_for(p), os.path.join(api_dir, p["image_filename"]))
            reqs.append({"request": body, "metadata": {"key": "p%04d" % p["page_num"]}})
        payload = {"batch": {"display_name": "banq-%s-%s" % (backend_name, datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")),
                             "input_config": {"requests": {"requests": reqs}}}}
        resp = _gemini_request("POST", "%s/v1beta/models/%s:batchGenerateContent" % (GEMINI_BASE, model_id), payload)
        name = _batch_name_of(resp)
        if not name:
            raise RuntimeError("Batch submit returned no job name: %s" % json.dumps(resp)[:400])
        state["jobs"].append({
            "name": name, "backend": backend_name, "model_id": model_id,
            "pages": [p["page_num"] for p in chunk],
            "submitted_at": datetime.now(timezone.utc).isoformat(),
            "state": _batch_state_of(resp) or "JOB_STATE_PENDING", "collected": False,
        })
        save_state()
        print("  submitted %s (%d pages)" % (name, len(chunk)), flush=True)

    # Poll + collect
    t0 = time.time()
    totals = {"ok": 0, "failed": 0, "usd": 0.0}
    failed_pages = []
    while True:
        pending = [j for j in state["jobs"] if not j.get("collected") and j.get("backend") == backend_name]
        if not pending:
            break
        for j in pending:
            try:
                job = _gemini_request("GET", "%s/v1beta/%s" % (GEMINI_BASE, j["name"]))
            except Exception as e:
                print("  poll error %s: %s" % (j["name"], str(e)[:200]), flush=True)
                continue
            st = _batch_state_of(job)
            j["state"] = st or j.get("state")
            done = bool(job.get("done")) or st in BATCH_TERMINAL
            if not done:
                continue
            if st in BATCH_OK or (job.get("done") and not job.get("error") and st not in BATCH_TERMINAL):
                items = _batch_inline_responses(job)
                if items is None:
                    rf = _batch_responses_file(job)
                    items = _download_batch_file(rf) if rf else []
                by_key = {}
                for idx, it in enumerate(items):
                    k = ((it.get("metadata") or {}).get("key")) or it.get("key")
                    if not k and idx < len(j["pages"]):
                        k = "p%04d" % j["pages"][idx]
                    by_key[k] = it
                for pnum in j["pages"]:
                    page = page_by_num.get(pnum)
                    it = by_key.get("p%04d" % pnum)
                    if page is None or it is None or it.get("error") or not isinstance(it.get("response"), dict):
                        failed_pages.append((pnum, json.dumps((it or {}).get("error") or "no response")[:200]))
                        totals["failed"] += 1
                        continue
                    text, in_tok, out_tok, mv, finish = _resp_text_usage(it["response"])
                    usd = (in_tok * p_in + out_tok * p_out) / 1_000_000.0 * discount
                    log_cost(cost_log_path, {
                        "ts": datetime.now(timezone.utc).isoformat(), "pass": "pass1", "page_num": pnum,
                        "year_label": page["year_label"], "provider": "gemini", "backend": backend_name,
                        "model": mv or model_id, "input_tokens": in_tok, "output_tokens": out_tok,
                        "usd": round(usd, 6), "batch": True, "batch_job": j["name"], "latency_s": None,
                    })
                    totals["usd"] += usd
                    try:
                        parsed = extract_json(text)
                        if not isinstance(parsed, dict):
                            raise ValueError("not an object")
                    except Exception as e:
                        failed_pages.append((pnum, "parse: %s finish=%s" % (str(e)[:120], finish)))
                        totals["failed"] += 1
                        continue
                    _atomic_json(os.path.join(raw_dir, "p%04d.json" % pnum), {
                        "page_num": pnum, "year_label": page["year_label"], "image_filename": page["image_filename"],
                        "backend": backend_name, "model": mv or model_id, "batch": True, "batch_job": j["name"],
                        "finish_reason": finish, "input_tokens": in_tok, "output_tokens": out_tok,
                        "usd": round(usd, 6), "json_ok": True, "parsed": parsed,
                    })
                    totals["ok"] += 1
            else:
                err = json.dumps(job.get("error") or st)[:300]
                for pnum in j["pages"]:
                    failed_pages.append((pnum, "job %s: %s" % (st, err)))
                    totals["failed"] += 1
            j["collected"] = True
            j["collected_at"] = datetime.now(timezone.utc).isoformat()
            save_state()
            print("  collected %s state=%s ok_total=%d failed_total=%d" % (j["name"], st, totals["ok"], totals["failed"]), flush=True)
        if any(not j.get("collected") and j.get("backend") == backend_name for j in state["jobs"]):
            if args.batch_no_wait:
                print("  --batch-no-wait: jobs still running; re-run the same command later to poll/collect.", flush=True)
                break
            if args.batch_timeout_min and (time.time() - t0) > args.batch_timeout_min * 60:
                print("  batch timeout reached; re-run later to resume polling.", flush=True)
                break
            time.sleep(max(10, args.batch_poll))
            print("  waiting for batch jobs... (%.0fs elapsed)" % (time.time() - t0), flush=True)

    print("Step 3 (batch) done: collected_ok=%d failed=%d cached=%d batch_usd=$%.4f"
          % (totals["ok"], totals["failed"], cached, totals["usd"]), flush=True)
    if failed_pages:
        print("  Failed pages (re-run transcribe --batch to retry them): %s" % failed_pages[:20], flush=True)
    return {"batch": True, "ok": totals["ok"], "failed": failed_pages, "cached": cached, "usd": round(totals["usd"], 4)}

# ---------------------------------------------------------------------------
# Pass-2 escalation: fresh Claude re-transcription of flagged pages, plus
# random-sample audits (qa --sample N) with a side-by-side Gemini vs Claude report
# ---------------------------------------------------------------------------

COMPARE_FIELDS = [
    "act_type", "event_date_iso", "birth_or_death_date_iso", "subject_given_names", "subject_surname",
    "father_given_names", "father_surname", "mother_given_names", "mother_maiden_surname",
    "spouse_given_names", "spouse_surname", "spouse_father_name", "spouse_mother_name",
]
SURNAME_COMPARE = ("subject_surname", "father_surname", "mother_maiden_surname", "spouse_surname")


def _claude_choice(args, default="claude-sonnet") -> str:
    m = (getattr(args, "model", "") or "").strip()
    if m:
        alias = {"sonnet": "claude-sonnet", "opus": "claude-opus", "claude-sonnet": "claude-sonnet",
                 "claude-opus": "claude-opus"}
        if m not in alias:
            raise SystemExit("--model must be claude-sonnet or claude-opus")
        return alias[m]
    qb = (args.qa_backend or "").strip()
    if qb in ("claude-sonnet", "claude-opus"):
        return qb
    return default


def _align_acts(a1: list, a2: list):
    """Order-preserving Needleman-Wunsch alignment of acts.
    Returns [(i or None, j or None), ...] in page order; None marks an unmatched act."""
    import difflib

    def sim(x, y):
        def r(k):
            return difflib.SequenceMatcher(None, norm_cmp(x.get(k)), norm_cmp(y.get(k))).ratio()
        s = 0.35 * r("subject_given_names") + 0.35 * r("subject_surname") + 0.15 * r("event_date_iso")
        s += 0.15 if norm_cmp(x.get("act_type")) == norm_cmp(y.get("act_type")) else 0.0
        if (x.get("act_type") == "continuation") and (y.get("act_type") == "continuation"):
            s = max(s, 0.8)
        return s

    n, m = len(a1), len(a2)
    GAP = 0.45  # similarity below this is treated as unmatched rather than a pair
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    bt = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        bt[i][0] = "up"
    for j in range(1, m + 1):
        bt[0][j] = "left"
    S = [[sim(a1[i], a2[j]) for j in range(m)] for i in range(n)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            diag = dp[i - 1][j - 1] + S[i - 1][j - 1]
            up = dp[i - 1][j] + GAP * 0.5
            left = dp[i][j - 1] + GAP * 0.5
            best = max(diag, up, left)
            dp[i][j] = best
            bt[i][j] = "diag" if best == diag else ("up" if best == up else "left")
    pairs = []
    i, j = n, m
    while i > 0 or j > 0:
        mv = bt[i][j]
        if mv == "diag":
            if S[i - 1][j - 1] >= GAP:
                pairs.append((i - 1, j - 1))
            else:
                pairs.append((i - 1, None))
                pairs.append((None, j - 1))
            i, j = i - 1, j - 1
        elif mv == "up":
            pairs.append((i - 1, None))
            i -= 1
        else:
            pairs.append((None, j - 1))
            j -= 1
    pairs.reverse()
    # present matched/unmatched Gemini acts in Gemini order, unmatched Claude acts near their position
    return pairs


def compare_page(g_parsed: dict, c_parsed: dict) -> dict:
    ga = [a for a in (g_parsed or {}).get("acts") or [] if isinstance(a, dict)]
    ca = [a for a in (c_parsed or {}).get("acts") or [] if isinstance(a, dict)]
    diffs = []
    only_g, only_c = [], []
    for i, j in _align_acts(ga, ca):
        if i is None:
            only_c.append({"claude_act": j + 1, "act_type": ca[j].get("act_type"),
                           "summary": "%s %s %s" % (ca[j].get("event_date_iso") or "", ca[j].get("subject_given_names") or "",
                                                    ca[j].get("subject_surname") or "")})
            continue
        if j is None:
            only_g.append({"gemini_act": i + 1, "act_type": ga[i].get("act_type"),
                           "summary": "%s %s %s" % (ga[i].get("event_date_iso") or "", ga[i].get("subject_given_names") or "",
                                                    ga[i].get("subject_surname") or "")})
            continue
        for k in COMPARE_FIELDS:
            x, y = ga[i].get(k), ca[j].get(k)
            if norm_cmp(x) == norm_cmp(y):
                continue
            if k in SURNAME_COMPARE and _letters(x) == _letters(y):
                continue
            kind = "spelling_variant" if (k in SURNAME_COMPARE and surnames_compatible(x, y)) else "difference"
            if _is_missing(x) and not _is_missing(y):
                kind = "gemini_missing"
            elif _is_missing(y) and not _is_missing(x):
                kind = "claude_missing"
            diffs.append({"gemini_act": i + 1, "claude_act": j + 1, "field": k,
                          "gemini": x, "claude": y, "kind": kind})
    return {
        "gemini_acts": len(ga), "claude_acts": len(ca),
        "acts_only_in_gemini": only_g, "acts_only_in_claude": only_c,
        "field_differences": diffs,
        "changed": bool(diffs or only_g or only_c),
    }


def _escalation_prompt(mode: str, manifest: dict, page: dict, p1: dict) -> str:
    common = dict(
        parish=manifest["parish"], cote=manifest["cote"], year_label=page["year_label"],
        page_in_year=page["page_in_year"], total_pages_in_year=page["total_pages_in_year"],
        century_hint=century_hint(page["year_label"]), schema=SCHEMA_BLOCK,
    )
    if mode == "review":
        return QA_PROMPT.format(draft_json=json.dumps((p1 or {}).get("parsed") or {}, ensure_ascii=False, indent=1), **common)
    return PRIMARY_PROMPT.format(**common)


def _est_cost(backend: str, mode: str) -> float:
    if mode == "review":
        return 0.061 if backend == "claude-sonnet" else 0.099
    return 0.040 if backend == "claude-sonnet" else 0.085


def _run_claude_pages(args, manifest, items, out_subdir: str, pass_label: str, mode: str, backend: str) -> dict:
    """Run Claude on a list of (page, p1) items, caching to raw/<out_subdir>/pNNNN.json. Budget-capped."""
    out_dir = os.path.join(args.out, "raw", out_subdir)
    api_dir = os.path.join(args.out, "api_images")
    cost_log_path = os.path.join(args.out, "cost_log.json")
    budget = float(args.qa_budget)
    already = sum_logged_cost(cost_log_path, pass_name=pass_label)
    state = {"spent": already, "budget_hit": False}
    lock = threading.Lock()

    todo, cached = [], 0
    for page, p1 in items:
        path = os.path.join(out_dir, "p%04d.json" % page["page_num"])
        if not args.force and _pass1_cached_ok(path):
            cached += 1
        else:
            todo.append((page, p1))
    est = _est_cost(backend, mode)
    print("  %s: %d pages (%d cached, %d to run) with %s, mode=%s; est ~$%.2f; budget $%.2f (spent on '%s' so far $%.2f)"
          % (pass_label, len(items), cached, len(todo), backend, mode, est * len(todo), budget, pass_label, already), flush=True)
    if args.dry_run:
        print("  (dry run: no API calls made, nothing written)", flush=True)
        return {"dry_run": True, "pages": len(items), "cached": cached, "to_run": len(todo),
                "estimated_usd": round(est * len(todo), 2)}
    os.makedirs(out_dir, exist_ok=True)

    def work(item):
        page, p1 = item
        pnum = page["page_num"]
        path = os.path.join(out_dir, "p%04d.json" % pnum)
        with lock:
            if state["spent"] >= budget:
                state["budget_hit"] = True
                return {"page_num": pnum, "ok": False, "error": "budget_cap_reached"}
        img_path = os.path.join(api_dir, page["image_filename"])
        if not os.path.exists(img_path):
            return {"page_num": pnum, "ok": False, "error": "missing_image"}
        prompt = _escalation_prompt(mode, manifest, page, p1)
        last_err = ""
        for _ in range(2):
            try:
                res = run_single_inference(backend, prompt, img_path)
                with lock:
                    state["spent"] += res["usd"]
                log_cost(cost_log_path, {
                    "ts": datetime.now(timezone.utc).isoformat(), "pass": pass_label, "page_num": pnum,
                    "year_label": page["year_label"], "provider": res["provider"], "backend": backend,
                    "model": res["model"], "mode": mode, "input_tokens": res["input_tokens"],
                    "output_tokens": res["output_tokens"], "usd": res["usd"], "latency_s": res["latency_s"],
                })
                parsed = extract_json(res["text"])
                _atomic_json(path, {
                    "page_num": pnum, "year_label": page["year_label"], "image_filename": page["image_filename"],
                    "backend": backend, "model": res["model"], "mode": mode,
                    "pass1_model": (p1 or {}).get("model"), "latency_s": res["latency_s"],
                    "input_tokens": res["input_tokens"], "output_tokens": res["output_tokens"],
                    "usd": res["usd"], "json_ok": True, "parsed": parsed,
                })
                return {"page_num": pnum, "ok": True, "usd": res["usd"]}
            except Exception as e:
                last_err = str(e)[:300]
                time.sleep(3)
        return {"page_num": pnum, "ok": False, "error": last_err}

    ok, failed = 0, []
    workers = min(5, max(2, args.qa_workers))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed({ex.submit(work, it): it for it in todo}):
            r = fut.result()
            if r["ok"]:
                ok += 1
            else:
                failed.append((r["page_num"], r.get("error")))
    print("  %s done: ok=%d cached=%d failed=%d total_usd=$%.4f%s" % (
        pass_label, ok, cached, len(failed), state["spent"], " (budget cap hit)" if state["budget_hit"] else ""), flush=True)
    if failed:
        print("  failures: %s" % failed[:20], flush=True)
    return {"ok": ok, "cached": cached, "failed": failed, "spent": round(state["spent"], 4), "dir": out_dir}


def _content_pass1_items(args, manifest):
    p1_dir = os.path.join(args.out, "raw", args.backend)
    items = []
    for p in manifest["pages"]:
        path = os.path.join(p1_dir, "p%04d.json" % p["page_num"])
        if not _pass1_cached_ok(path):
            continue
        with open(path, encoding="utf-8") as f:
            p1 = json.load(f)
        if is_content_page(p1.get("parsed")):
            items.append((p, p1))
    return items


def step_escalation(args, manifest):
    """qa step in the Gemini-only workflow: Claude re-transcribes flagged pages (fresh by default)."""
    mode = args.mode
    backend = _claude_choice(args)
    if args.sample:
        return step_sample_audit(args, manifest, backend)

    rep = compute_page_flags(args.out, manifest, args.backend, **flag_kwargs(args))
    print_flag_report(rep, show_pages=True)
    if args.all_pages:
        items = _content_pass1_items(args, manifest)
        why = "all content pages (--all-pages)"
    else:
        flagged = {r["page_num"] for r in rep["pages"] if r["flagged"]}
        p1_dir = os.path.join(args.out, "raw", args.backend)
        items = []
        for p in manifest["pages"]:
            if p["page_num"] not in flagged:
                continue
            path = os.path.join(p1_dir, "p%04d.json" % p["page_num"])
            p1 = {}
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        p1 = json.load(f)
                except Exception:
                    p1 = {}
            items.append((p, p1))
        why = "auto-flagged pages"
    print("\n=== STEP 4: Claude escalation on %s (%d pages) ===" % (why, len(items)), flush=True)
    if args.dry_run:
        cached = sum(1 for p, _ in items if not args.force and _pass1_cached_ok(os.path.join(args.out, "raw", "qa", "p%04d.json" % p["page_num"])))
        todo = len(items) - cached
        print("  DRY RUN: %d selected pages; %d already have raw/qa output (would be skipped%s); would send %d pages to %s (mode=%s), est ~$%.2f. No API calls, nothing written."
              % (len(items), cached, " unless --force" if cached else "", todo, backend, mode, _est_cost(backend, mode) * todo), flush=True)
        if cached:
            print("  Fresh-estimate if re-run with --force: ~$%.2f" % (_est_cost(backend, mode) * len(items)), flush=True)
        return {"dry_run": True, "flag_report": rep, "to_run": todo}
    with open(args.flag_report or os.path.join(args.out, "flag_report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, ensure_ascii=False)
    return _run_claude_pages(args, manifest, items, "qa", "qa", mode, backend)


def step_sample_audit(args, manifest, backend):
    import random
    n = int(args.sample)
    items = _content_pass1_items(args, manifest)
    rng = random.Random(args.seed)
    chosen = sorted(rng.sample(items, min(n, len(items))), key=lambda x: x[0]["page_num"])
    rep = compute_page_flags(args.out, manifest, args.backend, **flag_kwargs(args))
    flag_by_page = {r["page_num"]: r for r in rep["pages"]}
    print("\n=== SAMPLE AUDIT: %d random content pages (seed=%s) -> fresh %s ===" % (len(chosen), args.seed, backend), flush=True)
    print("  pages: %s" % ", ".join("p%04d%s" % (p["page_num"], "*" if flag_by_page.get(p["page_num"], {}).get("flagged") else "")
                                     for p, _ in chosen) + "   (* = auto-flagged)", flush=True)
    run = _run_claude_pages(args, manifest, chosen, "qa_sample", "qa_sample", "fresh", backend)
    if args.dry_run:
        return run

    rows = []
    sample_dir = os.path.join(args.out, "raw", "qa_sample")
    for page, p1 in chosen:
        cp = os.path.join(sample_dir, "p%04d.json" % page["page_num"])
        if not _pass1_cached_ok(cp):
            continue
        with open(cp, encoding="utf-8") as f:
            c = json.load(f)
        cmp_ = compare_page(p1.get("parsed") or {}, c.get("parsed") or {})
        fr = flag_by_page.get(page["page_num"], {})
        rows.append({
            "page_num": page["page_num"], "year_label": page["year_label"], "image_filename": page["image_filename"],
            "auto_flagged": bool(fr.get("flagged")), "flag_reasons": fr.get("reasons", []),
            "claude_model": c.get("model"), **cmp_,
        })
    n_cmp = len(rows)
    changed = [r for r in rows if r["changed"]]
    field_counts = Counter(d["field"] for r in rows for d in r["field_differences"])
    kind_counts = Counter(d["kind"] for r in rows for d in r["field_differences"])
    flagged_changed = sum(1 for r in changed if r["auto_flagged"])
    unflagged_changed = len(changed) - flagged_changed
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "pass1_backend": args.backend, "claude_backend": backend, "seed": args.seed,
        "sample_requested": n, "pages_compared": n_cmp,
        "pages_with_differences": len(changed),
        "pages_with_differences_pct": round(100.0 * len(changed) / n_cmp, 1) if n_cmp else 0.0,
        "changed_pages_auto_flagged": flagged_changed,
        "changed_pages_not_auto_flagged": unflagged_changed,
        "acts_only_in_claude_total": sum(len(r["acts_only_in_claude"]) for r in rows),
        "acts_only_in_gemini_total": sum(len(r["acts_only_in_gemini"]) for r in rows),
        "field_difference_counts": dict(field_counts.most_common()),
        "difference_kinds": dict(kind_counts.most_common()),
        "pages": rows,
    }
    base = args.sample_report or os.path.join(args.out, "qa_sample_report")
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
    md = ["# Sample audit: Gemini Pass-1 vs fresh Claude re-transcription", "",
          "- Pass-1 backend: %s; Claude: %s; seed: %s" % (args.backend, backend, args.seed),
          "- Pages compared: **%d**; pages with differences: **%d** (%.1f%%)" % (n_cmp, len(changed), report["pages_with_differences_pct"]),
          "- Of the pages with differences, auto-flagged: %d; NOT auto-flagged (missed by flagger): %d" % (flagged_changed, unflagged_changed),
          "- Acts only found by Claude: %d; acts only in Gemini: %d" % (report["acts_only_in_claude_total"], report["acts_only_in_gemini_total"]),
          "- Field differences by field: %s" % json.dumps(report["field_difference_counts"]),
          "- Difference kinds: %s" % json.dumps(report["difference_kinds"]),
          "- Note: differences are disagreements, not proven Gemini errors; check the scan where it matters.", ""]
    for r in rows:
        md.append("## Page p%04d (%s) %s%s" % (r["page_num"], r["year_label"], "- CHANGED" if r["changed"] else "- identical on compared fields",
                                              " - auto-flagged: " + ", ".join(r["flag_reasons"]) if r["auto_flagged"] else ""))
        md.append("")
        md.append("Acts: Gemini %d, Claude %d. Image: %s" % (r["gemini_acts"], r["claude_acts"], r["image_filename"]))
        md.append("")
        if r["field_differences"]:
            md.append("| Gemini act | Claude act | Field | Gemini | Claude | Kind |")
            md.append("|---|---|---|---|---|---|")
            for d in r["field_differences"]:
                md.append("| %d | %d | %s | %s | %s | %s |" % (d["gemini_act"], d["claude_act"], d["field"],
                                                           str(d["gemini"] or "").replace("|", "/"),
                                                           str(d["claude"] or "").replace("|", "/"), d["kind"]))
            md.append("")
        for a in r["acts_only_in_claude"]:
            md.append("- Act only in Claude (Gemini missed?): Claude act %d: %s %s" % (a["claude_act"], a["act_type"], a["summary"]))
        for a in r["acts_only_in_gemini"]:
            md.append("- Act only in Gemini (Claude missed / extra?): Gemini act %d: %s %s" % (a["gemini_act"], a["act_type"], a["summary"]))
        if r["acts_only_in_claude"] or r["acts_only_in_gemini"]:
            md.append("")
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("  Sample report: %d/%d pages differ (flagger caught %d, missed %d). Wrote %s.json / .md"
          % (len(changed), n_cmp, flagged_changed, unflagged_changed, base), flush=True)
    return report


# ---------------------------------------------------------------------------
# Main CLI
# ---------------------------------------------------------------------------

def _add_common_args(ap, sub=False):
    """Shared pipeline arguments (top-level parser and each subcommand)."""
    d = (lambda v: argparse.SUPPRESS) if sub else (lambda v: v)
    req = False  # validated manually in main() so options may follow a subcommand
    ap.add_argument("--notice-tree", required=req, default=d(None), help="Path to BAnQ notice_treeview JSON or parsed units JSON")
    ap.add_argument("--cote", required=req, default=d(None), help="BAnQ cote, e.g. 04T,CE401,S13")
    ap.add_argument("--parish", default=d(""), help="Parish display name (auto-filled for known cotes)")
    ap.add_argument("--slug", default=d(""), help="Short parish slug prefix for record IDs (e.g. nicolet)")
    ap.add_argument("--base-notice-id", type=int, default=d(0), help="First leaf BAnQ notice ID (e.g. 4425367 for Nicolet)")
    ap.add_argument("--years", required=req, default=d(None), help="Year range YYYY-YYYY (or single YYYY)")
    ap.add_argument("--out", required=req, default=d(None), help="Output working directory")
    ap.add_argument("--backend", default=d("gemini-flash"), choices=sorted(BACKENDS.keys()),
                    help="Pass-1 backend (default gemini-flash = gemini-3.8-flash)")
    ap.add_argument("--qa-backend", default=d("none"),
                    help="Legacy: Claude QA backend. With --step all, QA runs only if set to claude-opus/claude-sonnet")
    ap.add_argument("--qa-budget", type=float, default=d(35.0), help="Hard USD budget cap for Claude QA / escalation")
    ap.add_argument("--workers", type=int, default=d(10), help="Concurrency for Pass-1 API calls")
    ap.add_argument("--qa-workers", type=int, default=d(4), help="Concurrency for Pass-2 QA calls")
    ap.add_argument("--dl-workers", type=int, default=d(4), help="Concurrency for IIIF downloads")
    ap.add_argument("--sleep", type=float, default=d(8.5), help="Polite sleep (seconds) between BAnQ notice fetches")
    ap.add_argument("--max-edge", type=int, default=d(2400), help="Max pixel edge for API images")
    ap.add_argument("--include-indexes", action="store_true", default=d(False), help="Include index-only register units")
    ap.add_argument("--force", action="store_true", default=d(False), help="Force re-run of cached API calls")
    # Gemini batch
    ap.add_argument("--batch", action="store_true", default=d(False),
                    help="Pass 1 via Gemini Batch API (~50%% price); job ids checkpointed in <out>/batch_jobs.json")
    ap.add_argument("--batch-dry-run", action="store_true", default=d(False), help="With --batch: show planned jobs only")
    ap.add_argument("--batch-no-wait", action="store_true", default=d(False), help="With --batch: submit and exit; re-run later to poll")
    ap.add_argument("--batch-poll", type=int, default=d(60), help="Seconds between batch status polls (default 60)")
    ap.add_argument("--batch-timeout-min", type=float, default=d(0), help="Stop polling after N minutes (0 = no limit); resume later")
    ap.add_argument("--batch-max-mb", type=float, default=d(18.0), help="Max inline batch request size in MB (<20)")
    ap.add_argument("--batch-max-pages", type=int, default=d(100), help="Max pages per batch job")
    ap.add_argument("--batch-discount", type=float, default=d(0.5), help="Batch price multiplier for cost_log (default 0.5)")
    # escalation / flagger
    ap.add_argument("--mode", choices=["fresh", "review"], default=d("fresh"),
                    help="qa mode: fresh = Claude re-transcribes from the image alone (default); review = old Gemini-draft QA")
    ap.add_argument("--model", default=d(""), help="Claude model for escalation: claude-sonnet (default) or claude-opus")
    ap.add_argument("--dry-run", action="store_true", default=d(False), help="flag/qa: report only; no API calls, no writes")
    ap.add_argument("--min-flag-score", type=int, default=d(2), help="Flag a page when summed reason weights >= this (default 2)")
    ap.add_argument("--flag-reasons", default=d(""),
                    help="Comma-separated subset of reasons to use: " + ",".join(FLAG_REASONS))
    ap.add_argument("--missing-share", type=float, default=d(0.34),
                    help="missing_fields fires when this share of expected name fields is empty (default 0.34)")
    ap.add_argument("--year-tolerance", type=int, default=d(1), help="Year tolerance for date_out_of_range (default 1)")
    ap.add_argument("--flag-report", default=d(""), help="Path for flag_report.json (default <out>/flag_report.json)")
    ap.add_argument("--all-pages", action="store_true", default=d(False), help="qa: escalate every content page, not just flagged")
    ap.add_argument("--sample", type=int, default=d(0), help="qa: random-sample audit of N content pages with fresh Claude")
    ap.add_argument("--seed", type=int, default=d(0), help="Random seed for --sample")
    ap.add_argument("--sample-report", default=d(""), help="Basename for sample report (default <out>/qa_sample_report)")
    ap.add_argument("--legacy-qa", action="store_true", default=d(False),
                    help="qa: run the old all-content-pages Gemini-assisted QA (review mode, Opus/Sonnet budget split)")


SUBCOMMANDS = ["fetch", "download", "transcribe", "flag", "qa", "export"]


def build_parser():
    ap = argparse.ArgumentParser(
        description="BAnQ Quebec parish register digitization pipeline (Gemini-only Pass 1 by default)",
        epilog="Subcommands: banq_digitize.py <fetch|download|transcribe|flag|qa|export> [options]. "
               "Legacy form --step <step> still works.",
    )
    _add_common_args(ap, sub=False)
    ap.add_argument(
        "--step",
        default="all",
        choices=["all", "fetch", "download", "transcribe", "flag", "qa", "export"],
        help="Run all steps or a single step (legacy form)",
    )
    sp = ap.add_subparsers(dest="command")
    for name in SUBCOMMANDS:
        p = sp.add_parser(name, help="%s step" % name)
        _add_common_args(p, sub=True)
    return ap


def main():
    ap = build_parser()
    args = ap.parse_args()
    if args.command:
        if args.step != "all":
            raise SystemExit("Use either a subcommand or --step, not both")
        args.step = args.command
    for req in ("notice_tree", "cote", "years", "out"):
        if not getattr(args, req):
            raise SystemExit("--%s is required" % req.replace("_", "-"))

    os.makedirs(args.out, exist_ok=True)
    known = KNOWN_PARISHES.get(args.cote, {})
    parish_name = args.parish or known.get("parish") or args.cote
    slug = args.slug or known.get("slug") or re.sub(r"[^a-z0-9]+", "", args.cote.lower())
    base_notice_id = args.base_notice_id or known.get("base_notice_id", 0)

    y_start, y_end = parse_years_arg(args.years)
    all_units = parse_notice_tree(args.notice_tree)
    target_units = [
        u for u in all_units
        if u["y0"] >= y_start and u["y0"] <= y_end
        and (args.include_indexes or u["kind"] != "index")
    ]
    print(
        f"Pipeline: {parish_name} ({args.cote}), years {y_start}-{y_end}, "
        f"{len(target_units)} target units (include_indexes={args.include_indexes})",
        flush=True,
    )

    manifest_path = os.path.join(args.out, "units_manifest.json")
    if args.step in ("all", "fetch"):
        manifest = step_fetch_manifest(args, target_units, parish_name, base_notice_id)
    else:
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)

    if args.step in ("all", "download"):
        step_download_images(args, manifest)

    if args.step in ("all", "transcribe"):
        if args.batch:
            step_transcribe_batch(args, manifest)
        else:
            step_transcribe_primary(args, manifest)

    if args.step == "flag":
        step_flag(args, manifest)

    if args.step in ("all", "qa"):
        if args.step == "all":
            # Gemini-only by default: the full pipeline never calls Claude unless --qa-backend is set.
            if args.qa_backend and args.qa_backend.lower() != "none":
                if args.legacy_qa:
                    step_qa_pass(args, manifest)
                else:
                    step_escalation(args, manifest)
        elif args.legacy_qa or (args.mode == "review" and not args.sample and args.qa_backend == "claude-opus" and not args.model):
            step_qa_pass(args, manifest)
        else:
            step_escalation(args, manifest)

    if args.step in ("all", "export"):
        step_export(args, manifest, slug)


if __name__ == "__main__":
    main()
