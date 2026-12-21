# Contributing a Parish / Contribuer une paroisse

**English** · [Français](#français)

---

## English

Thank you for helping digitize Quebec's historical parish registers. This guide explains the method we developed and tested on the Nicolet registers, what it costs, how to treat BAnQ politely, and how to submit a parish by pull request. Step-by-step commands are in [`tools/README.md`](tools/README.md).

### The method in brief

1. **Pass 1: Gemini 3.8 Flash on every page** (`transcribe`, ideally with `--batch`).
2. **Auto-flag** the pages whose output looks unreliable (`flag`, free, no API calls).
3. **Escalate only the flagged pages** to a **fresh Claude re-transcription from the image alone** (`qa --mode fresh`).
4. **Optional:** on very old or difficult registers, run a **random-sample audit** (`qa --sample N`) to measure the real error rate.
5. **Export** to `records.csv` and `pages_index.csv`, add the register under `parishes/`, and rebuild the index.

### Why Gemini 3.8 Flash for Pass 1

- It is the cheapest model we tested that still reads handwritten registers usefully: about **$0.013 per page** online on Nicolet 1741–1799.
- The **Gemini Batch API** (`--batch`) costs about **half** the online price, roughly **$0.007 per page**. Batch jobs are slower but resumable (`batch_jobs.json`).
- Registers from the 1800s and early 1900s are generally cleaner and more uniform than 18th-century cursive, so Pass 1 alone is usually good enough for most pages.

### Auto-flagging messy pages

The `flag` step reads Gemini's own output and scores each page. The main signals are:

- `(?)` in core identity fields (names, surnames, parents, spouses, dates)
- `low` confidence on any act
- `[illisible]` / illegible / unreadable in core fields
- a baptism where the child's surname differs from the father's
- dates outside the register unit's year range
- missing expected name or parent fields, zero acts on an act page, invalid or truncated JSON

On Nicolet 1741–1799 the flagger selected **82 of 704 pages (11.6%)**.

**Limitation:** the flagger only sees uncertainty that Gemini recorded. Gemini can confidently misread a surname as another real Quebec surname (for example *Lafond* for *Lainé*). This happened mostly on difficult 18th-century handwriting, so use a sample audit on old registers.

### Why fresh Claude re-transcription, not JSON-review QA

Earlier we sent **every** page to Claude for QA, together with Gemini's JSON draft. That turned out to be the most expensive option:

| Approach on Nicolet 1741–1799 (704 pages) | Cost |
| --- | ---: |
| Gemini 3.8 Flash Pass 1 (online) | $9.44 (~$0.013/page) |
| Claude QA reviewing Gemini's JSON, 100% of pages (Sonnet 598 pages $36.19 + Opus 103 pages $10.18) | $46.37 |
| **Total actually spent (two passes, 100% QA)** | **$55.81 (~$0.080/page)** |

A Claude QA call that reviews Gemini's JSON cost **~$0.061/page** (Sonnet), while a **solo Claude Sonnet transcription from the image** cost only **~$0.032–$0.042/page** in our earlier runs (Opus solo: ~$0.078–$0.089/page). Reviewing the draft is more expensive because Claude still has to read the full image **plus** Gemini's whole JSON (input tokens roughly doubled, ~11,000 vs ~5,800), and it re-emits the whole page. It can also be **anchored** by Gemini's wrong guesses.

So when a page is escalated, Claude **re-transcribes it fresh from the image alone** (`--mode fresh`, the default). This is about **35% cheaper** per escalated page than JSON-review QA and avoids anchoring bias.

### Random-sample audits on old registers

`qa --sample N` runs fresh Claude on `N` random pages and keeps the results apart from the main output. The report (`qa_sample_report.md`) shows, side by side, where Gemini and Claude differ and whether the flagger had caught those pages. Use it to decide whether an old register needs more escalation or manual checking. On Nicolet 1741–1799, 70% of flagged pages had real surname differences compared with 53% of unflagged pages, so flagging helps but does not catch everything on 1700s script.

### Cost benchmarks

Measured on our runs (standard API prices, December 2026):

| Item | Cost per page |
| --- | ---: |
| Gemini 3.8 Flash, online | ~$0.013 |
| Gemini 3.8 Flash, Batch (~50% off) | ~$0.007 |
| Claude Sonnet, fresh transcription | ~$0.032–$0.042 |
| Claude Opus, fresh transcription | ~$0.078–$0.089 |
| Claude Sonnet, JSON-review QA (not recommended) | ~$0.061 |

**Planning estimate:** with Gemini Batch plus fresh Claude Sonnet on ~10–15% flagged pages, expect about **$10–$15 per 1,000 pages**. Prices change and promotional Batch pricing may end; always check `--dry-run` estimates and your provider's current price list, and use `--qa-budget` to cap Claude spending.

### Polite use of BAnQ

- Keep the default pacing (`--sleep 8.5`, one notice request at a time). Do not lower it to scrape faster.
- Let the built-in backoff handle bot-check pages; if you are repeatedly blocked, stop and try later.
- Download each register once; results are cached and re-runs reuse them.
- Follow BAnQ's terms of use.

### Licensing, attribution and images

- Contributions of transcription data and metadata are dedicated to the public domain under **CC0 1.0 Universal** (see [`LICENSE`](LICENSE)).
- Original registers are held by **Bibliothèque et Archives nationales du Québec (BAnQ)**. Keep the BAnQ notice and page links in the data and credit BAnQ.
- **Do not commit raw BAnQ scan images** or downloaded working folders. Every record links to its page on BAnQ instead.
- **Never commit API keys**, tokens, `.env` files, or personal/family research notes.

### Pull request checklist

- [ ] Create `parishes/<parish-slug>/<year-range>/` containing:
  - [ ] `metadata.json` (copy an existing register's file and update `parish_slug`, `parish_name`, `district`, `cote`, `years`, `year_start`, `year_end`, notice URLs, page and record counts)
  - [ ] `data/records.csv` (from the export's `records.csv`)
  - [ ] `data/pages_index.csv` (from the export's `pages_index.csv`)
  - [ ] optionally `README.md` with a short parish note and the BAnQ notice links
- [ ] Run `python3 scripts/build_index.py` from the repository root; it rebuilds `index/`, `docs/data/` and the coverage tables in both READMEs. Commit the regenerated files.
- [ ] Check a few records against their linked BAnQ scans.
- [ ] Confirm no images, API keys or personal notes are included.
- [ ] In the PR description, say which models and steps were used (for example "Gemini 3.8 Flash Batch, 9% of pages re-transcribed fresh with Claude Sonnet") and, if done, the sample-audit result.

---

## Français

Merci de contribuer à la numérisation des registres paroissiaux historiques du Québec. Ce guide présente la méthode mise au point et validée sur les registres de Nicolet, son coût, les règles de courtoisie envers BAnQ et la marche à suivre pour soumettre une paroisse par *pull request*. Les commandes détaillées sont dans [`tools/README.md`](tools/README.md).

### La méthode en bref

1. **Passe 1 : Gemini 3.8 Flash sur chaque page** (`transcribe`, idéalement avec `--batch`).
2. **Repérage automatique** des pages dont la sortie semble peu fiable (`flag`, gratuit, sans appel d'API).
3. **Escalade des seules pages repérées** vers une **nouvelle transcription Claude faite uniquement à partir de l'image** (`qa --mode fresh`).
4. **Facultatif :** pour les registres très anciens ou difficiles, un **audit sur échantillon aléatoire** (`qa --sample N`) mesure le taux d'erreur réel.
5. **Export** vers `records.csv` et `pages_index.csv`, ajout du registre sous `parishes/`, puis reconstruction de l'index.

### Pourquoi Gemini 3.8 Flash en passe 1

- C'est le modèle le moins cher testé qui lit utilement les registres manuscrits : environ **0,013 $ par page** en ligne sur Nicolet 1741–1799.
- L'**API Batch de Gemini** (`--batch`) coûte environ **la moitié** du prix en ligne, soit près de **0,007 $ par page**. Les lots sont plus lents mais reprenables (`batch_jobs.json`).
- Les registres du XIX<sup>e</sup> et du début du XX<sup>e</sup> siècle sont en général plus lisibles et plus uniformes que la cursive du XVIII<sup>e</sup> ; la passe 1 suffit donc habituellement pour la plupart des pages.

### Repérage automatique des pages difficiles

L'étape `flag` lit la sortie de Gemini et attribue un score à chaque page. Principaux signaux :

- `(?)` dans les champs d'identité principaux (noms, prénoms, parents, conjoints, dates)
- confiance `low` pour un acte
- `[illisible]` dans les champs principaux
- baptême où le nom de l'enfant diffère de celui du père
- dates hors de la période de l'unité de registre
- champs de noms ou de parents attendus manquants, aucun acte sur une page d'actes, JSON invalide ou tronqué

Sur Nicolet 1741–1799, le repérage a retenu **82 pages sur 704 (11,6 %)**.

**Limite :** le repérage ne voit que les incertitudes signalées par Gemini lui-même. Gemini peut lire avec assurance un nom comme un autre nom québécois réel (par exemple *Lafond* pour *Lainé*). Cela s'est surtout produit sur l'écriture difficile du XVIII<sup>e</sup> siècle ; utilisez alors un audit par échantillon.

### Pourquoi une nouvelle transcription Claude plutôt qu'une relecture du JSON

Au départ, **chaque** page était envoyée à Claude pour vérification, avec le JSON de Gemini. C'était l'option la plus coûteuse :

| Approche sur Nicolet 1741–1799 (704 pages) | Coût |
| --- | ---: |
| Passe 1 Gemini 3.8 Flash (en ligne) | 9,44 $ (~0,013 $/page) |
| Vérification Claude du JSON de Gemini, 100 % des pages (Sonnet 598 pages 36,19 $ + Opus 103 pages 10,18 $) | 46,37 $ |
| **Total réellement dépensé (deux passes, vérification à 100 %)** | **55,81 $ (~0,080 $/page)** |

Une vérification Claude à partir du JSON de Gemini coûtait **~0,061 $/page** (Sonnet), alors qu'une **transcription Claude Sonnet seule, à partir de l'image**, coûtait seulement **~0,032–0,042 $/page** lors de nos essais précédents (Opus seul : ~0,078–0,089 $/page). La relecture coûte plus cher parce que Claude doit lire l'image entière **et** tout le JSON de Gemini (jetons d'entrée presque doublés, ~11 000 contre ~5 800) et réémet la page entière. Elle peut aussi être **influencée** par les mauvaises lectures de Gemini.

Ainsi, lorsqu'une page est escaladée, Claude la **retranscrit entièrement à partir de l'image seule** (`--mode fresh`, par défaut). C'est environ **35 % moins cher** par page escaladée que la relecture du JSON, et cela évite ce biais d'ancrage.

### Audits par échantillon sur les registres anciens

`qa --sample N` lance une transcription Claude fraîche sur `N` pages tirées au hasard et garde ces résultats séparés de la sortie principale. Le rapport (`qa_sample_report.md`) compare Gemini et Claude côte à côte et indique si le repérage avait retenu les pages divergentes. Sur Nicolet 1741–1799, 70 % des pages repérées présentaient de vraies différences de noms, contre 53 % des pages non repérées : le repérage aide, mais ne détecte pas tout sur l'écriture du XVIII<sup>e</sup> siècle.

### Coûts de référence

Mesurés lors de nos exécutions (prix standard des API, décembre 2026) :

| Élément | Coût par page |
| --- | ---: |
| Gemini 3.8 Flash, en ligne | ~0,013 $ |
| Gemini 3.8 Flash, Batch (~50 % de rabais) | ~0,007 $ |
| Claude Sonnet, transcription fraîche | ~0,032–0,042 $ |
| Claude Opus, transcription fraîche | ~0,078–0,089 $ |
| Claude Sonnet, relecture du JSON (non recommandée) | ~0,061 $ |

**Estimation :** avec Gemini Batch et Claude Sonnet en transcription fraîche sur ~10–15 % de pages repérées, prévoyez environ **10 à 15 $ par 1 000 pages**. Les prix changent et les tarifs promotionnels Batch peuvent prendre fin ; vérifiez toujours les estimations de `--dry-run` et la grille tarifaire actuelle du fournisseur, et utilisez `--qa-budget` pour plafonner les dépenses Claude.

### Utilisation courtoise de BAnQ

- Conservez le rythme par défaut (`--sleep 8.5`, une requête de notice à la fois). Ne le réduisez pas pour aller plus vite.
- Laissez la temporisation intégrée gérer les pages anti-robot ; en cas de blocages répétés, arrêtez et réessayez plus tard.
- Téléchargez chaque registre une seule fois ; les résultats sont mis en cache et réutilisés.
- Respectez les conditions d'utilisation de BAnQ.

### Licence, attribution et images

- Les transcriptions et métadonnées contribuées sont dédiées au domaine public selon **CC0 1.0 Universal** (voir [`LICENSE`](LICENSE)).
- Les registres originaux sont conservés par **Bibliothèque et Archives nationales du Québec (BAnQ)**. Conservez les liens vers les notices et feuillets BAnQ et créditez BAnQ.
- **Ne versez pas d'images numérisées de BAnQ** ni de dossiers de travail téléchargés. Chaque acte renvoie plutôt à son feuillet sur BAnQ.
- **Ne versez jamais de clés d'API**, de jetons, de fichiers `.env` ni de notes de recherche personnelles ou familiales.

### Liste de vérification pour une pull request

- [ ] Créer `parishes/<paroisse>/<années>/` contenant :
  - [ ] `metadata.json` (copier celui d'un registre existant et mettre à jour `parish_slug`, `parish_name`, `district`, `cote`, `years`, `year_start`, `year_end`, les URL des notices, le nombre de pages et d'actes)
  - [ ] `data/records.csv` (le `records.csv` de l'export)
  - [ ] `data/pages_index.csv` (le `pages_index.csv` de l'export)
  - [ ] facultatif : `README.md` avec une courte note sur la paroisse et les liens vers les notices BAnQ
- [ ] Lancer `python3 scripts/build_index.py` à la racine du dépôt ; il reconstruit `index/`, `docs/data/` et les tableaux de couverture des deux README. Verser les fichiers régénérés.
- [ ] Vérifier quelques actes sur les feuillets BAnQ liés.
- [ ] Confirmer qu'aucune image, clé d'API ou note personnelle n'est incluse.
- [ ] Dans la description de la PR, indiquer les modèles et étapes utilisés (par exemple « Gemini 3.8 Flash Batch, 9 % des pages retranscrites par Claude Sonnet ») et, le cas échéant, le résultat de l'audit par échantillon.
