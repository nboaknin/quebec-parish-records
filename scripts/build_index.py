#!/usr/bin/env python3
"""Build the unified cross-parish index for quebec-parish-records.

Scans parishes/<parish-slug>/<year-range>/metadata.json and data/records.csv,
normalizes every row into one cross-parish schema, and writes:

  index/all_records.csv, index/all_records.json   unified records
  index/coverage.csv, index/coverage.json         one row per register unit
  index/surnames.csv                             surname lookup across parishes
  docs/data/records.json, docs/data/coverage.json compact data for the search app
  README.md, README.fr.md                        coverage tables between markers

Standard library only. Run from anywhere:  python3 scripts/build_index.py

Adding a register: create parishes/<parish-slug>/<year-range>/ with
metadata.json, data/records.csv and data/pages_index.csv, then re-run.
"""
import csv
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARISHES = ROOT / "parishes"
INDEX = ROOT / "index"
DOCS_DATA = ROOT / "docs" / "data"

UNIFIED_COLUMNS = [
    "record_id", "parish_slug", "parish_name", "district", "cote", "year",
    "event_type", "act_number", "event_date", "subject_surname",
    "subject_given_name", "subject_full_name", "father_name", "mother_name",
    "spouse_name", "spouse_father_name", "spouse_mother_name",
    "godparents_or_witnesses", "officiant", "notes", "page_number",
    "banq_page_url",
    # supplementary columns (kept so no transcribed detail is lost)
    "register_unit", "source_record_id", "act_type_original", "year_label",
    "event_date_raw", "secondary_date", "secondary_date_raw", "subject_sex",
    "subject_age_or_status", "subject_occupation", "subject_residence",
    "legitimacy", "father_occupation", "spouse_status", "spouse_residence",
    "spouse_age", "margin_notes",
    "signed_by", "raw_excerpt", "confidence", "banq_notice_url",
    "source_image_filename", "dataset_path",
]

COVERAGE_COLUMNS = [
    "parish_slug", "register_unit", "parish_name", "parish_name_en",
    "municipality", "district", "cote", "years", "year_start", "year_end",
    "total_records", "baptisms", "marriages", "burials", "other", "pages",
    "banq_url", "path",
]

EVENT_MAP = {"baptism": "B", "marriage": "M", "burial": "S", "sepulture": "S",
             "certification": "C"}

REQUIRED_META = ["parish_slug", "parish_name", "district", "cote", "years",
                 "year_start", "year_end"]


def clean(v):
    return (v or "").strip()


def join_name(*parts):
    return " ".join(p for p in (clean(x) for x in parts) if p)


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def norm_surname(s):
    s = strip_accents(clean(s)).upper().replace("\u2019", "'")
    return re.sub(r"\s+", " ", s).strip(" .,;:")


def extract_year(*candidates):
    for c in candidates:
        m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", clean(c))
        if m:
            return m.group(1)
    return ""


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def detect_schema(cols):
    cols = set(cols)
    if "child_surname" in cols or "baptism_date_iso" in cols:
        return "baptisms"
    if "primary_person_surname" in cols:
        return "bms"
    if "subject_surname" in cols:
        return "multiyear"
    raise ValueError("Unknown source schema; columns: %s" % sorted(cols))


def normalize_row(src, schema, meta, seq):
    g = lambda k: clean(src.get(k))
    out = {c: "" for c in UNIFIED_COLUMNS}
    notes = [g("notes")] if g("notes") else []

    if schema == "baptisms":
        given, surname = g("child_given_names"), g("child_surname")
        out["event_date"] = g("baptism_date_iso")
        out["event_date_raw"] = g("baptism_date_raw")
        out["secondary_date"] = g("birth_date_iso")
        out["secondary_date_raw"] = g("birth_date_raw")
        out["subject_sex"] = "" if g("child_sex") == "unknown" else g("child_sex")
        out["legitimacy"] = "" if g("legitimacy") == "unknown" else g("legitimacy")
        out["subject_residence"] = g("father_residence")
        gp = []
        if g("godfather_name"):
            gp.append("Parrain: " + g("godfather_name"))
        if g("godmother_name"):
            gp.append("Marraine: " + g("godmother_name"))
        out["godparents_or_witnesses"] = "; ".join(gp)
        out["page_number"] = g("page_num")
        out["source_image_filename"] = g("image_filename")
        father_surname = g("father_surname")
        mother_surname = g("mother_maiden_surname")
        spouse_surname = ""
    else:
        if schema == "bms":
            given, surname = g("primary_person_given_names"), g("primary_person_surname")
            out["subject_sex"] = "" if g("primary_person_sex") == "unknown" else g("primary_person_sex")
            out["subject_age_or_status"] = g("primary_person_age_or_status")
            out["subject_occupation"] = g("primary_person_occupation")
            out["subject_residence"] = g("primary_person_residence")
            out["spouse_status"] = g("spouse_status")
            out["page_number"] = g("page_num")
            out["source_image_filename"] = g("image_filename")
        else:  # multiyear
            given, surname = g("subject_given_names"), g("subject_surname")
            out["subject_sex"] = "" if g("subject_sex") == "unknown" else g("subject_sex")
            out["subject_age_or_status"] = g("subject_age")
            out["subject_occupation"] = g("subject_occupation")
            out["subject_residence"] = g("subject_residence")
            out["page_number"] = g("source_page_nums")
            out["source_image_filename"] = g("source_image_filenames")
            out["source_record_id"] = g("record_id")
            out["year_label"] = g("year_label")
            out["raw_excerpt"] = g("raw_excerpt")
            if g("father_deceased").lower() == "true":
                notes.append("father recorded as deceased")
            if g("mother_deceased").lower() == "true":
                notes.append("mother recorded as deceased")
            if g("uncertain_words"):
                notes.append("Uncertain readings: " + g("uncertain_words"))
        out["event_date"] = g("event_date_iso")
        out["event_date_raw"] = g("event_date_raw")
        out["secondary_date"] = g("birth_or_death_date_iso")
        out["secondary_date_raw"] = g("birth_or_death_date_raw")
        out["legitimacy"] = g("legitimacy")
        out["godparents_or_witnesses"] = g("witnesses_or_godparents")
        out["spouse_name"] = join_name(g("spouse_given_names"), g("spouse_surname"))
        out["spouse_father_name"] = g("spouse_father_name")
        out["spouse_mother_name"] = g("spouse_mother_name")
        out["spouse_residence"] = g("spouse_residence")
        out["spouse_age"] = g("spouse_age")
        father_surname = g("father_surname")
        mother_surname = g("mother_maiden_surname")
        spouse_surname = g("spouse_surname")

    act_type = g("act_type").lower()
    out["act_type_original"] = act_type
    out["event_type"] = EVENT_MAP.get(act_type, "other")
    out["act_number"] = g("act_number")
    out["subject_given_name"] = given
    out["subject_surname"] = surname
    out["subject_full_name"] = join_name(given, surname)
    out["father_name"] = join_name(g("father_given_names"), father_surname)
    out["mother_name"] = join_name(g("mother_given_names"), mother_surname)
    out["father_occupation"] = g("father_occupation")
    out["officiant"] = g("officiating_priest")
    out["margin_notes"] = g("margin_notes")
    out["signed_by"] = g("signed_by")
    out["confidence"] = g("confidence")
    out["notes"] = " | ".join(notes)

    out["year"] = extract_year(out["event_date"], out["year_label"],
                               out["event_date_raw"], out["secondary_date"],
                               str(meta["year_start"]))
    out["record_id"] = "%s-%s-%04d" % (meta["parish_slug"], meta["_unit"], seq)
    out["parish_slug"] = meta["parish_slug"]
    out["parish_name"] = meta["parish_name"]
    out["district"] = meta["district"]
    out["cote"] = g("cote") or meta["cote"]
    out["register_unit"] = meta["_unit"]
    out["banq_page_url"] = g("source_image_url")
    out["banq_notice_url"] = g("source_page_url")
    out["dataset_path"] = "parishes/%s/%s" % (meta["parish_slug"], meta["_unit"])
    out["_surnames"] = [s for s in (surname, father_surname, mother_surname, spouse_surname) if s]
    return out


def write_csv(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore",
                           lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def write_json(path, obj, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        if compact:
            json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(obj, fh, ensure_ascii=False, indent=1)
        fh.write("\n")


def fmt(n):
    return "{:,}".format(n)


def coverage_table_en(cov, totals):
    lines = ["| Parish | Judicial district | BAnQ cote | Years | Records | B | M | S | Other | Pages | Folder |",
             "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for c in cov:
        lines.append("| [%s](%s) | %s | `%s` | %s | %s | %s | %s | %s | %s | %s | [`%s`](%s/) |" % (
            c["parish_name"], c["banq_url"], c["district"], c["cote"], c["years"].replace("-", "–"),
            fmt(c["total_records"]), fmt(c["baptisms"]), fmt(c["marriages"]),
            fmt(c["burials"]), fmt(c["other"]), fmt(c["pages"]), c["path"], c["path"]))
    lines.append("| **Total (%d register units, %d parishes)** | | | **%s–%s** | **%s** | **%s** | **%s** | **%s** | **%s** | **%s** | |" % (
        len(cov), totals["parishes"], totals["year_start"], totals["year_end"],
        fmt(totals["total_records"]), fmt(totals["baptisms"]), fmt(totals["marriages"]),
        fmt(totals["burials"]), fmt(totals["other"]), fmt(totals["pages"])))
    return "\n".join(lines)


def coverage_table_fr(cov, totals):
    fr = lambda n: fmt(n).replace(",", "\u00a0")
    lines = ["| Paroisse | District judiciaire | Cote BAnQ | Années | Actes | B | M | S | Autres | Pages | Dossier |",
             "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for c in cov:
        lines.append("| [%s](%s) | %s | `%s` | %s | %s | %s | %s | %s | %s | %s | [`%s`](%s/) |" % (
            c["parish_name"], c["banq_url"], c["district"], c["cote"], c["years"].replace("-", "–"),
            fr(c["total_records"]), fr(c["baptisms"]), fr(c["marriages"]),
            fr(c["burials"]), fr(c["other"]), fr(c["pages"]), c["path"], c["path"]))
    lines.append("| **Total (%d unités de registre, %d paroisses)** | | | **%s–%s** | **%s** | **%s** | **%s** | **%s** | **%s** | **%s** | |" % (
        len(cov), totals["parishes"], totals["year_start"], totals["year_end"],
        fr(totals["total_records"]), fr(totals["baptisms"]), fr(totals["marriages"]),
        fr(totals["burials"]), fr(totals["other"]), fr(totals["pages"])))
    return "\n".join(lines)


def update_readme(path, table):
    if not path.exists():
        print("  (skip) %s not found" % path.name)
        return
    text = path.read_text(encoding="utf-8")
    start, end = "<!-- COVERAGE_TABLE_START -->", "<!-- COVERAGE_TABLE_END -->"
    if start not in text or end not in text:
        print("  (warning) coverage markers missing in %s" % path.name)
        return
    pre = text.split(start)[0]
    post = text.split(end, 1)[1]
    path.write_text(pre + start + "\n" + table + "\n" + end + post, encoding="utf-8")


def build_surnames(records):
    groups = {}
    for r in records:
        seen = set()
        for s in r["_surnames"]:
            key = norm_surname(s)
            if not key or key in seen:
                continue
            seen.add(key)
            gp = groups.setdefault(key, {"variants": Counter(), "count": 0,
                                         "parishes": set(), "years": set()})
            gp["variants"][clean(s)] += 1
            gp["count"] += 1
            gp["parishes"].add(r["parish_slug"])
            if r["year"].isdigit():
                gp["years"].add(int(r["year"]))
    rows = []
    for key, gp in groups.items():
        variants = [v for v, _ in sorted(gp["variants"].items(), key=lambda kv: (-kv[1], kv[0]))]
        rows.append({
            "surname_normalized": key,
            "display_variants": "; ".join(variants),
            "occurrences": gp["count"],
            "parishes": "; ".join(sorted(gp["parishes"])),
            "parish_count": len(gp["parishes"]),
            "min_year": min(gp["years"]) if gp["years"] else "",
            "max_year": max(gp["years"]) if gp["years"] else "",
        })
    rows.sort(key=lambda r: (-r["occurrences"], r["surname_normalized"]))
    return rows


def main():
    units = sorted(PARISHES.glob("*/*/metadata.json"))
    if not units:
        print("No parishes/*/*/metadata.json found", file=sys.stderr)
        return 1
    records, coverage, problems = [], [], []
    source_rows_total = 0
    for mpath in units:
        meta = json.loads(mpath.read_text(encoding="utf-8"))
        unit_dir = mpath.parent
        meta["_unit"] = unit_dir.name
        for k in REQUIRED_META:
            if k not in meta:
                problems.append("%s: metadata missing %s" % (unit_dir, k))
        if meta.get("parish_slug") != unit_dir.parent.name:
            problems.append("%s: parish_slug does not match folder" % unit_dir)
        cols, rows = read_csv(unit_dir / meta.get("master_csv", "data/records.csv"))
        schema = detect_schema(cols)
        source_rows_total += len(rows)
        pages_path = unit_dir / meta.get("pages_index_csv", "data/pages_index.csv")
        page_count = len(read_csv(pages_path)[1]) if pages_path.exists() else int(meta.get("page_count", 0))
        counts = Counter()
        for i, src in enumerate(rows, 1):
            rec = normalize_row(src, schema, meta, i)
            counts[rec["event_type"]] += 1
            if not rec["banq_page_url"]:
                problems.append("%s row %d: empty banq_page_url" % (unit_dir.name, i))
            records.append(rec)
        notices = meta.get("banq_notice_urls") or []
        coverage.append({
            "parish_slug": meta["parish_slug"],
            "register_unit": meta["_unit"],
            "parish_name": meta["parish_name"],
            "parish_name_en": meta.get("parish_name_en", meta["parish_name"]),
            "municipality": meta.get("municipality", ""),
            "district": meta["district"],
            "cote": meta["cote"],
            "years": str(meta["years"]),
            "year_start": int(meta["year_start"]),
            "year_end": int(meta["year_end"]),
            "total_records": len(rows),
            "baptisms": counts["B"],
            "marriages": counts["M"],
            "burials": counts["S"],
            "other": counts["C"] + counts["other"],
            "pages": page_count,
            "banq_url": notices[0] if notices else "",
            "banq_notice_urls": notices,
            "path": "parishes/%s/%s" % (meta["parish_slug"], meta["_unit"]),
            "source_schema": schema,
        })

    coverage.sort(key=lambda c: (c["year_start"], c["parish_name_en"].lower()))
    records.sort(key=lambda r: (r["parish_slug"], r["register_unit"], r["record_id"]))

    if len(records) != source_rows_total:
        problems.append("record count mismatch: %d vs %d source rows" % (len(records), source_rows_total))
    dups = [k for k, v in Counter(r["record_id"] for r in records).items() if v > 1]
    if dups:
        problems.append("duplicate record_id: %s" % dups[:5])

    totals = {
        "register_units": len(coverage),
        "parishes": len(set(c["parish_slug"] for c in coverage)),
        "total_records": len(records),
        "baptisms": sum(c["baptisms"] for c in coverage),
        "marriages": sum(c["marriages"] for c in coverage),
        "burials": sum(c["burials"] for c in coverage),
        "other": sum(c["other"] for c in coverage),
        "pages": sum(c["pages"] for c in coverage),
        "year_start": min(c["year_start"] for c in coverage),
        "year_end": max(c["year_end"] for c in coverage),
    }
    surnames = build_surnames(records)
    totals["distinct_surnames"] = len(surnames)

    write_csv(INDEX / "all_records.csv", UNIFIED_COLUMNS, records)
    write_json(INDEX / "all_records.json", {
        "schema": UNIFIED_COLUMNS,
        "totals": totals,
        "records": [{c: r[c] for c in UNIFIED_COLUMNS} for r in records],
    })
    write_csv(INDEX / "coverage.csv", COVERAGE_COLUMNS, coverage)
    write_json(INDEX / "coverage.json", {"totals": totals, "units": coverage})
    write_csv(INDEX / "surnames.csv",
              ["surname_normalized", "display_variants", "occurrences", "parishes",
               "parish_count", "min_year", "max_year"], surnames)

    app_cols = [c for c in UNIFIED_COLUMNS if c != "dataset_path"]
    app_rows = []
    for r in records:
        row = [r[c] for c in app_cols]
        while row and row[-1] == "":
            row.pop()
        app_rows.append(row)
    write_json(DOCS_DATA / "records.json", {"columns": app_cols, "rows": app_rows}, compact=True)
    write_json(DOCS_DATA / "coverage.json", {"totals": totals, "units": coverage}, compact=True)

    update_readme(ROOT / "README.md", coverage_table_en(coverage, totals))
    update_readme(ROOT / "README.fr.md", coverage_table_fr(coverage, totals))

    print("Register units: %d across %d parishes" % (totals["register_units"], totals["parishes"]))
    for c in coverage:
        print("  %-45s %-9s records=%4d B=%4d M=%3d S=%3d other=%2d pages=%3d" % (
            c["path"], c["years"], c["total_records"], c["baptisms"], c["marriages"],
            c["burials"], c["other"], c["pages"]))
    print("Total records: %d (source rows: %d) | B=%d M=%d S=%d other=%d | pages=%d | surnames=%d" % (
        totals["total_records"], source_rows_total, totals["baptisms"], totals["marriages"],
        totals["burials"], totals["other"], totals["pages"], totals["distinct_surnames"]))
    print("Records with empty banq_page_url: %d" % sum(1 for r in records if not r["banq_page_url"]))
    if problems:
        print("PROBLEMS:")
        for p in problems:
            print("  - " + p)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
