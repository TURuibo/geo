"""Download the annual reports of chosen companies, one small range request each.

Needs the index built by ``annual.index``. Reports land in
``data/arsredovisningar/reports/<orgnr>/<orgnr>_<fiscal year end>.zip``, each a zip that
holds the report as one inline XBRL (``.xhtml``) file, exactly as Bolagsverket publishes it.

Usage: python -m annual.fetch --rows data/dashboard/ai_bolag.json
       python -m annual.fetch --orgnr 5567037485 --orgnr 5560125790
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import duckdb

from .index import BASE, session
from .remotezip import RangeError, read_entry

ARCHIVE = re.compile(r"arsredovisningar/(\d{4})/(\d+)_(\d+)\.zip$")


def archive_order(key: str) -> tuple[int, int, int]:
    """Archives sort by year, week and part: a later one holds the later filing."""
    m = ARCHIVE.search(key)
    return (int(m[1]), int(m[2]), int(m[3])) if m else (0, 0, 0)


def wanted_reports(index_dir: Path, orgnrs: list[str]) -> list[dict]:
    """Index rows for the companies, one per (company, fiscal year end): the latest filing."""
    con = duckdb.connect()
    con.execute("CREATE TABLE want (orgnr VARCHAR PRIMARY KEY)")
    con.executemany("INSERT INTO want VALUES (?)", [(o,) for o in sorted(set(orgnrs))])
    rows = con.execute(
        f"SELECT i.* FROM '{index_dir / 'index_reports.parquet'}' i JOIN want USING (orgnr) WHERE period_end IS NOT NULL"
    ).fetchall()
    columns = [d[0] for d in con.description]
    latest: dict[tuple[str, str], dict] = {}
    for row in map(lambda r: dict(zip(columns, r, strict=True)), rows):
        key = (row["orgnr"], row["period_end"])
        if key not in latest or archive_order(row["archive"]) > archive_order(latest[key]["archive"]):
            latest[key] = row
    return sorted(latest.values(), key=lambda r: (r["orgnr"], r["period_end"]))


def fetch(index_dir: Path, orgnrs: list[str], out: Path, workers: int = 8) -> dict:
    sizes = {a["key"]: a["size"] for a in json.loads((index_dir / "index_files.json").read_text(encoding="utf-8"))}
    reports = wanted_reports(index_dir, orgnrs)
    s = session()

    def one(row: dict) -> tuple[dict, int]:
        dest = out / row["orgnr"] / f"{row['orgnr']}_{row['period_end']}.zip"
        if dest.exists() and dest.stat().st_size == row["file_size"]:
            return row, 0
        data = read_entry(
            s,
            f"{BASE}/{row['archive']}",
            sizes[row["archive"]],
            name=row["member"],
            header_offset=row["header_offset"],
            compress_size=row["compress_size"],
            compress_type=row["compress_type"],
            crc=row["crc"],
            extra_len=row["extra_len"],
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return row, len(data)

    done = bytes_new = 0
    failed: list[str] = []
    with ThreadPoolExecutor(workers) as pool:
        jobs = {pool.submit(one, r): r for r in reports}
        for job in as_completed(jobs):
            try:
                bytes_new += job.result()[1]
            except (RangeError, OSError) as e:
                failed.append(jobs[job]["member"])
                print(f"failed {jobs[job]['member']}: {e}", file=sys.stderr, flush=True)
            done += 1
            if done % 1000 == 0:
                print(f"{done:,}/{len(reports):,} reports", flush=True)
    summary = {
        "companies_asked": len(set(orgnrs)),
        "companies_with_reports": len({r["orgnr"] for r in reports}),
        "reports": len(reports),
        "downloaded_bytes": bytes_new,
        "failed": failed,
    }
    (out / "fetch_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--rows", type=Path, help="JSON file with a 'rows' list (or a plain list) of objects that have 'orgnr'")
    p.add_argument("--orgnr", action="append", default=[], help="a 10-digit organisation number; repeatable")
    p.add_argument("--index", type=Path, default=Path("data/arsredovisningar"))
    p.add_argument("--out", type=Path, default=Path("data/arsredovisningar/reports"))
    p.add_argument("--workers", type=int, default=8)
    args = p.parse_args()
    orgnrs = list(args.orgnr)
    if args.rows:
        loaded = json.loads(args.rows.read_text(encoding="utf-8"))
        orgnrs += [r["orgnr"] for r in (loaded["rows"] if isinstance(loaded, dict) else loaded)]
    if not orgnrs:
        p.error("give --rows or --orgnr")
    args.out.mkdir(parents=True, exist_ok=True)
    summary = fetch(args.index, orgnrs, args.out, args.workers)
    print(json.dumps({k: v for k, v in summary.items() if k != "failed"}), f"failed: {len(summary['failed'])}")


if __name__ == "__main__":
    main()
