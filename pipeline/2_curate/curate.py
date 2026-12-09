"""The curation step: the reviewed corrections in corrections/ applied to the LLM output.

    uv run pipeline/2_curate/curate.py

Reads data/interpreted/faceted.jsonl and matched.json; writes data/curated/faceted.jsonl and matched.json.

1. Missing ingredients (ingredients_missing_from_parsed_lists.csv). In "gezoete gecondenseerde MELK (MELK, suiker)" the tag pass kept "suiker"
   as a row but folded "MELK" into the compound as a detail, so the compound read as sugar alone. The table lists
   every such member that is an ingredient, with its path, text and class (a food) or code (an additive); each becomes
   a row of the faceted file and a decision of the matched file. The other folded parts stay details (allergen
   brackets, "bevat MELK", origins, percentages).
2. Reviewed ingredient meanings, for the food rows: the most frequent English names, every protein ingredient and egg white, and the
   texts and rows whose meaning the name does not settle.
     reviewed_ingredient_meanings.csv: one row per meaning and characteristic, repeating meaning_id, labels,
       existing class (type) or parent (broader); facet, term, class and match define the characteristic directly
     ingredient_meanings_by_product_and_position.csv: product id + path + verbatim input text -> meaning_id
     ingredient_meanings_by_dutch_text_and_parent.csv: normalised input Dutch text + parent text -> meaning_id
       ("*" = any parent, "" = top level)
     ingredient_meanings_by_english_name.csv: the model's English ingredient name, lower case -> meaning_id
   A row is decided by its row key, else its text, else its name. A decided row gets the concept's type or broader
   class, its facet values in place of the matcher's, its labels, and "correction": "<concept>";
    pipeline/3_build/build.py reuses an exact external class or mints a class from the defining characteristics;
    different meaning IDs can resolve to the same class. The meaning ID is not a published class identifier.
3. Class replacements (ontology_class_replacements_for_remaining_ingredients.csv), for food rows no concept decides: a facet value (source, part, kind), a broader class
   or a type equal to "from" is replaced by "to" (UBERON milk -> cow milk, ChEBI fragrance -> food flavoring material).
Rows of other kinds are not changed.
"""

import collections
import csv
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TABLES = os.path.join(ROOT, "corrections")
IN, OUT = os.path.join(ROOT, "data", "interpreted"), os.path.join(ROOT, "data", "curated")


def table(name):
    return list(csv.DictReader(open(os.path.join(TABLES, name), encoding="utf-8")))


# ---------------------------------------------------------------- 1. folded members


def restore_folded(faceted_lines, matched):
    """Add the table's rows to the faceted records (in path order) and their decisions to the matched rows."""
    todo = collections.defaultdict(list)
    for r in table("ingredients_missing_from_parsed_lists.csv"):
        todo[r["product_id"]].append(r)
    out = []
    for line in faceted_lines:
        rec = json.loads(line)
        have = {i["path"] for i in rec["ingredients"]}
        new = [
            r for r in todo.get(rec["product_id"], []) if r["path"] not in have and r["path"].rsplit(".", 1)[0] in have
        ]
        if new:
            for r in new:
                facets = (
                    {"code": [{"nl": c, "en": c} for c in r["code"].split("/")]}
                    if r["code"]
                    else {"kind": [{"nl": r["text"], "en": r["name_en"]}]}
                )
                rec["ingredients"].append(
                    {
                        "path": r["path"],
                        "text": r["text"],
                        "declared_percent": r["declared_percent"] or None,
                        "name": {"nl": r["text"], "en": r["code"] or r["name_en"]},
                        "facets": facets,
                    }
                )
                key = {"product_id": r["product_id"], "path": r["path"], "text": r["text"]}
                matched.append(
                    key | {"kind": "additive"}
                    if r["code"]
                    else key | {"kind": "food", "name": r["name_en"], "type": r["class"], "facets": {}}
                )
            rec["ingredients"].sort(key=lambda i: [int(x) for x in i["path"].split(".")] if i["path"] else [])
            line = json.dumps(rec, ensure_ascii=False) + "\n"
        out.append(line)
    return out


# ---------------------------------------------------------------- 2. concepts


def load():
    concepts = {}
    for r in table("reviewed_ingredient_meanings.csv"):
        definition = {
            "type": r["type"] or None,
            "broader": r["broader"] or None,
            "label": {"en": r["label_en"], "nl": r["label_nl"]},
        }
        concept = concepts.setdefault(r["meaning_id"], definition | {"facets": {}})
        if any(concept[k] != v for k, v in definition.items()):
            raise ValueError(f"Inconsistent definition for meaning {r['meaning_id']!r}")
        if r["facet"]:
            if not r["term"] or r["match"] not in ("exact", "broader", "none"):
                raise ValueError(f"Invalid characteristic for meaning {r['meaning_id']!r}")
            concept["facets"].setdefault(r["facet"], []).append([r["class"] or None, r["match"], r["term"]])
        elif any(r[k] for k in ("term", "class", "match")):
            raise ValueError(f"Characteristic without a facet for meaning {r['meaning_id']!r}")
    rows = {
        (r["product_id"], r["path"]): (r["input_text_nl"], r["meaning_id"])
        for r in table("ingredient_meanings_by_product_and_position.csv")
    }
    texts = {
        (r["input_text_nl"], r["input_parent_text_nl"]): r["meaning_id"]
        for r in table("ingredient_meanings_by_dutch_text_and_parent.csv")
    }
    names = {r["input_name_en"]: r["meaning_id"] for r in table("ingredient_meanings_by_english_name.csv")}
    return concepts, rows, texts, names


def norm(t):
    """A label text as the texts tables key it: lower case, no percentage, no footnote marks, single spaces."""
    t = t.lower().replace(" ", " ")
    t = re.sub(r"\(?\s*[<>]?\s*\d+([.,]\d+)?\s*%\s*\)?", " ", t)
    t = re.sub(r"[*¹²³°ª^†]+", "", t)
    return re.sub(r"\s+", " ", t).strip(" .,:;-")


def parents(rows):
    """(product id, path) -> the normalised text of the nearest row above it ("" at top level)."""
    text = {(r["product_id"], r["path"]): r["text"] for r in rows}
    out = {}
    for r in rows:
        p = r["path"]
        out[(r["product_id"], p)] = ""
        while "." in p:
            p = p.rsplit(".", 1)[0]
            if (r["product_id"], p) in text:
                out[(r["product_id"], r["path"])] = norm(text[(r["product_id"], p)])
                break
    return out


def decide(r, parent, rows, texts, names, used):
    """(concept, how) for a food row: by its row key, else its text, else its name; or None."""
    key, text, name = (r["product_id"], r["path"]), norm(r["text"]), r["name"].lower()
    found = (
        ([("row", key, rows[key][1])] if key in rows and rows[key][0] == r["text"] else [])
        + [("text", k, texts[k]) for k in ((text, parent), (text, "*")) if k in texts]
        + ([("name", name, names[name])] if name in names else [])
    )
    if not found:
        return None
    how, k, concept = found[0]
    used.add((how, k))
    return concept, how


# ---------------------------------------------------------------- 3. values


def canonical(r, vmap):
    """The value map, on a row no concept decides: its facet values, broader class and type."""
    for f, vs in (r.get("facets") or {}).items():
        for v in vs:
            if v[0] in vmap.get(f, {}):
                v[0], v[2] = vmap[f][v[0]]
    for k in ("broader", "type"):
        if r.get(k) in vmap.get(k, {}):
            r[k] = vmap[k][r[k]][0]


def main():
    faceted = open(os.path.join(IN, "faceted.jsonl"), encoding="utf-8").readlines()
    rows = json.load(open(os.path.join(IN, "matched.json"), encoding="utf-8"))
    faceted = restore_folded(faceted, rows)

    concepts, by_row, texts, names = load()
    vmap = collections.defaultdict(dict)  # where (a facet, "broader", "type") -> {from: (to, term)}
    for r in table("ontology_class_replacements_for_remaining_ingredients.csv"):
        for w in r["where"].split("|"):
            vmap[w][r["from"]] = (r["to"], r["term"])
    parent, used, n = parents(rows), set(), 0
    for r in rows:
        if r["kind"] != "food":
            continue
        got = decide(r, parent[(r["product_id"], r["path"])], by_row, texts, names, used)
        if not got:
            canonical(r, vmap)
            continue
        concept, how = got
        c = concepts[concept]
        r.pop("broader", None)
        r["type"] = c["type"]
        if c["broader"] and not c["type"]:
            r["broader"] = c["broader"]
        r["facets"], r["label"], r["correction"], r["corrected_by"] = c["facets"], c["label"], concept, how
        n += 1

    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "faceted.jsonl"), "w", encoding="utf-8", newline="").writelines(faceted)
    json.dump(rows, open(os.path.join(OUT, "matched.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    unused = len(by_row) + len(texts) + len(names) - len(used)
    print(f"{n:,} rows corrected; {unused} table keys decide no row")


if __name__ == "__main__":
    main()
