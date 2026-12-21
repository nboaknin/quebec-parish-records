# Registres paroissiaux historiques du Québec numérisés : baptêmes, mariages et sépultures (BMS)

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25490323.svg)](https://doi.org/10.5281/zenodo.25490323)

**Transcriptions ouvertes, numérisées par assistance informatique, de registres paroissiaux catholiques historiques du Québec (baptêmes, mariages, sépultures), réunies en un seul jeu de données interparoissial et interrogeable.** Destiné aux généalogistes, historiens et démographes.

**🔎 Rechercher dans toutes les paroisses à la fois : <https://nboaknin.github.io/quebec-parish-records/>** (interface disponible en français)

> **English:** See [`README.md`](README.md) for the full English documentation.

La page de recherche ne demande aucun compte et fonctionne dans tout navigateur moderne. Elle interroge toutes les paroisses incluses en même temps, ignore les accents (`Cote` trouve `Côté`) et relie chaque résultat au feuillet original numérisé sur BAnQ.

## Paroisses et années couvertes

Ce tableau est régénéré automatiquement par `scripts/build_index.py` chaque fois qu'un registre est ajouté. Les noms de paroisses renvoient à la notice de BAnQ Numérique.

<!-- COVERAGE_TABLE_START -->
| Paroisse | District judiciaire | Cote BAnQ | Années | Actes | B | M | S | Autres | Pages | Dossier |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [Saint-Jean-Baptiste-de-Nicolet](https://numerique.banq.qc.ca/patrimoine/details/52327/4425367) | Trois-Rivières | `04T,CE401,S13` | 1718–1740 | 202 | 131 | 20 | 39 | 12 | 78 | [`parishes/nicolet/1718-1740`](parishes/nicolet/1718-1740/) |
| [Saint-Jean-Baptiste-de-Nicolet](https://numerique.banq.qc.ca/patrimoine/details/52327/4425388) | Trois-Rivières | `04T,CE401,S13` | 1741–1799 | 4 225 | 2 572 | 422 | 1 155 | 76 | 704 | [`parishes/nicolet/1741-1799`](parishes/nicolet/1741-1799/) |
| [Saint-Joseph-de-la-Rivière-des-Prairies](https://numerique.banq.qc.ca/patrimoine/details/52327/3903129) | Montréal | `06M,CE601,S40` | 1788 | 38 | 13 | 5 | 18 | 2 | 7 | [`parishes/riviere-des-prairies/1788`](parishes/riviere-des-prairies/1788/) |
| [Saint-Jean-Baptiste-de-Nicolet](https://numerique.banq.qc.ca/patrimoine/details/52327/4429073) | Trois-Rivières | `04T,CE401,S13` | 1800–1849 | 12 508 | 7 785 | 1 211 | 3 445 | 67 | 2 026 | [`parishes/nicolet/1800-1849`](parishes/nicolet/1800-1849/) |
| [Saint-Frédéric-de-Drummondville](https://numerique.banq.qc.ca/patrimoine/details/52327/4432482) | Arthabaska | `04T,CE403,S8` | 1817–1829 | 523 | 412 | 40 | 58 | 13 | 83 | [`parishes/drummondville/1817-1829`](parishes/drummondville/1817-1829/) |
| [Saint-Frédéric-de-Drummondville](https://numerique.banq.qc.ca/patrimoine/details/52327/4432518) | Arthabaska | `04T,CE403,S8` | 1835 | 118 | 83 | 13 | 20 | 2 | 22 | [`parishes/drummondville/1835`](parishes/drummondville/1835/) |
| [La Visitation-de-la-Bienheureuse-Vierge-Marie du Sault-au-Récollet](https://numerique.banq.qc.ca/patrimoine/details/52327/4445131) | Montréal | `06M,CE601,S4` | 1876 | 219 | 127 | 19 | 72 | 1 | 35 | [`parishes/sault-au-recollet/1876`](parishes/sault-au-recollet/1876/) |
| [Saint-Enfant-Jésus-de-la-Pointe-aux-Trembles](https://numerique.banq.qc.ca/patrimoine/details/52327/4445207) | Montréal | `06M,CE601,S5` | 1876 | 82 | 31 | 5 | 45 | 1 | 13 | [`parishes/pointe-aux-trembles/1876`](parishes/pointe-aux-trembles/1876/) |
| [Notre-Dame-de-Montréal](https://numerique.banq.qc.ca/patrimoine/details/52327/4447071) | Montréal | `06M,CE601,S51` | 1878 | 1 179 | 1 178 | 0 | 0 | 1 | 236 | [`parishes/montreal-notre-dame/1878-baptisms`](parishes/montreal-notre-dame/1878-baptisms/) |
| [L'Immaculée-Conception-de-Saint-Ours](https://numerique.banq.qc.ca/patrimoine/details/52327/3912250) | Richelieu | `06M,CE603,S6` | 1881 | 159 | 85 | 19 | 51 | 4 | 32 | [`parishes/saint-ours/1881`](parishes/saint-ours/1881/) |
| **Total (10 unités de registre, 7 paroisses)** | | | **1718–1881** | **19 253** | **12 417** | **1 754** | **4 903** | **179** | **3 236** | |
<!-- COVERAGE_TABLE_END -->

B = baptêmes, M = mariages, S = sépultures. « Autres » regroupe les pages sans acte transcrites dans les registres : certifications judiciaires d'ouverture ou de clôture, pages de couverture, répertoires, ainsi que les entrées raturées ou non identifiées. « Actes » compte toutes les lignes transcrites, y compris celles-ci.

Couverture lisible par machine : [`index/coverage.csv`](index/coverage.csv) · [`index/coverage.json`](index/coverage.json).

## Organisation du dépôt

```
.
├── README.md / README.fr.md     Documentation en anglais et en français
├── LICENSE                      CC0 1.0 Universal
├── CITATION.cff                 Métadonnées de citation
├── parishes/
│   └── <paroisse>/<années>/
│       ├── metadata.json        Manifeste de l'unité de registre
│       ├── README.md            Note sur la paroisse, cote et notices BAnQ
│       └── data/
│           ├── records.csv      Une ligne par acte, colonnes d'origine conservées
│           └── pages_index.csv  Une ligne par page BAnQ numérisée
├── index/
│   ├── all_records.csv / .json  Actes unifiés, toutes paroisses
│   ├── coverage.csv / .json     Une ligne par unité de registre
│   └── surnames.csv             Index des noms de famille, toutes paroisses
├── docs/                        Application de recherche GitHub Pages
│   ├── index.html
│   └── data/records.json, coverage.json
├── scripts/build_index.py       Reconstruit index/, docs/data/ et les tableaux de couverture
├── CONTRIBUTING.md              Comment numériser et contribuer une paroisse (EN/FR)
└── tools/                       Pipeline banq_digitize.py, dépendances et guide d'utilisation
```

Une paroisse peut contenir plusieurs unités de registre (par exemple `parishes/drummondville/1817-1829/` et `parishes/drummondville/1835/`).

## Schéma unifié (`index/all_records.csv`)

| Colonne | Description |
| --- | --- |
| `record_id` | Identifiant stable : `<paroisse>-<années>-<séquence>` |
| `parish_slug`, `parish_name` | Identifiant et nom complet de la paroisse |
| `district` | District judiciaire du fonds d'état civil |
| `cote` | Cote archivistique BAnQ |
| `year` | Année de l'événement |
| `event_type` | `B` baptême, `M` mariage, `S` sépulture, `C` certification, `other` autre |
| `act_number` | Numéro d'acte inscrit en marge, s'il existe |
| `event_date` | Date ISO du baptême, mariage ou sépulture (parfois partielle, p. ex. `1738-02`) |
| `subject_surname`, `subject_given_name`, `subject_full_name` | Enfant (baptême), époux (mariage) ou défunt (sépulture) |
| `father_name`, `mother_name` | Parents du sujet (parents de l'époux pour les mariages) |
| `spouse_name` | Épouse (mariage) ou conjoint du défunt (sépulture) |
| `spouse_father_name`, `spouse_mother_name` | Parents du conjoint |
| `godparents_or_witnesses` | Parrain et marraine (baptême) ou témoins, tels que transcrits |
| `officiant` | Prêtre officiant |
| `notes` | Notes éditoriales, lectures incertaines, parents décédés |
| `page_number` | Numéro(s) de page dans l'index des pages de l'unité (deux pages si l'acte chevauche) |
| `banq_page_url` | Lien direct vers le feuillet original numérisé sur BAnQ |
| *colonnes supplémentaires* | `register_unit`, `source_record_id`, `act_type_original`, `year_label`, `event_date_raw`, `secondary_date`, `secondary_date_raw`, `subject_sex`, `subject_age_or_status`, `subject_occupation`, `subject_residence`, `legitimacy`, `father_occupation`, `spouse_status`, `spouse_residence`, `spouse_age`, `margin_notes`, `signed_by`, `raw_excerpt`, `confidence`, `banq_notice_url`, `source_image_filename`, `dataset_path` |

`secondary_date` est la date de naissance (baptêmes) ou de décès (sépultures) lorsqu'elle est inscrite. Les graphies anciennes et les noms *dit* sont conservés tels quels. Les fichiers de chaque registre sous `parishes/` conservent toutes les colonnes d'origine exactement comme transcrites.

### Index des noms de famille (`index/surnames.csv`)

Une ligne par nom de famille distinct relevé comme nom du sujet, du père, de la mère ou du conjoint : `surname_normalized` (majuscules, sans accents), `display_variants` (graphies transcrites), `occurrences` (nombre d'actes), `parishes`, `parish_count`, `min_year`, `max_year`.

## Contribuer une paroisse

Vous pouvez numériser une autre paroisse ou une autre période avec vos propres clés d'API et la proposer par *pull request*.

- [`CONTRIBUTING.md`](CONTRIBUTING.md) : la méthode de numérisation (passe 1 avec Gemini 3.8 Flash, repérage automatique des pages difficiles, nouvelle transcription Claude des pages repérées, audits par échantillon), les coûts de référence, les règles d'utilisation de BAnQ et la liste de vérification pour une pull request (en anglais et en français).
- [`tools/banq_digitize.py`](tools/banq_digitize.py) : le pipeline en ligne de commande, reprenable, avec son guide d'utilisation dans [`tools/README.md`](tools/README.md).

## Ajouter un registre

1. Créer `parishes/<paroisse>/<années>/` avec `metadata.json`, `data/records.csv` et `data/pages_index.csv`.
2. Lancer `python3 scripts/build_index.py` (Python 3, bibliothèque standard seulement).

Le script détecte la structure des colonnes sources, reconstruit tous les fichiers de `index/` et `docs/data/`, et met à jour les tableaux de couverture des deux README.

## Méthodologie

Chaque page de registre a été transcrite à partir des numérisations haute résolution de BAnQ à l'aide de modèles vision-langage, puis les pages peu fiables ou difficiles ont fait l'objet d'une relecture paléographique ciblée en haute résolution. Les actes répartis sur deux pages ont été fusionnés en un seul enregistrement. Les détails propres à chaque registre figurent dans son dossier. Ces transcriptions assistées par machine de manuscrits anciens peuvent contenir des erreurs de lecture, surtout dans les noms de famille ; vérifiez toujours les renseignements importants sur le feuillet BAnQ lié.

## Source et attribution

Registres originaux : **Bibliothèque et Archives nationales du Québec (BAnQ)**, fonds *Cour supérieure. État civil*, accessibles sur [BAnQ Numérique](https://numerique.banq.qc.ca/). Ce dépôt ne publie que des transcriptions et des métadonnées. Aucune image numérisée n'est redistribuée ; chaque acte renvoie à sa page sur BAnQ. Veuillez créditer BAnQ pour les documents originaux.

## Licence

Les données de transcription et les métadonnées sont dédiées au domaine public selon **CC0 1.0 Universal** ([`LICENSE`](LICENSE)). Les numérisations originales demeurent hébergées par BAnQ et sont soumises aux conditions d'utilisation de BAnQ.

## Citation

Voir [`CITATION.cff`](CITATION.cff).
