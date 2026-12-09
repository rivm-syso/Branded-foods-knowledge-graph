# /// script
# requires-python = ">=3.10"
# dependencies = ["pandas"]
# ///
"""Draw a random sample of products from a LEDA export.

    uv run pipeline/0_extract/sample.py <leda_export.csv> <n> <out.csv> [--exclude <ids.csv> ...] [--seed 10]

LEDA, the Dutch branded food database, is not public, so this step can only be rerun where its export is
available. It is published to show how the products were chosen. The export holds LEDA's products whose label gives
all seven EU label nutrients (energy, fat, saturated fat, carbohydrate, sugars, protein, salt).

A product can be drawn when it has a product id, a non-empty ingredient declaration (INGREDIENTTEKST_TRIMMED), a
number for each of the seven nutrients, and is not listed in an --exclude file. One row per product id is kept, then n
rows are drawn at random (pandas, random_state = seed). Writes PDT_ID_PRODUCTNIVEAU and CPV_ID of the drawn rows: the
product and the version of its label. extract.py then writes the columns the pipeline uses for them.
"""

import argparse
import ast

import pandas as pd

NUTRIENTS = [
    "ENERGIEWAARDEINKCAL_KCAL",
    "VETTOTAAL_G",
    "VETZURENVERZADIGD_G",
    "KOOLHYDRATEN_G",
    "MONOENDISACCHARIDEN_G",
    "EIWITTOTAAL_G",
    "ZOUT_G",
]


def column(columns, wanted):
    """The export's name for a column, in any case."""
    return {str(c).upper(): c for c in columns}[wanted.upper()]


def text(values):
    """Text cells; a cell written as a Python byte literal (b'ma\\xefs') is decoded as cp1252."""

    def decode(v):
        return ast.literal_eval(v).decode("cp1252") if isinstance(v, str) and v[:2] in ("b'", 'b"') else v

    return values.map(decode).astype("string")


def excluded_ids(paths):
    ids = set()
    for path in paths:
        header = pd.read_csv(path, nrows=0).columns
        col = column(header, "PDT_ID_PRODUCTNIVEAU")
        ids |= set(pd.to_numeric(pd.read_csv(path, usecols=[col])[col], errors="coerce").dropna().astype("int64"))
    return ids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("export")
    ap.add_argument("n", type=int)
    ap.add_argument("out")
    ap.add_argument("--exclude", action="append", default=[])
    ap.add_argument("--seed", type=int, default=10)
    args = ap.parse_args()

    df = pd.read_csv(args.export, low_memory=False)
    pid, cpv = column(df.columns, "PDT_ID_PRODUCTNIVEAU"), column(df.columns, "CPV_ID")
    declaration = column(df.columns, "INGREDIENTTEKST_TRIMMED")
    ids = pd.to_numeric(df[pid], errors="coerce").astype("Int64")
    keep = ids.notna() & text(df[declaration]).str.strip().ne("").fillna(False)
    keep &= ~ids.isin(excluded_ids(args.exclude))
    for n in NUTRIENTS:
        keep &= pd.to_numeric(df[column(df.columns, n)], errors="coerce").notna()
    candidates = df.loc[keep].drop_duplicates(subset=[pid])
    drawn = candidates.sample(n=args.n, random_state=args.seed)
    out = pd.DataFrame(
        {
            "PDT_ID_PRODUCTNIVEAU": pd.to_numeric(drawn[pid]).astype("int64"),
            "CPV_ID": pd.to_numeric(drawn[cpv]).astype("int64"),
        }
    )
    out.to_csv(args.out, index=False)
    print(f"{len(candidates):,} candidates; {len(out):,} drawn (seed {args.seed}) -> {args.out}")


if __name__ == "__main__":
    main()
