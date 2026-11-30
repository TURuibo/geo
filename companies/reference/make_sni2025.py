"""Build ``sni2025.csv`` from SCB's official structure workbook.

Source: https://www.scb.se/globalassets/sni-2025-struktur.xlsx (linked from SCB's page
"Standard för svensk näringsgrensindelning (SNI)").

Usage: python make_sni2025.py sni-2025-struktur.xlsx sni2025.csv   (needs openpyxl)
"""

import csv
import sys

import openpyxl


def main(src: str, dst: str) -> None:
    ws = openpyxl.load_workbook(src, read_only=True, data_only=True).worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = next(rows)
    assert header[:8] == (
        "Nivå", "Avdelning", "Huvudgrupp", "Grupp", "Undergrupp", "Detaljgrupp", "Aktivitetsart", "Title EN",
    ), header

    def clean(text: str) -> str:
        return " ".join(str(text).split())

    section = division = None
    out = []
    for level, sec, div, _grp, _cls, detail, sv, en in (r[:8] for r in rows):
        if level == 1:
            section = (sec, clean(sv).capitalize(), clean(en).capitalize())
        elif level == 2:
            division = (div, clean(sv), clean(en))
        elif level == 5:
            out.append((detail.replace(".", ""), clean(sv), clean(en), *division, *section))

    with open(dst, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow([
            "code", "label_sv", "label_en",
            "division", "division_sv", "division_en",
            "section", "section_sv", "section_en",
        ])
        w.writerows(out)
    print(f"{len(out)} codes -> {dst}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
