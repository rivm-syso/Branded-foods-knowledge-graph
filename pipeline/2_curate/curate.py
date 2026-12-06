"""The curation step: the reviewed corrections in corrections/ applied to the LLM output.

    uv run pipeline/2_curate/curate.py

Reads data/interpreted/faceted.jsonl and matched.json; writes data/curated/faceted.jsonl and matched.json.

1. Folded members (folded_members.csv). In "gezoete gecondenseerde MELK (MELK, suiker)" the tag pass kept "suiker"
   as a row but folded "MELK" into the compound as a detail, so the compound read as sugar alone. The table lists
   every such member that is an ingredient, with its path, text and class (a food) or code (an additive); each becomes
   a row of the faceted file and a decision of the matched file. The other folded parts stay details (allergen
   brackets, "bevat MELK", origins, percentages).
2. Concepts, for the food rows: the most frequent English names, every protein ingredient and egg white, and the
   texts and rows whose meaning the name does not settle.
     values.csv    token -> facet, term, class, match: the facet values the concepts use
     concepts.csv  concept -> labels, its FoodOn/ChEBI class (type) or the class a minted class goes under (broader),
                   and its facet values as tokens; a concept with neither type nor facets is unmatched
     rows.csv      product id + path + verbatim text -> concept, for a text whose meaning depends on the product
     texts.csv     the Dutch label text and its parent's text (lower case, no %, no footnote marks; "*" = any parent,
                   "" = top level) -> concept, for a text the facets pass named in several ways
     names.csv     an English ingredient name as the facets pass wrote it (lower case) -> concept
   A row is decided by its row key, else its text, else its name. A decided row gets the concept's type or broader
   class, its facet values in place of the matcher's, its labels, and "correction": "<concept>";
   pipeline/3_build/build.py mints one class per concept.
3. Values (value_map.csv), for the food rows no concept decides: a facet value (source, part, kind), a broader class
   or a type equal to "from" is replaced by "to" (UBERON milk -> cow milk, ChEBI fragrance -> food flavoring material).
Rows of other kinds are not changed.
"""
import collections, csv, json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TABLES = os.path.join(ROOT, "corrections")
IN, OUT = os.path.join(ROOT, "data", "interpreted"), os.path.join(ROOT, "data", "curated")


def table(name):
    return list(csv.DictReader(open(os.path.join(TABLES, name), encoding="utf-8")))


# ---------------------------------------------------------------- 1. folded members

def restore_folded(faceted_lines, matched):
    """Add the table's rows to the faceted records (in path order) and their decisions to the matched rows."""
    todo = collections.defaultdict(list)
    for r in table("folded_members.csv"):
        todo[r["product_id"]].append(r)
    out = []
    for line in faceted_lines:
        rec = json.loads(line)
        have = {i["path"] for i in rec["ingredients"]}
        new = [r for r in todo.get(rec["product_id"], []) if r["path"] not in have and r["path"].rsplit(".", 1)[0] in have]
        if new:
            for r in new:
                facets = {"code": [{"nl": c, "en": c} for c in r["code"].split("/")]} if r["code"] else \
                         {"kind": [{"nl": r["text"], "en": r["name_en"]}]}
                rec["ingredients"].append({"path": r["path"], "text": r["text"], "declared_percent": r["declared_percent"] or None,
                                           "name": {"nl": r["text"], "en": r["code"] or r["name_en"]}, "facets": facets})
                key = {"product_id": r["product_id"], "path": r["path"], "text": r["text"]}
                matched.append(key | {"kind": "additive"} if r["code"] else
                               key | {"kind": "food", "name": r["name_en"], "type": r["class"], "facets": {}})
            rec["ingredients"].sort(key=lambda i: [int(x) for x in i["path"].split(".")] if i["path"] else [])
            line = json.dumps(rec, ensure_ascii=False) + "\n"
        out.append(line)
    return out


# ---------------------------------------------------------------- 2. concepts

def load():
    values = {r["token"]: r for r in table("values.csv")}
    concepts = {}
    for r in table("concepts.csv"):
        facets = collections.defaultdict(list)
        for t in r["facets"].split():
            facets[values[t]["facet"]].append([values[t]["class"] or None, values[t]["match"], values[t]["term"]])
        concepts[r["concept"]] = {"type": r["type"] or None, "broader": r["broader"] or None, "facets": dict(facets),
                                  "label": {"en": r["label_en"], "nl": r["label_nl"]}}
    rows = {(r["product_id"], r["path"]): (r["text"], r["concept"]) for r in table("rows.csv")}
    texts = {(r["text"], r["parent"]): r["concept"] for r in table("texts.csv")}
    names = {r["name"]: r["concept"] for r in table("names.csv")}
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
    found = ([("row", key, rows[key][1])] if key in rows and rows[key][0] == r["text"] else []) + \
            [("text", k, texts[k]) for k in ((text, parent), (text, "*")) if k in texts] + \
            ([("name", name, names[name])] if name in names else [])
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
    vmap = collections.defaultdict(dict)                # where (a facet, "broader", "type") -> {from: (to, term)}
    for r in table("value_map.csv"):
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
