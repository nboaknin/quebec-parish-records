# BAnQ Parish Register Digitization Toolkit

`banq_digitize.py` is a resumable Python 3 command-line pipeline that turns a BAnQ Numérique parish register series (état civil: baptisms, marriages, burials) into the CSV files used by this repository. It uses **your own** Gemini and Anthropic API keys, read only from environment variables.

**Default workflow:** Gemini-only Pass 1 → auto-flag messy pages → fresh Claude re-transcription of the flagged pages only → export.

The reasoning, cost benchmarks and contribution rules are in [`../CONTRIBUTING.md`](../CONTRIBUTING.md).

## 1. Setup

```bash
git clone https://github.com/nboaknin/quebec-parish-records.git
cd quebec-parish-records
python3 -m venv .venv && . .venv/bin/activate     # optional
pip install -r tools/requirements.txt             # only Pillow; Python 3.9+
```

You also need the `curl` command-line tool (used by `fetch`) and API keys:

```bash
export GEMINI_API_KEY="paste-your-gemini-key-here"        # required for Pass 1
export ANTHROPIC_API_KEY="paste-your-anthropic-key-here"  # optional: only for qa / escalation
```

The script only calls `os.environ.get("GEMINI_API_KEY")` and `os.environ.get("ANTHROPIC_API_KEY")`. Never write a key into a file in this repository, and never commit `.env` files or working folders that contain them. No vendor SDK is needed: Gemini (online and Batch) and Claude are called over REST.

All working files go into a folder **outside** the repository (for example `../banq-work/`), so scans and caches are never committed.

## 2. Get the parish's notice tree

Each BAnQ register series has a *notice tree* listing its register units (years). Pick any notice of the series on [BAnQ Numérique](https://numerique.banq.qc.ca/) and note its notice ID (the number at the end of `https://numerique.banq.qc.ca/patrimoine/details/52327/<id>`) and its cote (for example `04T,CE401,S13`). Then save the embedded tree once:

```bash
mkdir -p ../banq-work
NOTICE_ID=4425367          # example: first notice of the Nicolet series
curl -sSL -A "Mozilla/5.0" -o ../banq-work/notice.html \
  "https://numerique.banq.qc.ca/patrimoine/details/52327/$NOTICE_ID"
python3 - ../banq-work/notice.html ../banq-work/parish_tree.json <<'PY'
import json, re, sys
html = open(sys.argv[1], encoding="utf-8", errors="ignore").read()
m = re.search(r'<script type="application/json" data-drupal-selector="drupal-settings-json">(.*?)</script>', html, re.S)
tree = json.loads(m.group(1)).get("notice_treeview")
if not tree:
    sys.exit("No notice_treeview found (BAnQ may have returned a bot-check page; wait a minute and retry).")
json.dump(tree, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("saved", sys.argv[2])
PY
```

If BAnQ shows a bot-check page, wait and retry later; please do not hammer the site.

Common options used by every step below:

```bash
COMMON="--notice-tree ../banq-work/parish_tree.json --cote 04T,CE401,S13 --base-notice-id 4425367 --years 1800-1820 --out ../banq-work/nicolet_1800_1820"
```

- `--base-notice-id`: the notice ID of the **first** leaf unit of the series. The script uses it to find each unit's notice politely. It is filled in automatically for a few known cotes; otherwise pass it.
- `--parish` and `--slug`: parish display name and short slug for record IDs (optional for known cotes).
- `--years`: `YYYY-YYYY` or a single `YYYY`.
- Every step can be re-run safely: cached results are reused unless `--force` is given.

## 3. Fetch register metadata (`fetch`)

```bash
python3 tools/banq_digitize.py fetch $COMMON
```

Resolves each register unit one request at a time (default 8.5 s pause, exponential backoff on bot-check pages) and writes `units_manifest.json`.

## 4. Download scans (`download`)

```bash
python3 tools/banq_digitize.py download $COMMON
```

Downloads the full-resolution scans through BAnQ's IIIF image endpoint and caches ~2400 px JPEGs for the models. These images stay in your working folder and must **not** be committed.

## 5. Pass 1 transcription with Gemini (`transcribe`)

Online mode (one request per page, parallel):

```bash
python3 tools/banq_digitize.py transcribe $COMMON
```

Batch mode (Gemini Batch API, about 50% of the online price):

```bash
python3 tools/banq_digitize.py transcribe $COMMON --batch --batch-dry-run   # plan only, no API call
python3 tools/banq_digitize.py transcribe $COMMON --batch                  # submit, poll, collect
python3 tools/banq_digitize.py transcribe $COMMON --batch --batch-no-wait  # submit and exit; re-run later to collect
```

Batch job IDs are saved in `<out>/batch_jobs.json`. If the run is interrupted, re-run the same command to resume polling without resubmitting. One JSON per page is written under `<out>/raw/<backend>/`.

## 6. Auto-flag messy pages (`flag`)

```bash
python3 tools/banq_digitize.py flag $COMMON --dry-run     # show what would be flagged; free, writes nothing
python3 tools/banq_digitize.py flag $COMMON              # writes <out>/flag_report.json
python3 tools/banq_digitize.py flag $COMMON --min-flag-score 3   # stricter
```

No API calls. A page is flagged when the weighted reasons below add up to at least `--min-flag-score` (default 2).

| Reason | Weight | Trigger |
| --- | ---: | --- |
| `missing_transcription` | 4 | no cached Pass-1 JSON |
| `parse_error` | 4 | Pass-1 JSON invalid, or acts not a list |
| `truncated_output` | 4 | output near the token limit, or last act incomplete |
| `zero_acts` | 3 | 0 B/M/S acts on a page typed as acts |
| `date_out_of_range` | 2 | act year outside the unit's range ± `--year-tolerance` |
| `low_confidence` | 2 | any act with confidence `low` |
| `question_mark` | 2 | `(?)` in core identity fields (names, parents, spouses, dates) |
| `illegible` | 2 | `[illisible]` / illegible / unreadable in core fields |
| `missing_fields` | 2 | at least `--missing-share` (default 0.34) of expected name/parent fields empty |
| `child_father_surname_mismatch` | 2 | baptism where the child's surname differs from the father's |
| `garbled_surname` | 2 | digits, bracket junk or impossible letter clusters in a surname |

Limit with `--flag-reasons reason1,reason2`. The flagger only sees uncertainty that Gemini itself recorded; confident misreads into other real surnames are not detectable. Use a sample audit (next section) for very old registers.

## 7. Fresh Claude re-transcription of flagged pages (`qa --mode fresh`)

```bash
python3 tools/banq_digitize.py qa $COMMON --dry-run      # count + cost estimate, no API call
python3 tools/banq_digitize.py qa $COMMON               # --mode fresh, Claude Sonnet (default)
python3 tools/banq_digitize.py qa $COMMON --model claude-opus
python3 tools/banq_digitize.py qa $COMMON --qa-budget 10 # hard USD cap
```

Requires `ANTHROPIC_API_KEY`. In `fresh` mode Claude sees only the page image, not Gemini's JSON, and transcribes the page again. Results go to `<out>/raw/qa/` and replace Pass 1 for those pages at export. If only a few pages are flagged, you can also just check them by eye against the linked BAnQ scan.

## 8. Optional random-sample audit (`qa --sample N`)

```bash
python3 tools/banq_digitize.py qa $COMMON --sample 20 --seed 7 --dry-run
python3 tools/banq_digitize.py qa $COMMON --sample 20 --seed 7
```

Runs fresh Claude on `N` random content pages, stores them separately in `<out>/raw/qa_sample/` (your main export is unchanged), and writes `qa_sample_report.json` / `qa_sample_report.md` comparing Gemini and Claude side by side and showing which differing pages the flagger caught or missed. Recommended for 17th–18th-century registers.

## 9. Export (`export`)

```bash
python3 tools/banq_digitize.py export $COMMON
```

Merges acts split across consecutive pages, writes `qa_diff_summary.json` and `run_summary.json` (including the cost breakdown from `cost_log.json`), and produces:

- `<out>/records.csv`: one row per act
- `<out>/pages_index.csv`: one row per digitized page

## 10. Add the result to the repository

```bash
SLUG=nicolet; RANGE=1800-1820
mkdir -p parishes/$SLUG/$RANGE/data
cp ../banq-work/nicolet_1800_1820/records.csv     parishes/$SLUG/$RANGE/data/
cp ../banq-work/nicolet_1800_1820/pages_index.csv parishes/$SLUG/$RANGE/data/
# create parishes/$SLUG/$RANGE/metadata.json (copy an existing one and edit it)
python3 scripts/build_index.py
```

See the pull-request checklist in [`../CONTRIBUTING.md`](../CONTRIBUTING.md).

## Other options

- `--step all` (or no step) runs fetch, download, transcribe and export; Claude runs only if `--qa-backend claude-sonnet` or `--qa-backend claude-opus` is given.
- `--all-pages`: escalate every content page instead of only flagged pages (expensive).
- `--legacy-qa` / `--mode review`: the older approach where Claude reviewed Gemini's JSON draft.
- `--include-indexes`: also process index-only units.
- `--workers`, `--qa-workers`, `--dl-workers`, `--sleep`, `--max-edge`: concurrency and pacing.
