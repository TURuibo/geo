"""Read key figures out of a Swedish annual report filed as inline XBRL.

A report is an XHTML page in which every reported number is wrapped in an
``ix:nonFraction`` element that names the concept (``se-gen-base:Nettoomsattning``), the
period it belongs to (through a context), and how the printed text maps to a number
(``format``, ``scale``, ``sign``).
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

XBRLI = "{http://www.xbrl.org/2003/instance}"

# column name -> concept (local name in the Swedish taxonomy), duration or instant
CONCEPTS = {
    "net_sales": ("Nettoomsattning", "duration"),
    "operating_income": ("RorelseintakterLagerforandringarMm", "duration"),
    "personnel_costs": ("Personalkostnader", "duration"),
    "operating_profit": ("Rorelseresultat", "duration"),
    "profit_after_financial": ("ResultatEfterFinansiellaPoster", "duration"),
    "net_profit": ("AretsResultat", "duration"),
    "employees": ("MedelantaletAnstallda", "duration"),
    "total_assets": ("Tillgangar", "instant"),
    "equity": ("EgetKapital", "instant"),
    "cash": ("KassaBank", "instant"),
}

_SPACES = re.compile(r"[\s   ]")


class ParseError(ValueError):
    pass


@dataclass(frozen=True)
class Fact:
    concept: str
    start: dt.date | None  # None for a balance-sheet (instant) fact
    end: dt.date
    value: float
    scale: int
    unit: str | None


@dataclass
class Report:
    name: str | None = None
    orgnr: str | None = None
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    currency: str | None = None
    facts: list[Fact] = field(default_factory=list)

    def value(self, concept: str, start: dt.date | None, end: dt.date) -> float | None:
        """The most exactly stated value of a concept for one period."""
        hits = [f for f in self.facts if f.concept == concept and f.start == start and f.end == end]
        return min(hits, key=lambda f: f.scale).value if hits else None

    def figures(self, start: dt.date, end: dt.date) -> dict[str, float | None]:
        """Key figures for the financial year ``start``..``end``."""
        return {
            column: self.value(concept, start if kind == "duration" else None, end)
            for column, (concept, kind) in CONCEPTS.items()
        }

    def previous_period(self) -> tuple[dt.date, dt.date] | None:
        """The comparison year: the reported period that ends the day before this one starts."""
        if self.period_start is None:
            return None
        end = self.period_start - dt.timedelta(days=1)
        starts = {f.start for f in self.facts if f.start is not None and f.end == end}
        return (max(starts), end) if starts else None


def parse_number(text: str, fmt: str | None) -> float | None:
    """Turn the printed text of a fact into a number, following its ``format``."""
    text = _SPACES.sub("", text or "")
    fmt = (fmt or "").split(":")[-1].lower()
    if "zerodash" in fmt or "fixed-zero" in fmt or text in ("", "-", "–", "—"):
        return 0.0
    if fmt.endswith("comma") or fmt.endswith("comma-decimal"):
        text = text.replace(".", "").replace(",", ".")  # 1.234,5 or 1 234,5
    else:
        text = text.replace(",", "")  # 1,234.5
    try:
        return float(text)
    except ValueError:
        return None


def _date(text: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat((text or "").strip()[:10])
    except ValueError:
        return None


def _local(name: str | None) -> str:
    return (name or "").rpartition(":")[2]


def _inline(root: ET.Element, kind: str) -> list[ET.Element]:
    """Inline XBRL elements of one kind, whichever version of the standard the file uses."""
    return [el for el in root.iter() if isinstance(el.tag, str) and el.tag.endswith("}" + kind) and "inlineXBRL" in el.tag]


def parse(xhtml: bytes) -> Report:
    try:
        root = ET.fromstring(xhtml)
    except ET.ParseError as e:
        raise ParseError(str(e)) from e

    # contexts without dimensions: the plain company-level periods
    periods: dict[str, tuple[dt.date | None, dt.date]] = {}
    for ctx in root.iter(f"{XBRLI}context"):
        if ctx.find(f".//{XBRLI}segment") is not None or ctx.find(f"{XBRLI}scenario") is not None:
            continue
        period = ctx.find(f"{XBRLI}period")
        if period is None:
            continue
        instant = _date(period.findtext(f"{XBRLI}instant"))
        start, end = _date(period.findtext(f"{XBRLI}startDate")), _date(period.findtext(f"{XBRLI}endDate"))
        if instant:
            periods[ctx.get("id")] = (None, instant)
        elif start and end:
            periods[ctx.get("id")] = (start, end)

    units = {u.get("id"): "".join(u.itertext()).strip() for u in root.iter(f"{XBRLI}unit")}

    report = Report()
    for el in _inline(root, "nonNumeric"):
        concept, text = _local(el.get("name")), "".join(el.itertext()).strip()
        if concept == "ForetagetsNamn" and report.name is None:
            report.name = text
        elif concept == "Organisationsnummer" and report.orgnr is None:
            report.orgnr = re.sub(r"\D", "", text)
        elif concept == "RakenskapsarForstaDag" and report.period_start is None:
            report.period_start = _date(text)
        elif concept == "RakenskapsarSistaDag" and report.period_end is None:
            report.period_end = _date(text)

    for el in _inline(root, "nonFraction"):
        period = periods.get(el.get("contextRef"))
        if period is None:
            continue
        number = parse_number("".join(el.itertext()), el.get("format"))
        if number is None:
            continue
        scale = int(el.get("scale") or 0)
        value = number * 10**scale * (-1 if el.get("sign") == "-" else 1)
        unit = units.get(el.get("unitRef"))
        if unit and unit.startswith("iso4217:") and report.currency is None:
            report.currency = unit.split(":")[1]
        report.facts.append(Fact(_local(el.get("name")), period[0], period[1], value, scale, unit))
    return report
