import datetime as dt
import json
import zipfile

import duckdb
import pytest

from companies import bolagsverket as bv
from companies import build, scb
from companies.fetch import MANIFEST

SCB_COLUMNS = [
    "ForAndrTyp", "COAdress", "Foretagsnamn", "FtgStat", "Gatuadress", "JEStat", "JurForm", "Namn",
    "Ng1", "Ng2", "Ng3", "Ng4", "Ng5", "PeOrgNr", "PostNr", "PostOrt", "RegDatKtid", "Reklamsparrtyp",
]


def bv_line(ident, serial, names, form, dereg, reason, proceedings, reg, description, address):
    fields = (ident, serial, "SE-LAND", names, form, dereg, reason, proceedings, reg, description, address)
    return ";".join(f'"{f}"' for f in fields) + "\n"


def scb_line(**values):
    row = dict.fromkeys(SCB_COLUMNS, "")
    row.update(ForAndrTyp="1", JEStat="1", Reklamsparrtyp="1", **values)
    return "\t".join(row.values()) + "\t\r\n"


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    root = tmp_path_factory.mktemp("build")
    raw, work, out = root / "raw", root / "work", root / "base"
    raw.mkdir()

    bv_text = ";".join(bv.EXPECTED_HEADER) + "\n" + "".join(
        [
            bv_line(
                "5560000001$ORGNR-IDORG", "",
                "Exempel Aktiebolag$FORETAGSNAMN-ORGNAM$1990-01-02|Exempel Shop$SARS_FORNAMN-ORGNAM$1995-01-01$Butik",
                "AB-ORGFO", "", "", "|LI-AVOMFO$2026-01-02", "1990-01-02",
                'Utveckling av \\"programvara\\".', "Storgatan 1$$EXEMPELSTAD$11122$SE-LAND",
            ),
            bv_line(
                "5560000002$ORGNR-IDORG", "", "Nedlagda Bolaget AB$FORETAGSNAMN-ORGNAM$1985-05-05",
                "AB-ORGFO", "2001-02-03", "KKAV-AVORG", "", "1985-05-05", "Handel.",
                "Gamla vägen 2$$ORTEN$22233$SE-LAND",
            ),
            bv_line(
                "8020000001$ORGNR-IDORG", "2", "Föreningens Kafé$FORETAGSNAMN-ORGNAM$1980-01-01",
                "I-ORGFO", "", "", "", "1980-01-01", "Kafé.", "",
            ),
            bv_line(
                "8020000001$ORGNR-IDORG", "1", "Föreningens Bokhandel$FORETAGSNAMN-ORGNAM$1980-01-01",
                "I-ORGFO", "", "", "", "1980-01-01", "Bokhandel.", "",
            ),
            bv_line(
                "198001010000$PERSON-IDORG", "1", "Testpersonens Firma$FORETAGSNAMN-ORGNAM$2010-01-01",
                "E-ORGFO", "", "", "", "2010-01-01", "Konsult.", "Hemvägen 3$$ORTEN$22233$SE-LAND",
            ),
        ]
    )
    with zipfile.ZipFile(raw / "bolagsverket_bulkfil_2026-01-05.zip", "w") as zf:
        zf.writestr("bolagsverket_bulkfil.txt", bv_text.encode("utf-8"))

    scb_text = "\t".join(SCB_COLUMNS) + "\t\r\n" + "".join(
        [
            scb_line(
                PeOrgNr="165560000001", Namn="EXEMPEL AKTIEBOLAG", JurForm="49", FtgStat="1",
                Ng1="62100", Ng2="63100", RegDatKtid="19900301",
                Gatuadress="BOX 99", PostNr="99999", PostOrt="ANNAN ORT",
            ),
            scb_line(
                PeOrgNr="168020000001", Namn="FÖRENINGEN", JurForm="61", FtgStat="0",
                Ng1="00000", RegDatKtid="19800101",
                Gatuadress="FÖRENINGSGATAN 4", PostNr="33344", PostOrt="FÖRENINGSORT",
            ),
            scb_line(
                PeOrgNr="162120000001", Namn="EXEMPELSTADS KOMMUN", JurForm="82", FtgStat="1",
                Ng1="84110", RegDatKtid="19710101", PostNr="00000", PostOrt="",
            ),
            scb_line(PeOrgNr="198001010000", Namn="TESTPERSON, TEST", JurForm="10", FtgStat="1", Ng1="70200"),
        ]
    )
    (raw / "scb_bulkfil_2026-01-05.txt").write_bytes(scb_text.encode(scb.ENCODING))

    manifest = {
        "datasets": {
            "bolagsverket": {"file": "bolagsverket_bulkfil_2026-01-05.zip", "source": "test", "snapshot_date": "2026-01-05"},
            "scb": {"file": "scb_bulkfil_2026-01-05.txt", "source": "test", "snapshot_date": "2026-01-05"},
        }
    }
    (raw / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    report = build.build(raw, work, out)
    con = duckdb.connect()
    cols = [c[0] for c in con.execute(f"DESCRIBE SELECT * FROM '{out / 'companies.parquet'}'").fetchall()]
    rows = con.execute(f"SELECT * FROM '{out / 'companies.parquet'}'").fetchall()
    return report, {r[0]: dict(zip(cols, r, strict=True)) for r in rows}


def test_one_row_per_legal_entity_and_no_natural_persons(table):
    report, rows = table
    assert sorted(rows) == ["2120000001", "5560000001", "5560000002", "8020000001"]
    assert report["bolagsverket"]["persons_excluded"] == 1
    assert report["scb"]["persons_excluded"] == 1
    assert report["companies"]["rows"] == 4
    assert not any("Testperson" in (r["name"] or "").title() for r in rows.values())


def test_entity_in_both_sources(table):
    r = table[1]["5560000001"]
    assert (r["in_bolagsverket"], r["in_scb"]) == (True, True)
    assert r["name"] == "Exempel Aktiebolag"  # Bolagsverket's spelling wins
    assert r["other_names"] == ["Exempel Shop"]
    assert (r["bv_legal_form"], r["scb_legal_form"], r["scb_legal_form_label"]) == ("AB", "49", "Övriga aktiebolag")
    assert (r["active"], r["scb_status"]) == (True, 1)
    assert (r["bv_registered"], r["scb_registered"]) == (dt.date(1990, 1, 2), dt.date(1990, 3, 1))
    assert r["bv_proceedings"] == "LI:2026-01-02"
    assert (r["sni1"], r["sni2"], r["sni3"]) == ("62100", "63100", None)
    assert (r["sni1_sv"], r["sni1_en"], r["sni_section"]) == ("Dataprogrammering", "Computer programming activities", "K")
    assert r["description"] == 'Utveckling av "programvara".'
    assert (r["street"], r["postal_code"], r["city"], r["address_source"]) == (
        "Storgatan 1", "11122", "EXEMPELSTAD", "bv",
    )


def test_deregistered_entity_only_in_bolagsverket(table):
    r = table[1]["5560000002"]
    assert (r["in_bolagsverket"], r["in_scb"]) == (True, False)
    assert (r["bv_deregistered"], r["bv_dereg_reason"]) == (dt.date(2001, 2, 3), "KKAV")
    assert r["active"] is False
    assert (r["scb_status"], r["sni1"]) == (None, None)


def test_duplicate_rows_are_merged_and_scb_fills_the_address(table):
    r = table[1]["8020000001"]
    assert r["name"] == "Föreningens Bokhandel"  # lowest serial number
    assert r["other_names"] == ["Föreningens Kafé"]
    assert r["description"] == "Bokhandel."
    assert (r["active"], r["scb_status"]) == (False, 0)
    assert r["sni1"] is None  # 00000 means no industry assigned
    assert (r["street"], r["postal_code"], r["city"], r["address_source"]) == (
        "FÖRENINGSGATAN 4", "33344", "FÖRENINGSORT", "scb",
    )


def test_entity_only_in_scb(table):
    r = table[1]["2120000001"]
    assert (r["in_bolagsverket"], r["in_scb"]) == (False, True)
    assert r["name"] == "EXEMPELSTADS KOMMUN"
    assert (r["bv_legal_form"], r["scb_legal_form_label"]) == (None, "Kommuner")
    assert r["active"] is True
    assert r["other_names"] == []
    assert (r["postal_code"], r["address_source"]) == (None, None)  # 00000 means unknown
