"""Parser for SCB's weekly bulk file (``scb_bulkfil_JE_*.txt``).

Tab-separated, ISO-8859-1, CRLF line endings, a header row and no quoting. Each line
ends with a trailing tab. Only the columns that carry information are read:
``ForAndrTyp`` and the ``m``-prefixed columns are change flags that are constant in the
free file.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

ENCODING = "iso-8859-1"

REQUIRED_COLUMNS = (
    "PeOrgNr",
    "Namn",
    "Foretagsnamn",
    "JurForm",
    "FtgStat",
    "Ng1",
    "Ng2",
    "Ng3",
    "Ng4",
    "Ng5",
    "RegDatKtid",
    "COAdress",
    "Gatuadress",
    "PostNr",
    "PostOrt",
)

# In the 12-digit PeOrgNr, organisation numbers are prefixed with 16; personal identity
# numbers start with the century (19, 20).
ORG_PREFIX = "16"
PERSON_LEGAL_FORM = "10"  # Fysiska personer
ESTATE_LEGAL_FORM = "91"  # Oskiftade dödsbon


class HeaderError(ValueError):
    """The file does not have the expected columns."""


@dataclass
class ParseStats:
    records: int = 0
    rejected: int = 0


@dataclass(frozen=True)
class Record:
    pe_org_nr: str
    name: str | None
    trade_name: str | None
    legal_form: str
    status: int | None
    sni: tuple[str, ...]
    registered: dt.date | None
    street: str | None
    co: str | None
    city: str | None
    postal_code: str | None

    @property
    def is_person(self) -> bool:
        return (
            not self.pe_org_nr.startswith(ORG_PREFIX)
            or self.legal_form in (PERSON_LEGAL_FORM, ESTATE_LEGAL_FORM)
        )

    @property
    def orgnr(self) -> str:
        """The 10-digit organisation number (only meaningful when not ``is_person``)."""
        return self.pe_org_nr[2:]


def _none_if_empty(value: str) -> str | None:
    value = value.strip()
    return value or None


def _date(value: str) -> dt.date | None:
    if len(value) != 8 or not value.isdigit():
        return None
    try:
        return dt.date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return None


def iter_records(lines: Iterable[str], stats: ParseStats | None = None) -> Iterator[Record]:
    """Parse a whole file: first line is the header, the rest are records."""
    stats = stats if stats is not None else ParseStats()
    it = iter(lines)
    header = next(it).rstrip("\r\n").split("\t")
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise HeaderError(f"missing columns: {missing}")
    ix = {name: header.index(name) for name in REQUIRED_COLUMNS}
    width = max(ix.values()) + 1
    sni_ix = [ix[f"Ng{i}"] for i in range(1, 6)]

    for line in it:
        row = line.rstrip("\r\n").split("\t")
        if len(row) < width or not row[ix["PeOrgNr"]].isdigit() or len(row[ix["PeOrgNr"]]) != 12:
            if line.strip():
                stats.rejected += 1
            continue
        stats.records += 1
        status = row[ix["FtgStat"]]
        yield Record(
            pe_org_nr=row[ix["PeOrgNr"]],
            name=_none_if_empty(row[ix["Namn"]]),
            trade_name=_none_if_empty(row[ix["Foretagsnamn"]]),
            legal_form=row[ix["JurForm"]].strip(),
            status=int(status) if status.isdigit() else None,
            sni=tuple(row[i] for i in sni_ix if row[i].strip()),
            registered=_date(row[ix["RegDatKtid"]]),
            street=_none_if_empty(row[ix["Gatuadress"]]),
            co=_none_if_empty(row[ix["COAdress"]]),
            city=_none_if_empty(row[ix["PostOrt"]]),
            postal_code=_none_if_empty(row[ix["PostNr"]]),
        )
