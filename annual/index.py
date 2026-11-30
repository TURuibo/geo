"""Index every digitally filed annual report in Bolagsverket's weekly bulk archives.

The archives (about 1,500 zip files, 140 GB) sit on an open server. Each member is one
report, named ``<orgnr>_<fiscal year end>.zip``. This script reads only the directory of
each archive and writes one row per report, so that single reports can be fetched later
without downloading whole archives.

Usage: python -m annual.index [--out data/arsredovisningar]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from xml.etree import ElementTree as ET

import pyarrow as pa
import pyarrow.parquet as pq
import requests

from .remotezip import RangeError, list_members

BASE = "https://vardefulla-datamangder.bolagsverket.se/arsredovisningar-bulkfiler"
USER_AGENT = "company-base-table/0.1 (annual report index)"
MEMBER = re.compile(r"^(\d{10})_(\d{4}-\d{2}-\d{2})\.zip$")


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def list_archives(s: requests.Session) -> list[dict]:
    """All archive keys with size and modification time, from the server's own listing."""
    archives: list[dict] = []
    marker = None
    while True:
        params = {"prefix": "arsredovisningar/", "delimiter": "\\"}
        if marker:
            params["marker"] = marker
        r = s.get(BASE, params=params, timeout=60)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
        for c in root.findall(f"{ns}Contents"):
            archives.append(
                {
                    "key": c.findtext(f"{ns}Key"),
                    "size": int(c.findtext(f"{ns}Size")),
                    "modified": c.findtext(f"{ns}LastModified"),
                }
            )
        if root.findtext(f"{ns}IsTruncated") == "true" and archives:
            marker = root.findtext(f"{ns}NextMarker") or archives[-1]["key"]
        else:
            return archives


def index_archive(s: requests.Session, archive: dict) -> list[tuple]:
    infos, _ = list_members(s, f"{BASE}/{archive['key']}", archive["size"])
    rows = []
    for info in infos:
        m = MEMBER.match(info.filename)
        rows.append(
            (
                m[1] if m else None,
                m[2] if m else None,
                archive["key"],
                info.filename,
                info.header_offset,
                info.compress_size,
                info.file_size,
                info.CRC,
                info.compress_type,
                len(info.extra),
            )
        )
    return rows


SCHEMA = pa.schema(
    [
        ("orgnr", pa.string()),
        ("period_end", pa.string()),
        ("archive", pa.string()),
        ("member", pa.string()),
        ("header_offset", pa.int64()),
        ("compress_size", pa.int64()),
        ("file_size", pa.int64()),
        ("crc", pa.int64()),
        ("compress_type", pa.int16()),
        ("extra_len", pa.int32()),
    ]
)


def build(out: Path, workers: int = 8) -> None:
    out.mkdir(parents=True, exist_ok=True)
    s = session()
    archives = list_archives(s)
    (out / "index_files.json").write_text(json.dumps(archives), encoding="utf-8")
    print(f"{len(archives):,} archives, {sum(a['size'] for a in archives) / 1e9:.1f} GB", flush=True)

    rows: list[tuple] = []
    failed: list[str] = []
    with ThreadPoolExecutor(workers) as pool:
        jobs = {pool.submit(index_archive, s, a): a for a in archives}
        for done, job in enumerate(as_completed(jobs), 1):
            try:
                rows.extend(job.result())
            except (RangeError, OSError, ValueError) as e:
                failed.append(jobs[job]["key"])
                print(f"failed {jobs[job]['key']}: {e}", file=sys.stderr, flush=True)
            if done % 100 == 0:
                print(f"{done:,}/{len(archives):,} archives, {len(rows):,} reports", flush=True)

    rows.sort(key=lambda r: (r[0] or "", r[1] or "", r[2]))
    table = pa.Table.from_arrays([pa.array(col, type=f.type) for col, f in zip(zip(*rows, strict=True), SCHEMA, strict=True)], schema=SCHEMA)
    pq.write_table(table, out / "index_reports.parquet", compression="zstd")
    (out / "index_failed.json").write_text(json.dumps(failed), encoding="utf-8")
    print(f"{len(rows):,} reports indexed, {len(failed)} archives failed", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=Path("data/arsredovisningar"))
    p.add_argument("--workers", type=int, default=8)
    args = p.parse_args()
    build(args.out, args.workers)


if __name__ == "__main__":
    main()
