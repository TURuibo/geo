"""Turn the two raw bulk files into typed Parquet files, legal entities only.

Natural persons (sole traders) and estates are dropped here: their identifier is a
personal identity number, and SCB's file carries their names and home addresses.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import bolagsverket, scb

BATCH = 200_000

BV_SCHEMA = pa.schema(
    [
        ("orgnr", pa.string()),
        ("serial", pa.int32()),
        ("name", pa.string()),
        ("names_other", pa.list_(pa.string())),
        ("legal_form", pa.string()),
        ("registered", pa.date32()),
        ("deregistered", pa.date32()),
        ("dereg_reason", pa.string()),
        ("proceedings", pa.string()),
        ("description", pa.string()),
        ("street", pa.string()),
        ("co", pa.string()),
        ("city", pa.string()),
        ("postal_code", pa.string()),
    ]
)

SCB_SCHEMA = pa.schema(
    [
        ("orgnr", pa.string()),
        ("name", pa.string()),
        ("trade_name", pa.string()),
        ("legal_form", pa.string()),
        ("status", pa.int8()),
        ("sni1", pa.string()),
        ("sni2", pa.string()),
        ("sni3", pa.string()),
        ("sni4", pa.string()),
        ("sni5", pa.string()),
        ("registered", pa.date32()),
        ("street", pa.string()),
        ("co", pa.string()),
        ("city", pa.string()),
        ("postal_code", pa.string()),
    ]
)


@contextmanager
def open_text(path: Path, encoding: str) -> Iterator[io.TextIOBase]:
    """Open a ``.txt`` file, or the single ``.txt`` member of a ``.zip``."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as zf:
            members = [m for m in zf.infolist() if m.filename.lower().endswith(".txt")]
            if len(members) != 1:
                raise ValueError(f"{path}: expected one .txt member, found {len(members)}")
            with zf.open(members[0]) as raw:
                # newline="" keeps \r\n intact so the parsers see real line ends
                yield io.TextIOWrapper(raw, encoding=encoding, newline="")
    else:
        with open(path, encoding=encoding, newline="") as f:
            yield f


def _write(rows: Iterator[tuple], schema: pa.Schema, out: Path) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with pq.ParquetWriter(out, schema, compression="zstd") as writer:
        batch: list[tuple] = []

        def flush() -> None:
            columns = list(zip(*batch, strict=True))
            arrays = [pa.array(col, type=f.type) for col, f in zip(columns, schema, strict=True)]
            writer.write_table(pa.Table.from_arrays(arrays, schema=schema))
            batch.clear()

        for row in rows:
            batch.append(row)
            n += 1
            if len(batch) >= BATCH:
                flush()
        if batch:
            flush()
    return n


def _format_proceedings(items: tuple[tuple[str, object], ...]) -> str | None:
    """``(("LI", date),)`` -> ``"LI:2024-06-04"``; newest first, ``;`` between items."""
    if not items:
        return None
    ordered = sorted(items, key=lambda it: (it[1] is None, str(it[1])), reverse=True)
    return ";".join(f"{code}:{date.isoformat() if date else ''}" for code, date in ordered)


def stage_bolagsverket(src: Path, out: Path) -> dict:
    stats = bolagsverket.ParseStats()
    counts = {"persons_excluded": 0, "bad_id": 0}

    def rows() -> Iterator[tuple]:
        with open_text(src, "utf-8") as f:
            for r in bolagsverket.iter_records(f, stats):
                if r.is_person:
                    counts["persons_excluded"] += 1
                    continue
                if len(r.id) != 10 or not r.id.isdigit():
                    counts["bad_id"] += 1
                    continue
                primary = r.primary_name
                others = [n.name for n in r.names if n.name and n.name != primary]
                yield (
                    r.id,
                    r.serial,
                    primary,
                    others,
                    r.legal_form,
                    r.registered,
                    r.deregistered,
                    r.dereg_reason,
                    _format_proceedings(r.proceedings),
                    r.description,
                    r.street,
                    r.co,
                    r.city,
                    r.postal_code,
                )

    written = _write(rows(), BV_SCHEMA, out)
    return {
        "records": stats.records,
        "recovered_malformed": stats.recovered,
        "rejected_malformed": stats.rejected,
        "multiline_records": stats.multiline,
        "reject_samples": stats.reject_samples,
        **counts,
        "rows_written": written,
    }


def stage_scb(src: Path, out: Path) -> dict:
    stats = scb.ParseStats()
    counts = {"persons_excluded": 0}

    def rows() -> Iterator[tuple]:
        with open_text(src, scb.ENCODING) as f:
            for r in scb.iter_records(f, stats):
                if r.is_person:
                    counts["persons_excluded"] += 1
                    continue
                sni = r.sni + (None,) * (5 - len(r.sni))
                yield (
                    r.orgnr,
                    r.name,
                    r.trade_name,
                    r.legal_form,
                    r.status,
                    *sni[:5],
                    r.registered,
                    r.street,
                    r.co,
                    r.city,
                    r.postal_code,
                )

    written = _write(rows(), SCB_SCHEMA, out)
    return {
        "records": stats.records,
        "rejected_malformed": stats.rejected,
        **counts,
        "rows_written": written,
    }
