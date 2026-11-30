"""Parser for Bolagsverket's weekly bulk file (``bolagsverket_bulkfil.txt``).

The file looks like CSV but is not valid CSV:

* every field is double-quoted and fields are separated by ``;``
* an embedded quote is written as ``\\"``; a backslash is otherwise a literal character
* structured values are packed into one field, with ``$`` between parts and ``|``
  between list items
* codes carry a type suffix, e.g. ``AB-ORGFO``, ``5560125790$ORGNR-IDORG``

One record normally occupies one physical line. Records are nevertheless grouped by
their start signature (``"<id>$<TYPE>-IDORG";``) so that a line break inside a quoted
field cannot shift the rest of the file.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

EXPECTED_HEADER = (
    "organisationsidentitet",
    "namnskyddslopnummer",
    "registreringsland",
    "organisationsnamn",
    "organisationsform",
    "avregistreringsdatum",
    "avregistreringsorsak",
    "pagandeAvvecklingsEllerOmstruktureringsforfarande",
    "registreringsdatum",
    "verksamhetsbeskrivning",
    "postadress",
)
N_FIELDS = len(EXPECTED_HEADER)

# A quoted field in which a backslash escapes the next character.
_FIELD = r'"([^"\\]*(?:\\.[^"\\]*)*)"'
_RECORD = re.compile(";".join([_FIELD] * N_FIELDS) + r"\r?\n?", re.S)
_RECORD_START = re.compile(r'"[^"$;]{1,20}\$[A-Z_0-9]+-IDORG";')
_NAME_ITEM = re.compile(r"^(.*?)\$([A-Z_0-9]+)-ORGNAM\$([^$]*)(?:\$(.*))?$", re.S)

PRIMARY_NAME_TYPE = "FORETAGSNAMN"

# Identity types and legal forms that denote a natural person or a deceased person's
# estate. Their identifier is a personal identity number, so they are left out.
PERSON_ID_TYPES = frozenset({"PERSON", "DODSBO"})
PERSON_LEGAL_FORMS = frozenset({"E"})


class HeaderError(ValueError):
    """The file does not start with the expected column names."""


@dataclass
class ParseStats:
    records: int = 0
    recovered: int = 0
    rejected: int = 0
    multiline: int = 0
    reject_samples: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Name:
    name: str
    type: str
    registered: dt.date | None
    note: str | None  # for a secondary name: the part of the business it covers


@dataclass(frozen=True)
class Record:
    id: str
    id_type: str
    serial: int | None  # namnskyddslöpnummer
    country: str
    names: tuple[Name, ...]
    legal_form: str
    deregistered: dt.date | None
    dereg_reason: str | None
    proceedings: tuple[tuple[str, dt.date | None], ...]
    registered: dt.date | None
    description: str | None
    street: str | None
    co: str | None
    city: str | None
    postal_code: str | None
    address_country: str | None

    @property
    def is_person(self) -> bool:
        return self.id_type in PERSON_ID_TYPES or self.legal_form in PERSON_LEGAL_FORMS

    @property
    def primary_name(self) -> str | None:
        for n in self.names:
            if n.type == PRIMARY_NAME_TYPE:
                return n.name
        return self.names[0].name if self.names else None


def check_header(line: str) -> None:
    cols = tuple(line.lstrip("﻿").rstrip("\r\n").split(";"))
    if cols != EXPECTED_HEADER:
        raise HeaderError(f"unexpected header: {cols!r}")


def _split_lenient(text: str) -> tuple[str, ...] | None:
    """Fallback for a record the strict pattern rejects.

    Splits on the ``";"`` field boundary. This is right when a field ends in a literal
    backslash, the one case the strict pattern misreads.
    """
    body = text.rstrip("\r\n")
    if len(body) < 2 or body[0] != '"' or body[-1] != '"':
        return None
    parts = body[1:-1].split('";"')
    return tuple(parts) if len(parts) == N_FIELDS else None


def iter_raw_records(lines: Iterable[str], stats: ParseStats | None = None) -> Iterator[tuple[str, ...]]:
    """Yield the 11 raw (still escaped) fields of each record after the header.

    ``lines`` must yield physical lines with their line endings, header excluded.
    """
    stats = stats if stats is not None else ParseStats()

    def emit(text: str, n_lines: int) -> Iterator[tuple[str, ...]]:
        stats.records += 1
        if n_lines > 1:
            stats.multiline += 1
        m = _RECORD.fullmatch(text)
        if m:
            yield m.groups()
            return
        parts = _split_lenient(text)
        if parts is not None:
            stats.recovered += 1
            yield parts
            return
        stats.rejected += 1
        if len(stats.reject_samples) < 20:
            stats.reject_samples.append(text[:300])

    buf: list[str] = []
    for line in lines:
        if buf and _RECORD_START.match(line):
            yield from emit("".join(buf), len(buf))
            buf = []
        buf.append(line)
    if buf:
        yield from emit("".join(buf), len(buf))


def _unescape(value: str) -> str:
    return value.replace('\\"', '"') if "\\" in value else value


def _code(value: str) -> str:
    """``AB-ORGFO`` -> ``AB``."""
    return value.rpartition("-")[0] if "-" in value else value


def _date(value: str) -> dt.date | None:
    if not value or value == "null":
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


def _none_if_empty(value: str) -> str | None:
    value = value.strip()
    return value or None


def _parse_names(value: str) -> tuple[Name, ...]:
    names: list[Name] = []
    for item in value.split("|"):
        m = _NAME_ITEM.match(item)
        if m:
            name, type_, date, note = m.groups()
            names.append(Name(name.strip(), type_, _date(date), _none_if_empty(note or "")))
        elif names and item:
            # A "|" inside free text: glue it back onto the previous item.
            prev = names[-1]
            if prev.note is not None:
                names[-1] = Name(prev.name, prev.type, prev.registered, f"{prev.note}|{item}")
            else:
                names[-1] = Name(f"{prev.name}|{item}", prev.type, prev.registered, None)
        elif item:
            names.append(Name(item.strip(), "UNKNOWN", None, None))
    return tuple(names)


def _parse_proceedings(value: str) -> tuple[tuple[str, dt.date | None], ...]:
    out = []
    for item in value.split("|"):
        if not item:
            continue
        code, _, date = item.partition("$")
        out.append((_code(code), _date(date)))
    return tuple(out)


def _parse_address(value: str) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """``street$c/o$city$postal code$SE-LAND`` -> parts (missing ones are ``None``)."""
    if not value:
        return (None, None, None, None, None)
    head, *tail = value.rsplit("$", 3)
    if len(tail) != 3:
        return (_none_if_empty(value), None, None, None, None)
    street, _, co = head.partition("$")
    city, postal_code, country = tail
    return (
        _none_if_empty(street),
        _none_if_empty(co),
        _none_if_empty(city),
        _none_if_empty(postal_code.replace(" ", "")),
        _none_if_empty(_code(country)),
    )


def parse_record(raw: tuple[str, ...]) -> Record:
    ident, serial, country, names, form, dereg, reason, proceedings, reg, description, address = (
        _unescape(f) for f in raw
    )
    id_value, _, id_type = ident.partition("$")
    street, co, city, postal_code, address_country = _parse_address(address)
    return Record(
        id=id_value,
        id_type=_code(id_type),
        serial=int(serial) if serial.isdigit() else None,
        country=_code(country),
        names=_parse_names(names),
        legal_form=_code(form),
        deregistered=_date(dereg),
        dereg_reason=_none_if_empty(_code(reason)),
        proceedings=_parse_proceedings(proceedings),
        registered=_date(reg),
        description=_none_if_empty(description),
        street=street,
        co=co,
        city=city,
        postal_code=postal_code,
        address_country=address_country,
    )


def iter_records(lines: Iterable[str], stats: ParseStats | None = None) -> Iterator[Record]:
    """Parse a whole file: first line is the header, the rest are records."""
    it = iter(lines)
    check_header(next(it))
    for raw in iter_raw_records(it, stats):
        yield parse_record(raw)
