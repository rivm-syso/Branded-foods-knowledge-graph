"""Write the LEDA extract the pipeline starts from: the sampled products, with only the columns the KG uses.

    uv run pipeline/0_extract/extract.py <sample.csv> <leda_export.csv> [<leda_export.csv> ...]

<sample.csv> lists the products by PDT_ID_PRODUCTNIVEAU and CPV_ID: the product and the version of its label that
was parsed (sample.py). Each is looked up by both ids in the exports, in the order given, and each column takes the
first non-empty value found. A cell written as a Python byte literal (b'ma\\xefs') is decoded as cp1252, the exports'
encoding.

Writes data/source/leda.csv, one row per product:
  PDT_ID_PRODUCTNIVEAU, CPV_ID              the product and its label version
  PRODNAAM_DERIVED                          the product name
  INGREDIENTTEKST_TRIMMED                   the ingredient declaration, verbatim
  ENERGIEWAARDEINKCAL_KCAL, VETTOTAAL_G, VETZURENVERZADIGD_G, KOOLHYDRATEN_G, MONOENDISACCHARIDEN_G, EIWITTOTAAL_G,
  ZOUT_G                                    the seven EU label nutrients (Reg. 1169/2011 art. 30(1)), kcal and g
  VOEDINGSWAARDE_PER                        their basis: per 100g, per 100ml, onbekend
  CPV_BEREID_ONBEREID                       the state they are for: OBR unprepared, BER prepared, ONB unknown
No other LEDA data enters the pipeline.
"""

import ast
import csv
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "data", "source", "leda.csv")
COLUMNS = [
    "PDT_ID_PRODUCTNIVEAU",
    "CPV_ID",
    "PRODNAAM_DERIVED",
    "INGREDIENTTEKST_TRIMMED",
    "ENERGIEWAARDEINKCAL_KCAL",
    "VETTOTAAL_G",
    "VETZURENVERZADIGD_G",
    "KOOLHYDRATEN_G",
    "MONOENDISACCHARIDEN_G",
    "EIWITTOTAAL_G",
    "ZOUT_G",
    "VOEDINGSWAARDE_PER",
    "CPV_BEREID_ONBEREID",
]
csv.field_size_limit(10**9)


def cell(v):
    v = v or ""
    return ast.literal_eval(v).decode("cp1252").strip() if v[:2] in ("b'", 'b"') else v


def key(row):
    return tuple(str(int(float(cell(row[c])))) for c in ("PDT_ID_PRODUCTNIVEAU", "CPV_ID"))


def upper(row):
    return {(k or "").upper(): v for k, v in row.items()}


def main(sample_path, exports):
    wanted = [key(upper(r)) for r in csv.DictReader(open(sample_path, encoding="utf-8", newline=""))]
    found = {k: {} for k in wanted}
    for path in exports:
        for row in csv.DictReader(open(path, encoding="utf-8", newline="")):
            row = upper(row)
            k = key(row)
            if k not in found:
                continue
            for c in COLUMNS:
                if c in row and not found[k].get(c, "").strip():
                    found[k][c] = cell(row[c])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    n = 0
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        for k in wanted:
            if found[k]:
                w.writerow([k[0], k[1]] + [found[k].get(c, "") for c in COLUMNS[2:]])
                n += 1
    print(f"{len(wanted):,} sampled products: {n:,} written -> {os.path.relpath(OUT, ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
