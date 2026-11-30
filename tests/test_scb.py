import datetime as dt

import pytest

from companies import scb

COLUMNS = [
    "ForAndrTyp", "COAdress", "Foretagsnamn", "FtgStat", "Gatuadress", "JEStat", "JurForm", "Namn",
    "Ng1", "Ng2", "Ng3", "Ng4", "Ng5", "PeOrgNr", "PostNr", "PostOrt", "RegDatKtid", "Reklamsparrtyp",
]
HEADER = "\t".join(COLUMNS) + "\t\r\n"


def line(**overrides: str) -> str:
    row = dict.fromkeys(COLUMNS, "")
    row.update(
        ForAndrTyp="1", FtgStat="1", JEStat="1", JurForm="49", Namn="EXEMPEL AB", Ng1="62100",
        PeOrgNr="165560000001", PostNr="11122", PostOrt="EXEMPELSTAD", RegDatKtid="19900102",
        Gatuadress="STORGATAN 1", Reklamsparrtyp="1",
    )
    row.update(overrides)
    return "\t".join(row.values()) + "\t\r\n"


def parse(*lines: str, stats: scb.ParseStats | None = None) -> list[scb.Record]:
    return list(scb.iter_records([HEADER, *lines], stats))


def test_plain_record():
    (r,) = parse(line())
    assert (r.orgnr, r.name, r.legal_form, r.status) == ("5560000001", "EXEMPEL AB", "49", 1)
    assert r.sni == ("62100",)
    assert r.registered == dt.date(1990, 1, 2)
    assert (r.street, r.co, r.city, r.postal_code, r.trade_name) == (
        "STORGATAN 1", None, "EXEMPELSTAD", "11122", None,
    )
    assert not r.is_person


def test_all_five_industry_codes_in_rank_order():
    (r,) = parse(line(Ng1="62100", Ng2="62200", Ng3="63100", Ng4="70200", Ng5="85590"))
    assert r.sni == ("62100", "62200", "63100", "70200", "85590")


@pytest.mark.parametrize(
    ("pe_org_nr", "legal_form"),
    [
        ("198001010000", "10"),  # sole trader under a personal identity number
        ("200001010000", "10"),
        ("165560000002", "10"),  # natural person under an assigned number
        ("165560000003", "91"),  # estate of a deceased person
    ],
)
def test_natural_persons_and_estates_are_flagged(pe_org_nr, legal_form):
    (r,) = parse(line(PeOrgNr=pe_org_nr, JurForm=legal_form))
    assert r.is_person


def test_missing_and_invalid_dates():
    a, b = parse(line(RegDatKtid=""), line(RegDatKtid="20251340"))
    assert (a.registered, b.registered) == (None, None)


def test_short_or_malformed_lines_are_counted_not_parsed():
    stats = scb.ParseStats()
    (r,) = parse("1\tonly\tthree\r\n", line(PeOrgNr="not-a-number"), line(), stats=stats)
    assert r.orgnr == "5560000001"
    assert (stats.records, stats.rejected) == (1, 2)


def test_latin1_text_round_trips(tmp_path):
    path = tmp_path / "scb.txt"
    path.write_bytes((HEADER + line(Namn="ÅKERI ÖSTRA ÄNGEN AB")).encode(scb.ENCODING))
    with open(path, encoding=scb.ENCODING, newline="") as f:
        (r,) = scb.iter_records(f)
    assert r.name == "ÅKERI ÖSTRA ÄNGEN AB"


def test_missing_column_is_refused():
    with pytest.raises(scb.HeaderError):
        list(scb.iter_records(["PeOrgNr\tNamn\r\n"]))
