import datetime as dt

import pytest

from annual import ixbrl

PAGE = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="{ix}"
      xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:se-gen-base="urn:gen" xmlns:se-cd-base="urn:cd">
<body>
<ix:header><ix:resources>
  <xbrli:context id="period0"><xbrli:entity><xbrli:identifier scheme="x">556000-0001</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="period1"><xbrli:entity><xbrli:identifier scheme="x">556000-0001</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2023-01-01</xbrli:startDate><xbrli:endDate>2023-12-31</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="balans0"><xbrli:entity><xbrli:identifier scheme="x">556000-0001</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:instant>2024-12-31</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="dim0"><xbrli:entity><xbrli:identifier scheme="x">556000-0001</xbrli:identifier>
    <xbrli:segment><x>member</x></xbrli:segment></xbrli:entity>
    <xbrli:period><xbrli:instant>2024-12-31</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:unit id="SEK"><xbrli:measure>iso4217:SEK</xbrli:measure></xbrli:unit>
</ix:resources></ix:header>
<p><ix:nonNumeric name="se-cd-base:ForetagetsNamn" contextRef="period0">Exempel AB</ix:nonNumeric>
   <ix:nonNumeric name="se-cd-base:Organisationsnummer" contextRef="period0">556000-0001</ix:nonNumeric>
   <ix:nonNumeric name="se-cd-base:RakenskapsarForstaDag" contextRef="period0">2024-01-01</ix:nonNumeric>
   <ix:nonNumeric name="se-cd-base:RakenskapsarSistaDag" contextRef="period0">2024-12-31</ix:nonNumeric></p>
<!-- the multi-year overview states net sales in thousands, the income statement exactly -->
<ix:nonFraction name="se-gen-base:Nettoomsattning" contextRef="period0" unitRef="SEK" scale="3" format="ixt:numspacecomma">1 235</ix:nonFraction>
<ix:nonFraction name="se-gen-base:Nettoomsattning" contextRef="period0" unitRef="SEK" scale="0" format="ixt:numspacecomma">1 234 567</ix:nonFraction>
<ix:nonFraction name="se-gen-base:Nettoomsattning" contextRef="period1" unitRef="SEK" scale="0" format="ixt:numspacecomma">900 000</ix:nonFraction>
<ix:nonFraction name="se-gen-base:AretsResultat" contextRef="period0" unitRef="SEK" scale="0" sign="-" format="ixt:numspacecomma">45 <b>678</b></ix:nonFraction>
<ix:nonFraction name="se-gen-base:Tillgangar" contextRef="balans0" unitRef="SEK" scale="0" format="ixt:numspacecomma">500 000</ix:nonFraction>
<ix:nonFraction name="se-gen-base:EgetKapital" contextRef="dim0" unitRef="SEK" scale="0" format="ixt:numspacecomma">1</ix:nonFraction>
<ix:nonFraction name="se-gen-base:MedelantaletAnstallda" contextRef="period0" scale="0" format="ixt:numcomma">3</ix:nonFraction>
</body></html>"""

V11 = "http://www.xbrl.org/2013/inlineXBRL"
V10 = "http://www.xbrl.org/2008/inlineXBRL"


@pytest.mark.parametrize(
    ("text", "fmt", "expected"),
    [
        ("1 234 567", "ixt:numspacecomma", 1234567.0),
        ("1 234,5", "ixt:numspacecomma", 1234.5),
        ("15,6", "ixt:numcomma", 15.6),
        ("1.234,5", "ixt:numdotcomma", 1234.5),
        ("1,234.5", "ixt:numcommadot", 1234.5),
        ("1,234.5", "ixt:num-dot-decimal", 1234.5),
        ("1 234,5", "ixt:num-comma-decimal", 1234.5),
        ("-", "ixt:zerodash", 0.0),
        ("", "ixt:numspacecomma", 0.0),
        ("12\n   ", "ixt:numspacecomma", 12.0),
        ("n/a", "ixt:numspacecomma", None),
    ],
)
def test_parse_number(text, fmt, expected):
    assert ixbrl.parse_number(text, fmt) == expected


@pytest.mark.parametrize("namespace", [V11, V10])
def test_header_and_figures(namespace):
    report = ixbrl.parse(PAGE.format(ix=namespace).encode("utf-8"))
    assert (report.name, report.orgnr, report.currency) == ("Exempel AB", "5560000001", "SEK")
    assert (report.period_start, report.period_end) == (dt.date(2024, 1, 1), dt.date(2024, 12, 31))
    figures = report.figures(report.period_start, report.period_end)
    assert figures["net_sales"] == 1234567.0  # the exact statement wins over the rounded overview
    assert figures["net_profit"] == -45678.0  # sign attribute, and text split over child elements
    assert figures["total_assets"] == 500000.0
    assert figures["employees"] == 3.0
    assert figures["equity"] is None  # reported only for a dimension member, not for the company
    assert figures["cash"] is None


def test_previous_period_comes_from_the_comparison_column():
    report = ixbrl.parse(PAGE.format(ix=V11).encode("utf-8"))
    previous = report.previous_period()
    assert previous == (dt.date(2023, 1, 1), dt.date(2023, 12, 31))
    assert report.figures(*previous)["net_sales"] == 900000.0


def test_broken_page_is_refused():
    with pytest.raises(ixbrl.ParseError):
        ixbrl.parse(b"<html><body>not closed")
