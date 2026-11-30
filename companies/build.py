"""Build the company base table: one row per legal entity, keyed by ``orgnr``.

Reads the two bulk files named in ``data/raw/manifest.json`` (see ``companies.fetch``),
stages them as Parquet, merges them on organisation number and writes
``data/base/companies.parquet`` plus ``data/base/build_report.json``.

Usage: python -m companies.build [--raw-dir data/raw] [--work-dir data/work] [--out-dir data/base]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

import duckdb

from . import stage
from .fetch import MANIFEST

REFERENCE = Path(__file__).parent / "reference"

BV_SQL = """
CREATE OR REPLACE TEMP TABLE bv AS
WITH ranked AS (
    SELECT *, row_number() OVER (PARTITION BY orgnr ORDER BY serial NULLS FIRST, name) AS rn
    FROM read_parquet($bv)
),
extra AS (
    -- names beyond the primary one: secondary names, and the names on duplicate rows
    SELECT x.orgnr, list(DISTINCT x.n ORDER BY x.n) AS names
    FROM (
        SELECT orgnr, unnest(names_other) AS n FROM ranked
        UNION ALL
        SELECT orgnr, name AS n FROM ranked WHERE rn > 1
    ) x
    JOIN ranked p ON p.orgnr = x.orgnr AND p.rn = 1
    WHERE x.n IS NOT NULL AND x.n IS DISTINCT FROM p.name
    GROUP BY x.orgnr
)
SELECT r.* EXCLUDE (rn, serial, names_other), e.names AS other_names
FROM ranked r
LEFT JOIN extra e USING (orgnr)
WHERE r.rn = 1
"""

SCB_SQL = """
CREATE OR REPLACE TEMP TABLE scb AS
SELECT * REPLACE (nullif(sni1, '00000') AS sni1, nullif(postal_code, '00000') AS postal_code)
FROM read_parquet($scb)
"""

COMPANIES_SQL = """
CREATE OR REPLACE TEMP TABLE companies AS
SELECT
    coalesce(b.orgnr, s.orgnr)                    AS orgnr,
    coalesce(b.name, s.name)                      AS name,
    coalesce(b.other_names, []::VARCHAR[])        AS other_names,
    b.legal_form                                  AS bv_legal_form,
    s.legal_form                                  AS scb_legal_form,
    lf.label_sv                                   AS scb_legal_form_label,
    (s.status = 1 AND b.deregistered IS NULL)     AS active,
    s.status                                      AS scb_status,
    b.registered                                  AS bv_registered,
    b.deregistered                                AS bv_deregistered,
    b.dereg_reason                                AS bv_dereg_reason,
    b.proceedings                                 AS bv_proceedings,
    s.registered                                  AS scb_registered,
    s.sni1,
    n.label_sv                                    AS sni1_sv,
    n.label_en                                    AS sni1_en,
    n.section                                     AS sni_section,
    s.sni2, s.sni3, s.sni4, s.sni5,
    b.description,
    CASE WHEN b.postal_code IS NOT NULL THEN b.street ELSE s.street END           AS street,
    CASE WHEN b.postal_code IS NOT NULL THEN b.co ELSE s.co END                   AS co,
    CASE WHEN b.postal_code IS NOT NULL THEN b.postal_code ELSE s.postal_code END AS postal_code,
    CASE WHEN b.postal_code IS NOT NULL THEN b.city ELSE s.city END               AS city,
    CASE WHEN b.postal_code IS NOT NULL THEN 'bv'
         WHEN s.postal_code IS NOT NULL OR s.city IS NOT NULL THEN 'scb' END      AS address_source,
    b.orgnr IS NOT NULL                           AS in_bolagsverket,
    s.orgnr IS NOT NULL                           AS in_scb
FROM bv b
FULL OUTER JOIN scb s USING (orgnr)
LEFT JOIN read_csv($legal_forms, header = true, all_varchar = true) lf ON lf.code = s.legal_form
LEFT JOIN read_csv($sni, header = true, all_varchar = true) n ON n.code = s.sni1
"""

REPORT_SQL = {
    "rows": "SELECT count(*) FROM companies",
    "unique_orgnr": "SELECT count(DISTINCT orgnr) FROM companies",
    "in_both": "SELECT count(*) FROM companies WHERE in_bolagsverket AND in_scb",
    "only_bolagsverket": "SELECT count(*) FROM companies WHERE in_bolagsverket AND NOT in_scb",
    "only_scb": "SELECT count(*) FROM companies WHERE in_scb AND NOT in_bolagsverket",
    "active": "SELECT count(*) FROM companies WHERE active",
    "deregistered": "SELECT count(*) FROM companies WHERE bv_deregistered IS NOT NULL",
    "with_sni": "SELECT count(*) FROM companies WHERE sni1 IS NOT NULL",
    "with_description": "SELECT count(*) FROM companies WHERE description IS NOT NULL",
    "with_postal_code": "SELECT count(*) FROM companies WHERE postal_code IS NOT NULL",
}


def merge(bv_rows: Path, scb_rows: Path, out: Path) -> dict:
    """Merge the staged files into ``out`` and return summary counts."""
    out.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    params = {
        "bv": str(bv_rows),
        "scb": str(scb_rows),
        "legal_forms": str(REFERENCE / "scb_legal_forms.csv"),
        "sni": str(REFERENCE / "sni2025.csv"),
    }
    for statement in (BV_SQL, SCB_SQL, COMPANIES_SQL):
        con.execute(statement, {k: v for k, v in params.items() if f"${k}" in statement})
    con.execute(
        f"COPY (SELECT * FROM companies ORDER BY orgnr) TO '{out}' "
        "(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 200000)"
    )
    return {key: con.execute(sql).fetchone()[0] for key, sql in REPORT_SQL.items()}


def build(raw_dir: Path, work_dir: Path, out_dir: Path) -> dict:
    manifest = json.loads((raw_dir / MANIFEST).read_text(encoding="utf-8"))
    datasets = manifest["datasets"]
    work_dir.mkdir(parents=True, exist_ok=True)
    bv_rows, scb_rows = work_dir / "bv_rows.parquet", work_dir / "scb_rows.parquet"

    report: dict = {
        "built_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "sources": datasets,
        "bolagsverket": stage.stage_bolagsverket(raw_dir / datasets["bolagsverket"]["file"], bv_rows),
        "scb": stage.stage_scb(raw_dir / datasets["scb"]["file"], scb_rows),
    }
    out = out_dir / "companies.parquet"
    report["companies"] = merge(bv_rows, scb_rows, out)
    report["output"] = {"file": str(out), "bytes": out.stat().st_size}
    (out_dir / "build_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    p.add_argument("--work-dir", type=Path, default=Path("data/work"))
    p.add_argument("--out-dir", type=Path, default=Path("data/base"))
    args = p.parse_args()
    report = build(args.raw_dir, args.work_dir, args.out_dir)
    for name in ("bolagsverket", "scb"):
        src, st = report["sources"][name], report[name]
        print(
            f"[{name}] published {src['snapshot_date']} ({src['source']}): {st['records']:,} records, "
            f"{st['persons_excluded']:,} natural persons excluded, "
            f"{st['rejected_malformed']:,} rejected, {st['rows_written']:,} kept"
        )
    c = report["companies"]
    print(
        f"[companies] {c['rows']:,} legal entities -> {report['output']['file']} "
        f"({report['output']['bytes'] / 1e6:.0f} MB); active {c['active']:,}, "
        f"deregistered {c['deregistered']:,}, with SNI {c['with_sni']:,}"
    )


if __name__ == "__main__":
    main()
