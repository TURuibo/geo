"""Build the data files behind the dashboard "瑞典公司全景".

Reads data/base/companies.parquet plus three public reference sources and writes six
JSON files to data/dashboard/:

  kub.json       active legal entities counted by municipality x industry x
                 registration period x legal form group
  kommuner.json  the 290 municipalities with county and population
  karta.json     municipality outlines (SWEREF 99 TM, in units of 100 m)
  sni.json       SNI 2025 industry labels
  ar.json        registrations and deregistrations per year at Bolagsverket
  exempel.json   a sample of active entities with their business description
  ai_bolag.json  every active entity that the AI rules below pick out, with the key
                 figures of its latest digitally filed annual report where there is one
                 (data/base/financials.parquet, built by the annual package)

Reference sources (cached in data/geo/):
  GeoNames postal codes for Sweden (CC BY 4.0)       postal code -> municipality
  SCB "Digitala gränser" (CC0)                        municipality outlines
  SCB table BefolkningNy                              population per municipality

Usage: python dashboard/build_data.py
"""

from __future__ import annotations

import collections
import csv
import io
import json
import zipfile
from functools import reduce
from pathlib import Path

import duckdb
import requests
import shapefile  # pyshp
from pyproj import Transformer
from shapely.geometry import Point, Polygon
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "data" / "base"
GEO = ROOT / "data" / "geo"
OUT = ROOT / "data" / "dashboard"
SNI_CSV = ROOT / "companies" / "reference" / "sni2025.csv"

GEONAMES_URL = "https://download.geonames.org/export/zip/SE.zip"
SCB_SHAPES_URL = "https://www.scb.se/contentassets/3443fea3fa6640f7a57ea15d9a372d33/shape_svenska_260225.zip"
SCB_POPULATION_URL = "https://api.scb.se/OV0104/v1/doris/sv/ssd/BE/BE0101/BE0101A/BefolkningNy"
USER_AGENT = "company-base-table/0.1 (dashboard data build)"

FIRST_YEAR = 2000  # registration years from here on are kept one by one
PERIODS = ["<1990", "1990–1999"] + [str(y) for y in range(FIRST_YEAR, 2027)]
FLOW_YEARS = (1990, 2026)

# Legal form groups: (code, Chinese label, SCB legal form codes, Bolagsverket codes)
FORMS = [
    ("AB", "股份公司 AB", ("49", "41", "42", "43"), ("AB", "BAB", "FAB", "SE", "TPAB")),
    ("HB", "合伙企业 HB/KB", ("31", "21", "22"), ("HB", "KB")),
    ("BRF", "住房合作社 BRF", ("53", "54"), ("BRF", "BF", "KHF")),
    ("EK", "经济合作社", ("51", "55"), ("EK", "SCE", "SF")),
    ("UTL", "外国公司及分支", ("96",), ("FL", "BFL")),
    ("FOR", "协会、基金会和教会", ("61", "62", "63", "71", "72"), ("I", "S", "TSF")),
    ("OFF", "公共部门", ("81", "82", "83", "84", "85", "87", "89"), ()),
    ("OVR", "其他", (), ()),
]

SECTION_ZH = {
    "A": "农林渔业",
    "B": "采矿业",
    "C": "制造业",
    "D": "电力、燃气和供热",
    "E": "供水和废物处理",
    "F": "建筑业",
    "G": "批发和零售",
    "H": "运输和仓储",
    "I": "住宿和餐饮",
    "J": "出版、广播和内容制作",
    "K": "电信、软件和信息服务",
    "L": "金融和保险",
    "M": "房地产",
    "N": "专业、科学和技术服务",
    "O": "行政和支持服务",
    "P": "公共管理和国防",
    "Q": "教育",
    "R": "卫生和社会工作",
    "S": "文化、体育和娱乐",
    "T": "其他服务",
    "U": "家庭自雇和自给活动",
    "V": "国际组织和外国使馆",
}

DEREG_GROUPS = {"KKAV": "konkurs", "LIAV": "likvidation", "FUAV": "fusion"}

# --- AI-related companies ------------------------------------------------------------------
# A company counts as AI-related on what it registered about itself, nothing else:
#   * its business description mentions AI (AI_TEXT), or
#   * its name carries "AI" as a word and it is a software, IT or research company registered
#     since 2015 (AI_NAME; the industry guard drops names like "AI Hudvårdsklinik"), or
#   * its description or name mentions computing infrastructure (INFRA_TEXT).
# Companies whose description is generic ("utveckla mjukvara") are missed, however AI-heavy
# their product is.
AI_TEXT = (
    r"(?i)(^|[^a-zåäö0-9])ai([^a-zåäö0-9]|$)|artificiell\w*\s+intelligens|artificial\s+intelligence"
    r"|maskininlärning|machine\s*learning|djupinlärning|deep\s*learning|neurala?\s+nätverk|neural\s+net"
    r"|språkmodell|language\s+model|(^|[^a-z])(llm|gpt)([^a-z]|$)|chat(t)?bot"
    r"|datorseende|computer\s+vision|taligenkänning|speech\s+recognition|natural\s+language\s+processing"
    r"|bildigenkänning|image\s+recognition|självkörande|autonoma\s+fordon"
)
# "AI" also abbreviates artificial insemination in livestock breeding.
AI_NOT = r"(?i)insemin"
AI_NAME = r"(^|[^A-Za-zÅÄÖåäö0-9])(AI|Ai)([^A-Za-zÅÄÖåäö0-9]|$)|\.ai([^a-z]|$)"
INFRA_TEXT = (
    r"(?i)data\s?cent(er|re|ra)|datahall|serverhall|colocation|superdator|supercomput|högprestandaberäkning"
    r"|high.performance\s+comput|(^|[^a-z])(gpu|hpc)([^a-z]|$)|molninfrastruktur|cloud\s+infrastructure"
    r"|halvledar|semiconductor|beräkningskapacitet|beräkningskraft"
)
TECH_DIVISIONS = ("26", "58", "61", "62", "63", "72")  # electronics, software, telecom, IT, R&D
AI_KINDS = [
    ("", "不是 AI 相关"),
    ("teknik", "AI 技术和产品"),
    ("tillampning", "AI 应用和咨询"),
    ("infra", "算力、数据中心和芯片"),
]


def cached(name: str, fetch) -> bytes:
    path = GEO / name
    if not path.exists():
        GEO.mkdir(parents=True, exist_ok=True)
        path.write_bytes(fetch())
    return path.read_bytes()


def http_get(url: str) -> bytes:
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=120)
    r.raise_for_status()
    return r.content


def fetch_population() -> bytes:
    query = {
        "query": [
            {"code": "Region", "selection": {"filter": "all", "values": ["*"]}},
            {"code": "ContentsCode", "selection": {"filter": "item", "values": ["BE0101N1"]}},
            {"code": "Tid", "selection": {"filter": "top", "values": ["1"]}},
        ],
        "response": {"format": "json"},
    }
    meta = requests.get(SCB_POPULATION_URL, headers={"User-Agent": USER_AGENT}, timeout=120).json()
    data = requests.post(SCB_POPULATION_URL, json=query, headers={"User-Agent": USER_AGENT}, timeout=120)
    data.raise_for_status()
    region = next(v for v in meta["variables"] if v["code"] == "Region")
    names = dict(zip(region["values"], region["valueTexts"], strict=True))
    body = json.loads(data.content.decode("utf-8-sig"))
    return json.dumps({"names": names, "data": body["data"]}, ensure_ascii=False).encode("utf-8")


def load_municipalities() -> tuple[list[dict], dict[str, list[list[tuple[float, float]]]]]:
    """Municipality rows (code, name, county, population) and outline rings in metres."""
    outer = zipfile.ZipFile(io.BytesIO(cached("scb_shapes.zip", lambda: http_get(SCB_SHAPES_URL))))
    inner = zipfile.ZipFile(io.BytesIO(outer.read("Kommun_Sweref99TM.zip")))
    reader = shapefile.Reader(
        shp=io.BytesIO(inner.read("Kommun_Sweref99TM.shp")),
        dbf=io.BytesIO(inner.read("Kommun_Sweref99TM.dbf")),
        encoding="latin1",
    )
    rings: dict[str, list[list[tuple[float, float]]]] = {}
    for sr in reader.iterShapeRecords():
        pts, parts = sr.shape.points, [*sr.shape.parts, len(sr.shape.points)]
        rings[sr.record["KnKod"]] = [pts[a:b] for a, b in zip(parts, parts[1:], strict=False)]

    pop = json.loads(cached("scb_population.json", fetch_population))
    year = pop["data"][0]["key"][1]
    people = {row["key"][0]: int(row["values"][0]) for row in pop["data"]}
    rows = [
        {
            "kod": kod,
            "namn": pop["names"][kod],
            "lan_kod": kod[:2],
            "lan": pop["names"][kod[:2]],
            "folkmangd": people[kod],
            "folkmangd_ar": int(year),
        }
        for kod in sorted(rings)
    ]
    return rows, rings


def postal_to_municipality(rings: dict[str, list]) -> dict[str, str]:
    """Postal code -> municipality code.

    GeoNames names the municipality for most codes. For the rest its coordinate is
    placed in a municipality outline (or the nearest one within 5 km).
    """
    codes = sorted(rings)
    # even-odd fill: holes (lakes) and islands come out right whatever the ring order
    shapes = [reduce(lambda a, b: a.symmetric_difference(b), (Polygon(r).buffer(0) for r in rings[c])) for c in codes]
    tree = STRtree(shapes)
    to_sweref = Transformer.from_crs(4326, 3006, always_xy=True)

    raw = zipfile.ZipFile(io.BytesIO(cached("geonames_SE.zip", lambda: http_get(GEONAMES_URL)))).read("SE.txt")
    mapping: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        f = line.split("\t")
        postal, admin2 = f[1].replace(" ", ""), f[6]
        if admin2 in rings:
            mapping[postal] = admin2
            continue
        point = Point(*to_sweref.transform(float(f[10]), float(f[9])))
        inside = [codes[i] for i in tree.query(point) if shapes[i].contains(point)]
        if inside:
            mapping[postal] = inside[0]
        else:
            nearest = tree.nearest(point)
            if shapes[nearest].distance(point) < 5000:
                mapping[postal] = codes[nearest]
    return mapping


def prefix_majority(mapping: dict[str, str], n: int) -> dict[str, str]:
    """For postal codes missing from GeoNames: the commonest municipality of the prefix."""
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for postal, kod in mapping.items():
        votes[postal[:n]][kod] += 1
    return {prefix: c.most_common(1)[0][0] for prefix, c in votes.items()}


def sql_case(column: str, groups: list[tuple[str, tuple[str, ...]]], default: str) -> str:
    whens = " ".join(
        f"WHEN {column} IN ({', '.join(repr(c) for c in codes)}) THEN '{name}'" for name, codes in groups if codes
    )
    return f"CASE {whens} ELSE '{default}' END"


def write_rows(name: str, rows: list[dict], meta: list[dict]) -> None:
    body = ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows)
    text = '{"meta":' + json.dumps(meta, ensure_ascii=False) + ',\n"rows":[\n' + body + "\n]}\n"
    (OUT / name).write_text(text, encoding="utf-8")
    print(f"{name}: {len(rows):,} rows, {len(text.encode('utf-8')) / 1e6:.2f} MB")


def write_value(name: str, value: dict) -> None:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"
    (OUT / name).write_text(text, encoding="utf-8")
    print(f"{name}: {len(text.encode('utf-8')) / 1e6:.2f} MB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    report = json.loads((BASE / "build_report.json").read_text(encoding="utf-8"))
    stamp = {k: report["sources"][k]["snapshot_date"] for k in ("bolagsverket", "scb")}
    meta = [
        {"label": "build_data.py", "value": Path(__file__).read_text(encoding="utf-8"), "type": "code", "lang": "python"},
        {
            "label": "Input",
            "value": (
                f"companies.parquet, built from Bolagsverket's bulk file published {stamp['bolagsverket']} "
                f"and SCB's bulk file published {stamp['scb']}"
            ),
        },
    ]

    kommuner, rings = load_municipalities()
    sni = list(csv.DictReader(SNI_CSV.open(encoding="utf-8")))
    postal = postal_to_municipality(rings)

    con = duckdb.connect()
    for table, mapping in (("pc5", postal), ("pc3", prefix_majority(postal, 3)), ("pc2", prefix_majority(postal, 2))):
        con.execute(f"CREATE TABLE {table} (prefix VARCHAR PRIMARY KEY, kn VARCHAR)")
        con.executemany(f"INSERT INTO {table} VALUES (?, ?)", list(mapping.items()))
    con.execute("CREATE TABLE sni (kod VARCHAR PRIMARY KEY, avd VARCHAR)")
    con.executemany("INSERT INTO sni VALUES (?, ?)", [(r["code"], r["section"]) for r in sni])

    scb_form = sql_case("c.scb_legal_form", [(code, scb) for code, _, scb, _ in FORMS], "OVR")
    bv_form = sql_case("c.bv_legal_form", [(code, bv) for code, _, _, bv in FORMS], "OVR")
    tech = ", ".join(repr(d) for d in TECH_DIVISIONS)
    con.execute(
        f"""
        CREATE TABLE located AS
        WITH c AS (
            SELECT *, coalesce(description, '') AS text_d,
                   name || ' ' || array_to_string(other_names, ' ') AS text_n,
                   year(coalesce(bv_registered, scb_registered)) AS ar
            FROM '{BASE / "companies.parquet"}'
        ), flagged AS (
            SELECT *, regexp_matches(text_d, $ai) AND NOT regexp_matches(text_d, $ai_not) AS ai_text,
                   regexp_matches(text_n, $ai_name) AND left(sni1, 2) IN ({tech}) AND ar >= 2015 AS ai_name,
                   regexp_matches(text_d || ' ' || text_n, $infra) AS infra_text
            FROM c
        )
        SELECT c.* EXCLUDE (text_d, text_n), coalesce(pc5.kn, pc3.kn, pc2.kn) AS kn,
               s.kod AS sni_kod, s.avd AS avd,
               {scb_form} AS form_scb, {bv_form} AS form_bv,
               CASE WHEN NOT coalesce(c.active, false) THEN ''
                    WHEN c.infra_text THEN 'infra'
                    WHEN (c.ai_text OR c.ai_name) AND left(c.sni1, 2) IN ({tech}) THEN 'teknik'
                    WHEN c.ai_text THEN 'tillampning'
                    ELSE '' END AS ai_typ
        FROM flagged c
        LEFT JOIN pc5 ON pc5.prefix = c.postal_code
        LEFT JOIN pc3 ON pc3.prefix = left(c.postal_code, 3)
        LEFT JOIN pc2 ON pc2.prefix = left(c.postal_code, 2)
        LEFT JOIN sni s ON s.kod = c.sni1
        """,
        {"ai": AI_TEXT, "ai_not": AI_NOT, "ai_name": AI_NAME, "infra": INFRA_TEXT},
    )

    # --- kub: active entities by municipality x industry x period x form -----------------
    kommun_ix = {r["kod"]: i for i, r in enumerate(kommuner)}
    sni_ix = {r["code"]: i for i, r in enumerate(sni)}
    form_ix = {code: i for i, (code, *_rest) in enumerate(FORMS)}
    ai_ix = {code: i for i, (code, _label) in enumerate(AI_KINDS)}
    cells = con.execute(f"""
        SELECT kn, sni_kod, CASE WHEN ar < 1990 THEN 0 WHEN ar < {FIRST_YEAR} THEN 1 ELSE ar - {FIRST_YEAR - 2} END AS p,
               form_scb, ai_typ, count(*) AS n
        FROM located WHERE active
        GROUP BY ALL ORDER BY kn NULLS LAST, sni_kod NULLS LAST, p, form_scb, ai_typ
    """).fetchall()
    kub = {
        "stamp": stamp,
        "dim": {
            # the last index of kommun and sni means "unknown"
            "kommun": [r["kod"] for r in kommuner] + [""],
            "sni": [r["code"] for r in sni] + [""],
            "avd": [r["section"] for r in sni] + [""],
            "period": PERIODS,
            "form": [{"kod": code, "namn": label} for code, label, *_rest in FORMS],
            "ai": [{"kod": code, "namn": label} for code, label in AI_KINDS],
        },
        "k": [kommun_ix.get(c[0], len(kommuner)) for c in cells],
        "s": [sni_ix.get(c[1], len(sni)) for c in cells],
        "p": [c[2] for c in cells],
        "f": [form_ix[c[3]] for c in cells],
        "a": [ai_ix[c[4]] for c in cells],
        "n": [c[5] for c in cells],
        "meta": meta,
    }
    assert max(kub["p"]) < len(PERIODS) and min(kub["p"]) >= 0
    write_value("kub.json", kub)
    print(f"  {len(cells):,} cells, {sum(kub['n']):,} active entities")

    write_rows("kommuner.json", kommuner, meta)

    write_value(
        "karta.json",
        {
            "enhet_m": 100,
            "kommuner": {
                kod: [[round(v / 100) for xy in ring for v in xy] for ring in rings[kod]] for kod in sorted(rings)
            },
            "meta": [
                {"label": "Source", "value": "SCB, Digitala gränser (kommuner, SWEREF 99 TM), CC0: " + SCB_SHAPES_URL},
                *meta,
            ],
        },
    )

    write_rows(
        "sni.json",
        [
            {
                "kod": r["code"],
                "namn_en": r["label_en"],
                "namn_sv": r["label_sv"],
                "huvudgrupp": r["division"],
                "huvudgrupp_en": r["division_en"],
                "avdelning": r["section"],
                "avdelning_zh": SECTION_ZH[r["section"]],
                "avdelning_en": r["section_en"],
            }
            for r in sni
        ],
        meta,
    )

    # --- ar: yearly registrations and deregistrations at Bolagsverket ---------------------
    reason = " ".join(f"WHEN bv_dereg_reason = '{k}' THEN '{v}'" for k, v in DEREG_GROUPS.items())
    flows = con.execute(f"""
        WITH nya AS (
            SELECT year(bv_registered) AS ar, form_bv AS form, count(*) AS n FROM located
            WHERE in_bolagsverket AND bv_registered IS NOT NULL GROUP BY ALL
        ), bort AS (
            SELECT year(bv_deregistered) AS ar, form_bv AS form,
                   CASE {reason} ELSE 'ovrigt' END AS orsak, count(*) AS n
            FROM located WHERE bv_deregistered IS NOT NULL GROUP BY ALL
        ), ar AS (SELECT unnest(range({FLOW_YEARS[0]}, {FLOW_YEARS[1] + 1})) AS ar),
        form AS (SELECT DISTINCT form_bv AS form FROM located WHERE in_bolagsverket)
        SELECT ar.ar, form.form,
               coalesce((SELECT n FROM nya WHERE nya.ar = ar.ar AND nya.form = form.form), 0),
               coalesce((SELECT sum(n) FROM bort WHERE bort.ar = ar.ar AND bort.form = form.form AND orsak = 'konkurs'), 0),
               coalesce((SELECT sum(n) FROM bort WHERE bort.ar = ar.ar AND bort.form = form.form AND orsak = 'likvidation'), 0),
               coalesce((SELECT sum(n) FROM bort WHERE bort.ar = ar.ar AND bort.form = form.form AND orsak = 'fusion'), 0),
               coalesce((SELECT sum(n) FROM bort WHERE bort.ar = ar.ar AND bort.form = form.form AND orsak = 'ovrigt'), 0)
        FROM ar CROSS JOIN form ORDER BY ar.ar, form.form
    """).fetchall()
    write_rows(
        "ar.json",
        [
            {"ar": a, "form": f, "nya": int(n), "konkurs": int(k), "likvidation": int(li), "fusion": int(fu), "ovrigt": int(o)}
            for a, f, n, k, li, fu, o in flows
        ],
        meta,
    )

    # --- exempel: a fixed pseudo-random sample to read -----------------------------------
    sample = con.execute("""
        WITH a AS (
            SELECT orgnr, name, sni_kod, avd, kn, ar, form_scb, description, hash(orgnr || 'exempel') AS h
            FROM located WHERE active AND description IS NOT NULL AND sni_kod IS NOT NULL
        ), r AS (
            SELECT *, row_number() OVER (PARTITION BY sni_kod ORDER BY h) AS per_sni,
                      row_number() OVER (PARTITION BY kn, avd ORDER BY h) AS per_kommun_avd
            FROM a
        )
        SELECT orgnr, name, sni_kod, kn, ar, form_scb,
               CASE WHEN length(description) > 220 THEN left(description, 219) || '…' ELSE description END
        FROM r WHERE per_sni <= 6 OR (kn IS NOT NULL AND per_kommun_avd <= 1)
        ORDER BY sni_kod, h
    """).fetchall()
    write_rows(
        "exempel.json",
        [
            {"orgnr": o, "namn": n, "sni": s, "kommun": k or "", "ar": a, "form": f, "beskrivning": " ".join(d.split())}
            for o, n, s, k, a, f, d in sample
        ],
        meta,
    )

    # --- ai_bolag: every active entity the AI rules pick out, newest first ------------------
    ai = con.execute("""
        SELECT orgnr, name, ai_typ, ai_text OR ai_name, sni_kod, kn, ar, form_scb,
               CASE WHEN length(description) > 320 THEN left(description, 319) || '…' ELSE description END
        FROM located WHERE ai_typ <> ''
        ORDER BY coalesce(bv_registered, scb_registered) DESC NULLS LAST, name
    """).fetchall()
    # latest financial year per company: (year end, net sales, net profit, employees)
    latest: dict[str, tuple] = {}
    financials = BASE / "financials.parquet"
    if financials.exists():
        latest = {
            row[0]: row[1:]
            for row in con.execute(f"""
                SELECT orgnr, period_end, net_sales, net_profit, employees FROM '{financials}'
                QUALIFY row_number() OVER (PARTITION BY orgnr ORDER BY period_end DESC) = 1
            """).fetchall()
        }

    def thousands(value: float | None) -> int | None:
        return None if value is None else round(value / 1000)

    def ai_row(o, n, t, m, s, k, a, f, d) -> dict:
        end, sales, profit, employees = latest.get(o, (None, None, None, None))
        return {
            "orgnr": o, "namn": n, "typ": t, "namner_ai": bool(m), "sni": s or "", "kommun": k or "",
            "ar": a, "form": f,
            # from the latest digitally filed annual report; amounts in thousand SEK
            "bokslut": end.isoformat() if end else "",
            "omsattning_tkr": thousands(sales),
            "resultat_tkr": thousands(profit),
            "vinst": None if profit is None else profit > 0,  # sign of the unrounded net profit
            "anstallda": None if employees is None else round(employees),
            "beskrivning": " ".join((d or "").split()),
        }

    write_rows("ai_bolag.json", [ai_row(*row) for row in ai], meta)


if __name__ == "__main__":
    main()
