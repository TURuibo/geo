import datetime as dt

import pytest

from companies import bolagsverket as bv

HEADER = ";".join(bv.EXPECTED_HEADER) + "\n"


def line(*fields: str) -> str:
    assert len(fields) == bv.N_FIELDS
    return ";".join(f'"{f}"' for f in fields) + "\n"


def record(**overrides: str) -> str:
    fields = {
        "id": "5560000001$ORGNR-IDORG",
        "serial": "",
        "country": "SE-LAND",
        "names": "Exempel Aktiebolag$FORETAGSNAMN-ORGNAM$1990-01-02",
        "form": "AB-ORGFO",
        "dereg": "",
        "reason": "",
        "proceedings": "",
        "reg": "1990-01-02",
        "description": "Handel med exempel.",
        "address": "Storgatan 1$$EXEMPELSTAD$11122$SE-LAND",
    }
    fields.update(overrides)
    return line(*fields.values())


def parse(*lines: str, stats: bv.ParseStats | None = None) -> list[bv.Record]:
    return list(bv.iter_records([HEADER, *lines], stats))


def test_plain_record():
    (r,) = parse(record())
    assert (r.id, r.id_type, r.legal_form, r.country) == ("5560000001", "ORGNR", "AB", "SE")
    assert r.primary_name == "Exempel Aktiebolag"
    assert r.names[0].registered == dt.date(1990, 1, 2)
    assert r.registered == dt.date(1990, 1, 2)
    assert (r.deregistered, r.dereg_reason, r.proceedings, r.serial) == (None, None, (), None)
    assert (r.street, r.co, r.city, r.postal_code, r.address_country) == (
        "Storgatan 1", None, "EXEMPELSTAD", "11122", "SE",
    )
    assert not r.is_person


def test_escaped_quotes_and_semicolons_inside_a_field():
    (r,) = parse(record(description='Marknadsföring genom \\"influencers\\"; och annat.'))
    assert r.description == 'Marknadsföring genom "influencers"; och annat.'


def test_field_ending_with_an_escaped_quote():
    (r,) = parse(record(description='Kallas \\"Bolaget\\"'))
    assert r.description == 'Kallas "Bolaget"'
    assert r.city == "EXEMPELSTAD"


def test_literal_backslash_is_kept():
    (r,) = parse(record(description="företag\\myndigheter", address="Vägen 12\\16$C\\o Test$ORT$12345$SE-LAND"))
    assert r.description == "företag\\myndigheter"
    assert (r.street, r.co) == ("Vägen 12\\16", "C\\o Test")


def test_field_ending_with_a_literal_backslash_is_recovered():
    stats = bv.ParseStats()
    (r,) = parse(record(description="slutar med backslash\\"), stats=stats)
    assert r.description == "slutar med backslash\\"
    assert (stats.recovered, stats.rejected) == (1, 0)


def test_line_break_inside_a_field_does_not_shift_later_records():
    stats = bv.ParseStats()
    first = record(description="rad ett\nrad två")
    second = record(id="5560000002$ORGNR-IDORG")
    a, b = parse(*first.splitlines(keepends=True), second, stats=stats)
    assert a.description == "rad ett\nrad två"
    assert b.id == "5560000002"
    assert (stats.records, stats.multiline, stats.rejected) == (2, 1, 0)


def test_garbage_record_is_rejected_and_the_next_one_survives():
    stats = bv.ParseStats()
    broken = '"5560000003$ORGNR-IDORG";"";"too few fields"\n'
    (r,) = parse(broken, record(), stats=stats)
    assert r.id == "5560000001"
    assert (stats.records, stats.rejected) == (2, 1)
    assert stats.reject_samples


def test_several_names_with_note_containing_separators():
    names = (
        "Huvudnamnet AB$FORETAGSNAMN-ORGNAM$2001-05-06"
        "|Bifirman$SARS_FORNAMN-ORGNAM$2003-01-01$För den del som avser a|b och ${=}"
        "|Foreign Name Ltd$FORNAMN_FRSPRAK-ORGNAM$2004-02-02"
    )
    (r,) = parse(record(names=names))
    assert [n.name for n in r.names] == ["Huvudnamnet AB", "Bifirman", "Foreign Name Ltd"]
    assert [n.type for n in r.names] == ["FORETAGSNAMN", "SARS_FORNAMN", "FORNAMN_FRSPRAK"]
    assert r.names[1].note == "För den del som avser a|b och ${=}"
    assert r.primary_name == "Huvudnamnet AB"


def test_deregistration_and_proceedings():
    (r,) = parse(
        record(
            dereg="2020-03-04",
            reason="KKAV-AVORG",
            proceedings="|LI-AVOMFO$2019-01-02|KK-AVOMFO$2019-06-07",
        )
    )
    assert (r.deregistered, r.dereg_reason) == (dt.date(2020, 3, 4), "KKAV")
    assert r.proceedings == (("LI", dt.date(2019, 1, 2)), ("KK", dt.date(2019, 6, 7)))


def test_null_dates_and_empty_address():
    (r,) = parse(record(reg="null", dereg="null", address=""))
    assert (r.registered, r.deregistered) == (None, None)
    assert (r.street, r.co, r.city, r.postal_code) == (None, None, None, None)


@pytest.mark.parametrize(
    ("ident", "form"),
    [
        ("198001010000$PERSON-IDORG", "E-ORGFO"),
        ("5560000009$ORGNR-IDORG", "E-ORGFO"),
        ("5560000008$DODSBO-IDORG", "HB-ORGFO"),
    ],
)
def test_natural_persons_and_estates_are_flagged(ident, form):
    (r,) = parse(record(id=ident, form=form))
    assert r.is_person


def test_serial_number():
    (r,) = parse(record(serial="2"))
    assert r.serial == 2


def test_unexpected_header_is_refused():
    with pytest.raises(bv.HeaderError):
        list(bv.iter_records(["a;b;c\n", record()]))


def test_header_with_byte_order_mark_is_accepted():
    assert len(list(bv.iter_records(["﻿" + HEADER, record()]))) == 1
