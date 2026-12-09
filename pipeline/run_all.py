"""Build the knowledge graph, every step in order.

    uv run pipeline/run_all.py [<product_id> ...] [--from <step>] [--out <folder>]

    uv run pipeline/run_all.py --from parse                       # everything from the LEDA extract (needs a GPU)
    uv run pipeline/run_all.py                                    # from the LLM output in data/interpreted/
    uv run pipeline/run_all.py 297427 510364 --from build --out data/kg_test

  stage 0 extract   parse                -> data/source/trees.jsonl          (LLM)
  stage 1 interpret facets, match        -> data/interpreted/                (LLM)
  stage 2 curate    curate               -> data/curated/
  stage 3 build     build, nevo, lookups -> data/kg/

The LLM steps run only when asked (--from parse, facets or match); by default the run starts at curate. Product ids
restrict the build to those products; --out writes the graphs to another folder than data/kg/. Each step runs with uv,
which installs what a script declares. pipeline/4_release/release.py then writes the release file from data/kg/.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main(args):
    start = args[args.index("--from") + 1] if "--from" in args else "curate"
    out = args[args.index("--out") + 1] if "--out" in args else "data/kg"
    ids = [
        a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--from", "--out"))
    ]
    steps = [
        ("parse", ["0_extract/parse.py"]),
        ("facets", ["1_interpret/facets.py"]),
        ("match", ["1_interpret/match.py"]),
        ("curate", ["2_curate/curate.py"]),
        (
            "build",
            ["3_build/build.py", out, "data/curated/faceted.jsonl", "data/curated/matched.json", "data/source/leda.csv"]
            + ids,
        ),
        ("nevo", ["3_build/nevo.py", out]),
        ("lookups", ["3_build/lookups.py", out]),
    ]
    steps = steps[[name for name, _ in steps].index(start) :]
    if not os.path.exists(os.path.join(ROOT, ".cache", "foodon_index.pkl")):
        steps.insert(0, ("index_foodon", ["1_interpret/index_foodon.py"]))
    for name, (script, *rest) in steps:
        print(f"\n=== {name}", flush=True)
        subprocess.run(
            ["uv", "run", "--quiet", os.path.join(HERE, script)] + rest,
            cwd=ROOT,
            check=True,
            env=dict(os.environ, PYTHONUTF8="1"),
        )


if __name__ == "__main__":
    main(sys.argv[1:])
