# Digitized Historical Quebec Birth, Marriage, and Burial (BMS) Parish Records

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25490323.svg)](https://doi.org/10.5281/zenodo.25490323)

**Open, machine-digitized transcriptions of historical Quebec Catholic parish registers (baptisms, marriages, burials), unified into one cross-parish, searchable dataset.** Prepared for genealogists, historians, and demographers.

**🔎 Search all parishes at once: <https://nboaknin.github.io/quebec-parish-records/>**

> **Français :** Voir [`README.fr.md`](README.fr.md) pour la documentation complète en français.

The search page needs no account and works in any modern browser. It searches every included parish together, ignores accents (`Cote` finds `Côté`), and links every result to its original page scan on BAnQ.

## Parishes & Years Covered

This table is regenerated automatically by `scripts/build_index.py` whenever a register is added. Parish names link to the BAnQ Numérique notice.

<!-- COVERAGE_TABLE_START -->
| Parish | Judicial district | BAnQ cote | Years | Records | B | M | S | Other | Pages | Folder |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [Saint-Jean-Baptiste-de-Nicolet](https://numerique.banq.qc.ca/patrimoine/details/52327/4425367) | Trois-Rivières | `04T,CE401,S13` | 1718–1740 | 202 | 131 | 20 | 39 | 12 | 78 | [`parishes/nicolet/1718-1740`](parishes/nicolet/1718-1740/) |
| [Saint-Jean-Baptiste-de-Nicolet](https://numerique.banq.qc.ca/patrimoine/details/52327/4425388) | Trois-Rivières | `04T,CE401,S13` | 1741–1799 | 4,225 | 2,572 | 422 | 1,155 | 76 | 704 | [`parishes/nicolet/1741-1799`](parishes/nicolet/1741-1799/) |
| [Saint-Joseph-de-la-Rivière-des-Prairies](https://numerique.banq.qc.ca/patrimoine/details/52327/3903129) | Montréal | `06M,CE601,S40` | 1788 | 38 | 13 | 5 | 18 | 2 | 7 | [`parishes/riviere-des-prairies/1788`](parishes/riviere-des-prairies/1788/) |
| [Saint-Jean-Baptiste-de-Nicolet](https://numerique.banq.qc.ca/patrimoine/details/52327/4429073) | Trois-Rivières | `04T,CE401,S13` | 1800–1849 | 12,508 | 7,785 | 1,211 | 3,445 | 67 | 2,026 | [`parishes/nicolet/1800-1849`](parishes/nicolet/1800-1849/) |
| [Saint-Frédéric-de-Drummondville](https://numerique.banq.qc.ca/patrimoine/details/52327/4432482) | Arthabaska | `04T,CE403,S8` | 1817–1829 | 523 | 412 | 40 | 58 | 13 | 83 | [`parishes/drummondville/1817-1829`](parishes/drummondville/1817-1829/) |
| [Saint-Frédéric-de-Drummondville](https://numerique.banq.qc.ca/patrimoine/details/52327/4432518) | Arthabaska | `04T,CE403,S8` | 1835 | 118 | 83 | 13 | 20 | 2 | 22 | [`parishes/drummondville/1835`](parishes/drummondville/1835/) |
| [La Visitation-de-la-Bienheureuse-Vierge-Marie du Sault-au-Récollet](https://numerique.banq.qc.ca/patrimoine/details/52327/4445131) | Montréal | `06M,CE601,S4` | 1876 | 219 | 127 | 19 | 72 | 1 | 35 | [`parishes/sault-au-recollet/1876`](parishes/sault-au-recollet/1876/) |
| [Saint-Enfant-Jésus-de-la-Pointe-aux-Trembles](https://numerique.banq.qc.ca/patrimoine/details/52327/4445207) | Montréal | `06M,CE601,S5` | 1876 | 82 | 31 | 5 | 45 | 1 | 13 | [`parishes/pointe-aux-trembles/1876`](parishes/pointe-aux-trembles/1876/) |
| [Notre-Dame-de-Montréal](https://numerique.banq.qc.ca/patrimoine/details/52327/4447071) | Montréal | `06M,CE601,S51` | 1878 | 1,179 | 1,178 | 0 | 0 | 1 | 236 | [`parishes/montreal-notre-dame/1878-baptisms`](parishes/montreal-notre-dame/1878-baptisms/) |
| [L'Immaculée-Conception-de-Saint-Ours](https://numerique.banq.qc.ca/patrimoine/details/52327/3912250) | Richelieu | `06M,CE603,S6` | 1881 | 159 | 85 | 19 | 51 | 4 | 32 | [`parishes/saint-ours/1881`](parishes/saint-ours/1881/) |
| **Total (10 register units, 7 parishes)** | | | **1718–1881** | **19,253** | **12,417** | **1,754** | **4,903** | **179** | **3,236** | |
<!-- COVERAGE_TABLE_END -->

B = baptisms, M = marriages, S = burials (sépultures). "Other" covers non-act pages transcribed from the registers: opening/closing court certifications, covers, index pages, and struck-through or unidentified entries. "Records" counts every transcribed row, including these.

Machine-readable coverage: [`index/coverage.csv`](index/coverage.csv) · [`index/coverage.json`](index/coverage.json).

## Repository Layout

```
.
├── README.md / README.fr.md     English and French documentation
├── LICENSE                      CC0 1.0 Universal
├── CITATION.cff                 Citation metadata
├── parishes/
│   └── <parish-slug>/<year-range>/
│       ├── metadata.json        Manifest for this register unit
│       ├── README.md            Parish note, BAnQ cote and notice links
│       └── data/
│           ├── records.csv      One row per act, original columns kept intact
│           └── pages_index.csv  One row per digitized BAnQ page
├── index/
│   ├── all_records.csv / .json  Unified cross-parish records
│   ├── coverage.csv / .json     One row per register unit
│   └── surnames.csv             Surname lookup across all parishes
├── docs/                        GitHub Pages search app
│   ├── index.html
│   └── data/records.json, coverage.json
├── scripts/build_index.py       Rebuilds index/, docs/data/ and the coverage tables
├── CONTRIBUTING.md              How to digitize and contribute a parish (EN/FR)
└── tools/                       banq_digitize.py pipeline, requirements and usage guide
```

Each parish can hold several register units (for example `parishes/drummondville/1817-1829/` and `parishes/drummondville/1835/`).

## Unified Data Schema (`index/all_records.csv`)

| Column | Description |
| --- | --- |
| `record_id` | Stable identifier: `<parish-slug>-<year-range>-<sequence>` |
| `parish_slug`, `parish_name` | Parish identifier and full parish name |
| `district` | Judicial district of the civil-status fonds |
| `cote` | BAnQ archival call number |
| `year` | Year of the event (from the ISO event date, else the register year label) |
| `event_type` | `B` baptism, `M` marriage, `S` burial, `C` certification, `other` |
| `act_number` | Act number as written in the margin, when present |
| `event_date` | ISO date of the baptism, marriage, or burial (may be partial, e.g. `1738-02`) |
| `subject_surname`, `subject_given_name`, `subject_full_name` | Child (baptism), groom (marriage), or deceased (burial) |
| `father_name`, `mother_name` | Parents of the subject (groom's parents in marriages) |
| `spouse_name` | Bride (marriage) or spouse of the deceased (burial) |
| `spouse_father_name`, `spouse_mother_name` | Parents of the spouse |
| `godparents_or_witnesses` | Godparents (baptism) or witnesses, as transcribed |
| `officiant` | Officiating priest |
| `notes` | Editorial notes, uncertain readings, deceased-parent flags |
| `page_number` | Page number(s) in the register unit's page index (acts spanning two pages list both) |
| `banq_page_url` | Direct link to the original page scan on BAnQ |
| *supplementary* | `register_unit`, `source_record_id`, `act_type_original`, `year_label`, `event_date_raw`, `secondary_date`, `secondary_date_raw`, `subject_sex`, `subject_age_or_status`, `subject_occupation`, `subject_residence`, `legitimacy`, `father_occupation`, `spouse_status`, `spouse_residence`, `spouse_age`, `margin_notes`, `signed_by`, `raw_excerpt`, `confidence`, `banq_notice_url`, `source_image_filename`, `dataset_path` |

`secondary_date` is the birth date (baptisms) or death date (burials) when recorded. Historical spellings and Quebec *dit* names are preserved as written. The per-register files under `parishes/` keep every original column exactly as transcribed.

### Surname index (`index/surnames.csv`)

One row per distinct surname found as the subject, father, mother, or spouse surname: `surname_normalized` (uppercase, accents removed), `display_variants` (spellings as transcribed), `occurrences` (records containing it), `parishes`, `parish_count`, `min_year`, `max_year`.

## Contribute a Parish

You can digitize another parish or year range with your own API keys and contribute it by pull request.

- [`CONTRIBUTING.md`](CONTRIBUTING.md): the digitization method (Gemini 3.8 Flash pass 1, automatic flagging of messy pages, fresh Claude re-transcription of flagged pages, sample audits), cost benchmarks, BAnQ usage rules, and the pull-request checklist (English and French).
- [`tools/banq_digitize.py`](tools/banq_digitize.py): the resumable command-line pipeline, with a usage guide in [`tools/README.md`](tools/README.md).

## Adding a Register

1. Create `parishes/<parish-slug>/<year-range>/` with `metadata.json`, `data/records.csv`, and `data/pages_index.csv`.
2. Run `python3 scripts/build_index.py` (Python 3, standard library only).

The script detects the source column layout, rebuilds every file in `index/` and `docs/data/`, and refreshes the coverage tables in both READMEs.

## Methodology

Each register page was transcribed from BAnQ's full-resolution scans with vision-language models, followed by targeted high-resolution paleographic review of low-confidence or difficult pages. Acts split across page boundaries were merged into single records. Details for each register are in its folder. These are machine-assisted transcriptions of handwritten manuscripts and may contain reading errors, especially in surnames; always verify critical details against the linked BAnQ scan.

## Source & Attribution

Original registers: **Bibliothèque et Archives nationales du Québec (BAnQ)**, *Cour supérieure. État civil* fonds, available on [BAnQ Numérique](https://numerique.banq.qc.ca/). This repository publishes transcriptions and metadata only. No scan images are redistributed; every record links to its page on BAnQ. Please credit BAnQ for the original documents.

## License

The transcription data and metadata are dedicated to the public domain under **CC0 1.0 Universal** ([`LICENSE`](LICENSE)). Original scans remain hosted by BAnQ and are subject to BAnQ's terms of use.

## Citation

See [`CITATION.cff`](CITATION.cff).
