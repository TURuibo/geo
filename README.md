# Swedish company base table

One row per legal entity in Sweden, keyed by organisation number, built from the two
free weekly bulk files that Bolagsverket and SCB publish as "värdefulla datamängder"
(EU high-value datasets).

The build of 30 November 2026 holds 2,220,247 legal entities: 792,334 active, 1,034,944
deregistered (the files carry the full history), and 1,012,706 with an industry code.

## Build

```bash
pip install -r requirements.txt
```

```bash
python -m companies.fetch
```

```bash
python -m companies.build
```

This writes `data/base/companies.parquet` (about 130 MB) and
`data/base/build_report.json`. The download is about 320 MB and the build takes about
90 seconds. `data/` is not committed, so rerun the two commands in a fresh checkout.

## Sources

| File | Publisher | Contents | Format |
|---|---|---|---|
| `bolagsverket_bulkfil.zip` | Bolagsverket | names, legal form, registration and deregistration, ongoing proceedings, business description, postal address | `;`-separated, quoted, UTF-8, quotes escaped as `\"` |
| `scb_bulkfil.zip` | SCB | name, legal form, activity status, up to five SNI 2025 industry codes, postal address | tab-separated, ISO-8859-1 |

Both come from `vardefulla-datamangder.bolagsverket.se`. Only the latest week is online.
On the Monday of this build the host answered 503 for a while, shortly before that week's
Bolagsverket file appeared, and large transfers broke off midway. `companies.fetch`
therefore resumes broken transfers, and if the host does not answer at all it takes the
newest copy from the community archive
[`krafs/bolagsverket-arkiv`](https://huggingface.co/datasets/krafs/bolagsverket-arkiv).
`data/raw/manifest.json` records the source, publication date and SHA-256 of each file.

## Columns

| Column | Type | Meaning |
|---|---|---|
| `orgnr` | text | 10-digit organisation number; the join key for every other source |
| `name` | text | Bolagsverket's registered name, else SCB's |
| `other_names` | list of text | secondary and foreign-language names |
| `bv_legal_form` | text | Bolagsverket's code: `AB`, `HB`, `KB`, `BRF`, `EK`, `FL`, … |
| `scb_legal_form`, `scb_legal_form_label` | text | SCB's two-digit code and its Swedish label |
| `active` | boolean | SCB status is 1 and the entity is not deregistered at Bolagsverket; null when SCB has no record yet |
| `scb_status` | integer | 0 never active, 1 active (registered for VAT, F-tax or as an employer), 9 no longer active |
| `bv_registered`, `bv_deregistered` | date | registration and deregistration at Bolagsverket |
| `bv_dereg_reason` | text | deregistration reason code, e.g. `KKAV` bankruptcy concluded, `FUAV` merger |
| `bv_proceedings` | text | ongoing proceedings as `CODE:date`, newest first, `;` between items, e.g. `KK:2026-03-04` |
| `scb_registered` | date | date the entity was registered in SCB's business register; often differs from Bolagsverket's date, and many older companies show 1972-01-01 |
| `sni1` … `sni5` | text | SNI 2025 codes, main industry first |
| `sni1_sv`, `sni1_en`, `sni_section` | text | label of the main industry and its section letter |
| `description` | text | the business description registered at Bolagsverket |
| `street`, `co`, `postal_code`, `city` | text | postal address, from Bolagsverket when it has one, else SCB |
| `address_source` | text | `bv` or `scb` |
| `in_bolagsverket`, `in_scb` | boolean | which file the entity appears in |

Code labels are in `companies/reference/`: `sni2025.csv` (built from SCB's official
workbook by `make_sni2025.py`), `scb_legal_forms.csv` (Swedish labels from SCB's variable
description, English ones are my translation) and `bolagsverket_codes.csv`. The last
file has a `basis` column: `bolagsverket-page` labels come from Bolagsverket's code list
as relayed by a web search, `archive-readme` from the archive's README, and `inferred`
or `abbreviation` ones are my reading of the code and are not checked against the
official list.

## What is left out

- **Natural persons.** Sole traders (about 1.04 million rows at Bolagsverket, 0.65 million
  at SCB) and estates of deceased persons are dropped while parsing. Their identifier is
  a personal identity number, and SCB's file carries their names and home addresses.
- **Size, turnover class, municipality and workplaces.** These are only in SCB's API,
  which needs a personal API key.
- **Financials.** Revenue and profit come from annual reports, not from these files.
- **History.** Each build is one snapshot; changes over time need several weeks of files.

## Things to know before using it

- The table is a register, not a list of operating companies. Filter on `active`.
- The two files are not published at the same moment, so the snapshots can be a week
  apart (this build: Bolagsverket 30 November, SCB 23 November). The newest registrations
  then have no SCB record and `active` is null (3,598 entities in this build).
- SNI codes are self-reported by the companies. `00000` (no industry assigned) is stored
  as null, and SCB's file contains two codes (`56400`, `03300`) that are not in the
  official SNI 2025 list, so 50 entities have a code without a label.
- The address is a postal address, not where the work happens. Where both sources have
  one, the postal codes agree for about 97% of live entities.
- `co` lines and some names contain names of private individuals.

## Example

```python
import duckdb

duckdb.sql("""
    SELECT sni1, sni1_en, count(*) AS companies
    FROM 'data/base/companies.parquet'
    WHERE active AND bv_legal_form = 'AB' AND city = 'STOCKHOLM'
    GROUP BY ALL ORDER BY companies DESC LIMIT 10
""").show()
```

## Dashboard

`dashboard/` holds a browser dashboard over the table: a map of the 290 municipalities,
industries with drill-down, registration years, legal forms, a ranking table, a sample of
companies to read, and yearly registrations and deregistrations. Every view follows the
same filters.

```bash
python dashboard/build_data.py
```

This writes seven JSON files to `data/dashboard/`. The largest, `kub.json`, counts active
entities by municipality, SNI class, registration period, legal form and AI kind, which is
what makes the cross-filtering exact. The script also downloads three reference sources
into `data/geo/`: GeoNames postal codes (postal code to municipality), SCB's municipality
outlines, and SCB's population per municipality.

`dashboard/page/` is the page itself (`index.html` and `app.js`, written for Claude's
dashboard artifact type, where `dash` and `d3` are provided). To look at it locally, serve
the repository root and open `dashboard/preview/preview.html`, which stands in for that
runtime:

```bash
python -m http.server 8765
```

**AI-related companies.** `build_data.py` marks a company as AI-related from what it
registered about itself: its description mentions AI or machine-learning terms, its name
carries "AI" (software, IT and research companies registered since 2015 only), or it
mentions data centres, GPUs, cloud infrastructure or semiconductors. The rules are regular
expressions at the top of the script. They find about 3,900 active entities and miss
companies whose registered description is generic, however AI-heavy the product is.
Whether founders have an AI background is not in the register data.

## Annual reports

Bolagsverket publishes every digitally filed annual report (2.1 million of them, from
about 589,000 organisations) as weekly zip archives on an open server: 1,483 archives,
138 GB. Each member is one report, named `<orgnr>_<fiscal year end>.zip`, holding an
inline XBRL page. `annual/` takes single reports out of those archives with HTTP range
requests, so nothing close to 138 GB is ever downloaded.

```bash
python -m annual.index
```

```bash
python -m annual.fetch --rows data/dashboard/ai_bolag.json
```

```bash
python -m annual.build
```

- `annual.index` reads only the directory of each archive (about two minutes) and writes
  `data/arsredovisningar/index_reports.parquet`: one row per report with its archive and
  byte offset.
- `annual.fetch` downloads the reports of the companies you name, one small request each,
  into `data/arsredovisningar/reports/`. `--rows` takes any JSON list of objects with an
  `orgnr`; `--orgnr` takes single numbers.
- `annual.build` parses them into `data/base/financials.parquet`, one row per company and
  financial year: net sales, operating income, personnel costs, operating profit, profit
  after financial items, net profit, average employees, total assets, equity and cash.

Things to know:

- Only digitally filed reports exist here. Reports filed on paper are not in the archives.
- Figures are the legal entity's own, not a group's, and are stored as the filer tagged
  them. About 1% of rows are inconsistent in the source (equity above total assets, or
  negative assets).
- A year without its own report is filled from the comparison column of the next year's
  report; `source` says `report` or `comparative`.

## Tests

```bash
pytest
```

## Data licence

Data: Bolagsverket and Statistics Sweden (SCB), published as open data under EU
Implementing Regulation 2023/138. The fallback archive is CC BY 4.0.
