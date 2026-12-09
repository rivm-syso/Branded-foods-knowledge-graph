# /// script
# requires-python = ">=3.10"
# dependencies = ["pyoxigraph==0.5.13"]
# ///
"""Load the released KG into a local Oxigraph store (once), then run a SPARQL query to CSV.

    uv run queries/query.py load                                     # data/release/*.nq.gz -> data/store/
    uv run queries/query.py queries/occurrences.rq occurrences.csv   # any .rq -> CSV

The store is a folder on disk (data/store/, about 5 GB), so memory use stays low; a new load replaces it.
Missing release files leave the existing store unchanged; an import failure after loading starts does not.
Queries see the union of all named graphs; write GRAPH bfgraph:declared { ... } to restrict one to a single graph.
"""

import csv
import glob
import gzip
import os
import shutil
import sys
import time

import pyoxigraph as ox

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASE, STORE = os.path.join(ROOT, "data", "release"), os.path.join(ROOT, "data", "store")


def load():
    files = sorted(glob.glob(os.path.join(RELEASE, "*.nq.gz")))
    if not files:
        raise FileNotFoundError(f"No .nq.gz files found in {RELEASE}; existing store left unchanged.")
    shutil.rmtree(STORE, ignore_errors=True)
    store = ox.Store(STORE)
    for f in files:
        t = time.time()
        with gzip.open(f, "rb") as fh:
            store.bulk_load(fh, format=ox.RdfFormat.N_QUADS)
        print(f"{os.path.basename(f)} {time.time() - t:6.1f} s", flush=True)
    store.flush()
    print(f"{len(store):,} quads in {STORE}")


def term(t):
    return "" if t is None else t.value


def query(rq, out):
    store = ox.Store(STORE)
    result = store.query(open(rq, encoding="utf-8").read(), use_default_graph_as_union=True)
    names = [v.value for v in result.variables]
    n = 0
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(names)
        for row in result:
            w.writerow([term(row[v]) for v in names])
            n += 1
    print(f"{n:,} rows -> {out}")


if __name__ == "__main__":
    load() if sys.argv[1] == "load" else query(sys.argv[1], sys.argv[2])
