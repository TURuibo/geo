"""Turn downloaded annual reports into one table of key figures.

One row per company and financial year. A year is normally taken from its own report;
when that report was not filed digitally, the comparison column of the following year's
report fills it in (``source`` says which).

Usage: python -m annual.build [--reports data/arsredovisningar/reports] [--out data/base/financials.parquet]
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import zipfile
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import ixbrl

FIGURES = list(ixbrl.CONCEPTS)
SCHEMA = pa.schema(
    [
        ("orgnr", pa.string()),
        ("period_start", pa.date32()),
        ("period_end", pa.date32()),
        ("months", pa.int16()),
        ("currency", pa.string()),
        *[(name, pa.float64()) for name in FIGURES],
        ("source", pa.string()),
        ("report", pa.string()),
        ("name_in_report", pa.string()),
    ]
)


def months_between(start: dt.date, end: dt.date) -> int:
    return round(((end - start).days + 1) / 30.44)


def read_report(path: Path) -> ixbrl.Report:
    with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as zf:
        pages = [m for m in zf.infolist() if m.filename.lower().endswith((".xhtml", ".html", ".xml"))]
        if not pages:
            raise ixbrl.ParseError("no report page in the zip")
        # a zip can also hold the auditor's report; the annual report is the page with the figures
        return max((ixbrl.parse(zf.read(m)) for m in pages), key=lambda r: len(r.facts))


def rows_for(path: Path) -> list[dict]:
    orgnr, _, end_text = path.stem.partition("_")
    end = dt.date.fromisoformat(end_text)
    report = read_report(path)
    if report.period_end and abs((report.period_end - end).days) <= 3:
        end = report.period_end  # e.g. a year ending 29 February that the file name gives as the 28th
    start = report.period_start
    if start is None or report.period_end != end:
        # no usable dates in the header: take the period the figures themselves use
        starts = Counter(f.start for f in report.facts if f.start is not None and f.end == end)
        if not starts:
            raise ixbrl.ParseError("no figures for the financial year in the file name")
        start = starts.most_common(1)[0][0]
        report.period_start = start
    common = {"orgnr": orgnr, "currency": report.currency, "report": path.name, "name_in_report": report.name}
    rows = [
        {**common, "period_start": start, "period_end": end, "months": months_between(start, end),
         **report.figures(start, end), "source": "report"}
    ]
    previous = report.previous_period()
    if previous:
        p_start, p_end = previous
        figures = report.figures(p_start, p_end)
        if any(v is not None for v in figures.values()):
            rows.append({**common, "period_start": p_start, "period_end": p_end,
                         "months": months_between(p_start, p_end), **figures, "source": "comparative"})
    return rows


def build(reports: Path, out: Path) -> dict:
    by_year: dict[tuple[str, dt.date], dict] = {}
    failed: list[str] = []
    files = sorted(reports.glob("*/*.zip"))
    for path in files:
        try:
            for row in rows_for(path):
                key = (row["orgnr"], row["period_end"])
                # a year's own report beats the comparison column of a later one
                if key not in by_year or (row["source"] == "report" and by_year[key]["source"] != "report"):
                    by_year[key] = row
        except (ixbrl.ParseError, zipfile.BadZipFile, ValueError) as e:
            failed.append(f"{path.name}: {e}")
    rows = sorted(by_year.values(), key=lambda r: (r["orgnr"], r["period_end"]))
    out.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(rows, schema=SCHEMA)
    pq.write_table(table, out, compression="zstd")
    summary = {
        "report_files": len(files),
        "failed": failed,
        "rows": len(rows),
        "rows_from_reports": sum(r["source"] == "report" for r in rows),
        "rows_from_comparatives": sum(r["source"] == "comparative" for r in rows),
        "companies": len({r["orgnr"] for r in rows}),
    }
    out.with_suffix(".json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--reports", type=Path, default=Path("data/arsredovisningar/reports"))
    p.add_argument("--out", type=Path, default=Path("data/base/financials.parquet"))
    args = p.parse_args()
    summary = build(args.reports, args.out)
    print({k: v for k, v in summary.items() if k != "failed"}, "failed:", len(summary["failed"]))
    for line in summary["failed"][:5]:
        print("  ", line)


if __name__ == "__main__":
    main()
