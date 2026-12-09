"""The release file of the built KG: every named graph in one gzipped N-Quads file, with the vocabulary.

    uv run pipeline/4_release/release.py [<kg_dir> <release_dir>]      # default: data/kg/ -> data/release/

Reads <kg_dir>/*.nq (pipeline/3_build, written by Oxigraph) and writes <release_dir>:

  brandedfoodskg.nq.gz           every graph as N-Quads, one quad per line: loads into any triple store
  brandedfoodskg.ttl             the vocabulary (ontology/brandedfoodskg.ttl)

The bfgraph:meta graph describes the dataset (VoID, DCAT) and how it was made (PROV). Blank nodes are labelled by
their graph and a counter, so a rerun gives the same file.
Missing graph files leave the existing release unchanged; failures after packaging starts do not.
"""

import glob
import gzip
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(kg_dir="data/kg", release_dir="data/release"):
    files = sorted(glob.glob(os.path.join(ROOT, kg_dir, "*.nq")))
    if not files:
        raise FileNotFoundError(f"No .nq files found in {kg_dir}; existing release left unchanged.")
    out = os.path.join(ROOT, release_dir)
    shutil.rmtree(out, ignore_errors=True)  # a release holds exactly the built graphs
    os.makedirs(out)
    with gzip.GzipFile(os.path.join(out, "brandedfoodskg.nq.gz"), "wb", mtime=0) as nq:
        for f in files:
            shutil.copyfileobj(open(f, "rb"), nq)
    shutil.copy(os.path.join(ROOT, "ontology", "brandedfoodskg.ttl"), out)
    print(f"-> {os.path.relpath(out, ROOT)}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
