# /// script
# requires-python = ">=3.10"
# dependencies = ["vllm"]
# ///
"""Match the faceted ingredients (data/interpreted/faceted.jsonl) to FoodOn / ChEBI.

    uv run pipeline/1_interpret/match.py [<product_id> ...]          # all products of faceted.jsonl by default

1. collect    distinct ingredient names (with their describing facets) and distinct (facet, value) pairs
2. tables     route() sorts the rows: an additive (a code, or a name our additive tables know, see route()) goes to
              the tables -> ChEBI and never to a judge; function -> our functions; allergen -> FoodOn allergen class;
              a frequent part, state, process or quality value -> facet_term_mappings.csv (its canonical term and class)
3. candidates search.py over our pinned FoodOn and 3-star ChEBI; a name gets foods and substances (no
              whole plants), a value only classes in its facet's branch
4. judges     prompts/match_name.txt (which candidate is this ingredient: exact, broader or none?) and
              prompts/match_value.txt (which candidate means this term as this facet?); for an item without an
              exact class, prompts/match_requery.txt proposes other search terms and the judge sees the new
              candidates once
5. classes    exact name -> that class ("type"); broader -> the class a minted class will sit under ("broader");
              the minted class itself is made by pipeline/3_build/build.py from the grounded values
Model: Gemma 4 31B (pipeline/gemma.py). Output: data/interpreted/matched.json, one record per row.
"""

import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import facets as llm  # llm.run(): one Gemma call per distinct text
from search import INDEX, ancestors, label, search, tokens

DESCRIBING = ["source", "part", "state", "process", "quality", "kind"]
REMARKS = ["allergen", "may_contain", "production", "origin", "other"]  # said about the food, not what it is
WHOLE_PLANT, FOOD_PRODUCT = "PO_0000003", "FOODON_00001002"  # FoodOn's "... plant" classes; its foods
BRANCH = {
    "process": "BFO_0000015",
    "state": "PATO_0000001",
    "quality": "PATO_0000001",
    "source": "BFO_0000040",
    "part": "BFO_0000040",
    "kind": "BFO_0000040",
}  # process / quality / material
ALLERGEN = {
    "FOODON_03510214": "wheat|rye|barley|oats?|spelt|kamut|gluten|cereals? containing gluten",
    "FOODON_03510215": "crustaceans?|shrimps?|prawns?|crabs?|lobsters?",
    "FOODON_03510216": "eggs?",
    "FOODON_03510217": "fish",
    "FOODON_03510218": "peanuts?",
    "FOODON_03510219": "soy|soya|soybeans?",
    "FOODON_03510220": "milk|lactose",
    "FOODON_03510221": "nuts?|almonds?|hazelnuts?|walnuts?|cashews?|pecans?|pistachios?|macadamias?",
    "FOODON_03510222": "celery|celeriac",
    "FOODON_03510223": "mustard",
    "FOODON_03510224": "sesame",
    "FOODON_03510225": "sul(ph|f)ites?|sul(ph|f)ur dioxide",
    "FOODON_03510228": "lupine?",
    "FOODON_03510232": "molluscs?",
}  # the EU-14 classes in FoodOn, with the words that name them


def table(name):
    return list(csv.DictReader(open(os.path.join(ROOT, "tables", "additives", name), encoding="utf-8")))


def norm(s):
    return re.sub(r"\s+", " ", str(s or "").lower()).strip()


def load_tables():
    """The additive tables as the matcher and pipeline/3_build/build.py read them:
    codes      E-code -> [(ChEBI id, ChEBI name)]
    functions  any English or Dutch function name -> function id
    names      any name of an additive, sub-specification or group (name_en, name_nl, labels.csv but 'related')
               -> the one id it resolves to: the most specific entity that carries it (a sub-specification over its
               code, a code over its group), then the one in the EU lists; a name left ambiguous resolves to nothing
    eu         the ids in the EU lists: Part B codes and their sub-specifications, and every group
    also_food  codes whose name also names a food, flavouring or nutrient (additives.csv column also_food)
    nutrient   function ids that are no additive function (functions.csv source eu1925: vitamins, minerals): a slot
               head; a name under it counts as under no function word (EU-listed and no food or nutrient)"""
    codes, functions, found = {}, {}, {}
    for r in table("substance_chebi_mappings.csv"):
        for c in r["codes"].split("|"):
            codes.setdefault(c.upper(), []).append((r["chebi"].replace(":", "_"), r["chebi_name"]))
    nutrient = set()
    for r in table("functions.csv"):
        for n in (r["name_en"], r["name_nl"]):
            if n:  # 6 functions have no Dutch name: no "" key
                functions[n.lower()] = r["id"]
        if "eu1925" in r["sources"].split("|"):
            nutrient.add(r["id"])
    additives, groups = table("additives.csv"), table("groups.csv")
    above = {r["code"]: {r["parent"]} - {""} for r in additives}  # an entity -> the entities it sits under
    for g in groups:
        for m in g["members"].split("|"):
            above.setdefault(m, set()).add(g["id"])
    for r in additives + groups:
        for n in (r["name_en"], r["name_nl"]):
            found.setdefault(norm(n), set()).add(r["code"] if "parent" in r else r["id"])
    for r in table("labels.csv"):
        if r["entity"].startswith("F:"):
            functions[r["label"].lower()] = r["entity"][2:]
        elif not r["entity"].startswith("R:") and r["type"] != "related":
            found.setdefault(norm(r["label"]), set()).add(r["entity"])

    def ancestors(i):
        return {a for p in above.get(i, ()) for a in {p} | ancestors(p)}

    by_code = {r["code"]: r for r in additives}
    eu = {
        r["code"]
        for r in additives
        if "eu" in r["sources"].split("|") or "eu" in by_code.get(r["parent"], {}).get("sources", "").split("|")
    } | {g["id"] for g in groups}
    names = {}
    for n, ids in found.items():
        ids = {i for i in ids if not any(i in ancestors(j) for j in ids)} or ids
        ids = ({i for i in ids if i in eu} or ids) if len(ids) > 1 else ids
        if n and len(ids) == 1:
            names[n] = ids.pop()
    also_food = {r["code"] for r in additives if r["also_food"] == "yes"}
    return codes, functions, names, eu, also_food, nutrient


CODES, FUNCTIONS, ADDITIVE_NAMES, EU_LISTED, ALSO_FOOD, NUTRIENT_FUNCTIONS = load_tables()


def additive_by_name(ing, f):
    """The table id a row's name resolves to, and where it was found: the Dutch name, the English name, a kind value,
    a part value when nothing else says what it is ("sojalecithine": source soy, part lecithin), or its process and
    part read together when it has one part and no kind ("gemodificeerd maïszetmeel": process modified, part starch,
    source maize -> "gemodificeerd zetmeel", the group of modified starches; "thermisch gemodificeerd" names nothing
    in the tables, and a row with two parts, "suiker gemodificeerd maïszetmeel", is two ingredients run together)."""
    name = ing.get("name") or {}
    tries = [("name", name.get("nl")), ("name", name.get("en"))]
    tries += [("kind", v) for x in f.get("kind", []) for v in (x.get("nl"), x.get("en"))]
    if not any(f.get(k) for k in ("kind", "state", "process", "quality")):
        tries += [("part", v) for x in f.get("part", []) for v in (x.get("nl"), x.get("en"))]
    if len(f.get("part", [])) == 1 and not f.get("kind"):
        part = f["part"][0]
        tries += [
            ("process+part", f"{x.get(lang)} {part.get(lang)}")
            for x in f.get("process", [])
            for lang in ("nl", "en")
            if isinstance(x, dict) and isinstance(part, dict) and x.get(lang) and part.get(lang)
        ]
    return next(((ADDITIVE_NAMES[norm(v)], field) for field, v in tries if norm(v) in ADDITIVE_NAMES), (None, None))


def squash_code(s):
    """'E 330', 'e-330' -> 'e330', to find a code in a text."""
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def function_words(f):
    """A row's function words: its function facet; or its kind, when every kind value is a function word and nothing
    else describes the row (the facets pass put the function word in the kind: "meelverbeteraar: E300", "zoetstoffen
    (sucralose, acesulfaam-K)", "vitaminen (B12, D)")."""
    words = [w for x in f.get("function", []) for w in (norm(x.get("nl")), norm(x.get("en"))) if w]
    if not words and f.get("kind") and not any(f.get(k) for k in DESCRIBING if k != "kind"):
        pairs = [(norm(x.get("nl")), norm(x.get("en"))) for x in f["kind"] if isinstance(x, dict)]
        if pairs and all(a in FUNCTIONS or b in FUNCTIONS for a, b in pairs):
            words = [w for pair in pairs for w in pair if w]
    return words


def is_slot(f):
    """A function word, with no other facet, or with only a source that names allergens: "emulgator (TARWE)" is an
    emulsifier with a wheat allergen mark, not a food made of wheat. A kind that is a function word counts as
    one (function_words)."""
    if not function_words(f):
        return False
    if not f.get("function"):
        return True
    describing = [k for k in DESCRIBING if f.get(k)]
    return not describing or (
        describing == ["source"] and all(allergen_class(en(x).lower()) for x in f["source"] if en(x))
    )


def allergen_note(ing, f, has_rows):
    """A child row that only says which allergens its parent contains ("kruiden (bevat : selderij, mosterd)"): its text
    starts with "bevat" or "contains" and every source value is an EU-14 allergen. Its kind or part comes from the
    parent ("aroma (bevat: selderij)": part aroma) and does not count; "bevat koriander" and "bevat zout" are
    ingredients."""
    sources = [en(x).lower() for x in f.get("source", []) if en(x)]
    return (
        "." in ing["path"]
        and not has_rows
        and not f.get("function")
        and not f.get("code")
        and sources
        and re.match(r"^\W*(bevat(ten)?|contains?)\b", ing["text"], re.I)
        and all(allergen_class(s) for s in sources)
    )


ALLERGEN_WORDS = (
    r"melk|koemelk|ei|eieren|kippenei|scharrelei|scharrelkippenei|tarwe|tarwegluten|gluten|glutenbevattende|"
    r"granen|rogge|gerst|haver|spelt|kamut|soja|selderij|selderie|mosterd|sesam|sesamzaad|lupine|vis|"
    r"schaaldier|schaaldieren|weekdier|weekdieren|noten|pinda|pinda's|sulfiet|sulfieten|zwaveldioxide|en"
)
ONLY_ALLERGENS = re.compile(rf"^\W*(?:{ALLERGEN_WORDS})(?:\W+(?:{ALLERGEN_WORDS}))*\W*$", re.I)
SEASONING = re.compile(
    r"specerij|kruid|aroma|smaak|extract|bouillon|zuursel|cultu|yoghurt|kaas|kwark|room|boter|wijn|"
    r"azijn|saus|mix|mengsel",
    re.I,
)


def allergen_bracket(ing, has_rows, parent, only_child):
    """The only child of a row that names nothing but EU-14 allergens: "specerijen (SELDERIJ)", "durum TARWE*
    (GLUTEN)", "volkoren SPELTmeel* (TARWEgluten)". The label declares the allergen; it is a mark on the
    parent, not an ingredient. Written in capitals, or under a seasoning, culture or dairy parent ("kruiden (selderij)");
    lower case under another parent it stays a row ("groenten (selderij)" is celery). Not when the parent names a part
    without a source ("eiwit (SOJA)", "bloem (TARWE)"): there the bracket is the part's source."""
    if not only_child or has_rows or not parent or not ONLY_ALLERGENS.match(ing["text"]):
        return False
    pf = parent.get("facets") or {}
    if pf.get("part") and not pf.get("source"):
        return False
    return bool(re.search(r"[A-Z]{2,}", ing["text"])) or bool(SEASONING.search(parent["text"]))


def statement(ing, f, has_rows):
    """A row that is a statement, not an ingredient: no child rows, no declared %, and only remarks (may contain,
    other, production, origin, allergen) with no describing facet, function or code ("Dit product kan sporen van
    noten bevatten.", "* = Beter Leven keurmerk 1 ster")."""
    return (
        not has_rows
        and not ing.get("declared_percent")
        and any(f.get(k) for k in REMARKS)
        and not any(f.get(k) for k in DESCRIBING + ["function", "code"])
    )


def route(rec):
    """path -> (kind, additive id or None, where the name was found) for every row of one faceted product.
    product   the root
    additive  a row with a code; or a row whose name the additive tables know (an E-number written by name is the
              same additive), when it stands under one of our additive functions (its own or its slot's), or under
              none and the name is in the EU lists and names no food or nutrient (additives.csv also_food:
              "karamel", "vitamine C"). Under another function word ("aroma's") a name is not taken as an additive;
              "vitaminen" and "mineralen" count as none ("mineralen (magnesiumcarbonaat)" is E504's substance). A
              row with child rows is one only when every child is that same additive ("gemodificeerd
              zetmeel (maïs, aardappel)", whose children are modified maize and modified potato starch; not
              "koolzuur (E500, E572)"). Never sent to a judge.
    slot      a function word with members ("emulgator: E322/E476"), or a function word alone ("emulgator"); also
              when the function word is the row's only (kind) facet ("meelverbeteraar: E300", function_words())
    note      not an ingredient: an allergen note under its parent ("bevat : selderij", allergen_note()), or a
              statement (statement()); pipeline/3_build/build.py puts it on the parent or the product, not in the tree
    food      everything else: the name judge"""
    rows = {r["path"]: r for r in rec["ingredients"]}

    def other(f):
        return ("slot", None, None) if is_slot(f) else ("food", None, None)

    out = {}
    for p, ing in rows.items():
        f = ing.get("facets") or {}
        if not p:
            out[p] = ("product", None, None)
            continue
        has_rows = any(q.startswith(p + ".") for q in rows)
        up = p.rsplit(".", 1)[0] if "." in p else ""
        only_child = bool(up) and not any(
            q != p and q.startswith(up + ".") and q.count(".") == p.count(".") for q in rows
        )
        if (
            allergen_note(ing, f, has_rows)
            or statement(ing, f, has_rows)
            or allergen_bracket(ing, has_rows, rows.get(up), only_child)
        ):
            out[p] = ("note", None, None)
            continue
        head = squash_code(re.split(r"[(\[:]", ing["text"], maxsplit=1)[0])
        if f.get("code") and (
            not has_rows or any(squash_code(en(x)) and squash_code(en(x)) in head for x in f["code"])
        ):
            out[p] = ("additive", None, None)  # a row with child rows: only a code in its own head ("E414 &
            continue  # E444 (acacia gom & saib)"), not a child's E330 leaking up
        up = p  # the nearest row above (the product at top level)
        while up:
            up = up.rsplit(".", 1)[0] if "." in up else ""
            if up in rows:
                break
        words = function_words(f) + (function_words(rows[up].get("facets") or {}) if up else [])
        words = [w for w in words if FUNCTIONS.get(w) not in NUTRIENT_FUNCTIONS]  # "mineralen (magnesiumcarbonaat)":
        additive_context = any(w in FUNCTIONS for w in words)  # as under no function word (EU-listed, not also_food)
        ident, field = (None, None) if words and not additive_context else additive_by_name(ing, f)
        if ident and (additive_context or ident in EU_LISTED and ident not in ALSO_FOOD):
            out[p] = ("additive", ident, field)
        else:
            out[p] = other(f)
    for p in rows:  # "(bevat : selderij, mosterd)": "mosterd" goes on the note
        up, last = p.rsplit(".", 1) if "." in p else ("", p)
        prev = f"{up}.{int(last) - 1}" if up and last.isdigit() else None
        if (
            prev
            and out.get(prev, ("",))[0] == "note"
            and out[p][0] == "food"
            and allergen_note(
                dict(rows[p], text="bevat " + rows[p]["text"]),
                rows[p].get("facets") or {},
                any(q.startswith(p + ".") for q in rows),
            )
        ):
            out[p] = ("note", None, None)
    for p in sorted(out, key=lambda p: -p.count(".")):  # deepest first, so a parent sees its children's final route
        kids = [q for q in rows if q.startswith(p + ".") and q.count(".") == p.count(".") + 1]
        kids = [q for q in kids if out[q][0] != "note"]
        if p and kids and out[p][1] and any(out[q][:2] != ("additive", out[p][1]) for q in kids):
            out[p] = other(rows[p].get("facets") or {})
    return out


def load_values():
    """facet_term_mappings.csv, the reviewed vocabulary of the closed facets: (facet, English term) -> (canonical term,
    class or None, exact / broader / none). A value in it is not sent to the value judge."""
    rows = csv.DictReader(open(os.path.join(ROOT, "tables", "facet_term_mappings.csv"), encoding="utf-8"))
    return {(r["facet"], r["term"]): (r["canonical"], r["class"] or None, r["match"] or "none") for r in rows}


VALUE_TABLE = load_values()


def allergen_class(term):
    return next((i for i, words in ALLERGEN.items() if re.search(rf"\b({words})\b", term.lower())), None)


# ---------------------------------------------------------------- candidates: local search, filtered by facet


def candidates(queries, facet=None, n=10):
    """Candidates for one name (facet None) or one facet value: search.py's ranking, query by query, kept only when
    the class can be what is asked: a food or substance for a name, a class in the facet's branch for a value."""
    out = {}
    for q in queries:
        for i in search(q):
            if i in out:
                continue
            if facet is None and not i.startswith(("FOODON_", "CHEBI_")):
                continue  # an ingredient is a food or a substance
            if facet is None and WHOLE_PLANT in ancestors(i) and FOOD_PRODUCT not in ancestors(i):
                continue  # "sweet basil plant" is the organism, not the food
            if facet and BRANCH[facet] not in ancestors(i) | ({"BFO_0000040"} if i.startswith("CHEBI_") else set()):
                continue
            entry = INDEX[i]
            out[i] = {
                "id": i,
                "label": entry["label"],
                "synonyms": entry["syn"][:4],
                "parents": [label(p) for p in sorted(entry["sup"]) if p in INDEX][:3],
                "definition": entry.get("def", "")[:200],
                "comment": entry.get("comment", "")[:200],
            }
            if len(out) >= n:
                break
        if len(out) >= n:
            break
    return list(out.values())[:n]


def render(cands):
    return (
        "\n".join(
            f"[{k}] {c['label']}"
            + (f" (synonyms: {', '.join(c['synonyms'])})" if c["synonyms"] else "")
            + (f"; parents: {', '.join(c['parents'])}" if c["parents"] else "")
            + (f"; definition: {c['definition']}" if c["definition"] else "")
            + (f"; comment: {c['comment']}" if c["comment"] else "")
            for k, c in enumerate(cands, 1)
        )
        or "(none)"
    )


# ---------------------------------------------------------------- judges


def decide(step, items, queries):
    """items: {text for the judge: facet or None}; queries: {text: [search terms]}. Returns {text: (id, match)}."""
    cands = {t: candidates(queries[t], items[t]) for t in items}
    inputs = {t: f"{t}\ncandidates:\n{render(cands[t])}" for t in items}
    answers = llm.run(step, inputs.values())
    result = {}
    for t in items:
        a, c = answers[inputs[t]], cands[t]
        n = a.get("choice") if isinstance(a.get("choice"), int) else 0
        match = a.get("match", "exact")
        result[t] = (c[n - 1]["id"], match) if 1 <= n <= len(c) and match in ("exact", "broader") else (None, "none")
    return result, cands


BETTER = {"exact": 0, "broader": 1, "none": 2}


def judge(step, items, queries):
    """One judge round, then a requery round for every item without an exact class: the LLM proposes other search
    terms, and the second answer replaces the first only when it is better (exact, then broader, then none)."""
    result, cands = decide(step, items, queries)
    misses = [t for t in items if result[t][1] in ("none", "broader")]
    asked = {t: f"{t}\nrejected: {'; '.join(c['label'] for c in cands[t]) or 'nothing found'}" for t in misses}
    proposals = llm.run("match_requery", asked.values())
    again = {t: [q for q in proposals[asked[t]].get("queries", []) if isinstance(q, str)][:3] for t in misses}
    again = {t: q for t, q in again.items() if q}
    if again:
        second, _ = decide(step, {t: items[t] for t in again}, again)
        result.update(
            {t: (i, m + ", requery") for t, (i, m) in second.items() if i and BETTER[m] < BETTER[result[t][1]]}
        )
    return result


# ---------------------------------------------------------------- per ingredient


def en(x):
    v = x.get("en") if isinstance(x, dict) else None
    return (", ".join(map(str, v)) if isinstance(v, list) else str(v or "")).strip()


def describe(f):
    return "; ".join(f"{k}: {', '.join(f[k])}" for k in DESCRIBING if f.get(k))


def name_key(name, f):
    """The name as the search and the judge get it: lower case, without a percentage, and without a bracket that
    repeats one of the row's remarks ("whey powder (milk)", "chicken egg (free-range)"). Those words are in the
    allergen, production, origin or other facet; they say something about the food, not what it is."""
    remarks = [w.strip() for k in REMARKS for v in f.get(k, []) for w in v.lower().split(",") if w.strip()]

    def drop(m):
        return "" if any(re.search(rf"\b{re.escape(v)}\b", m.group(0)) for v in remarks) else m.group(0)

    key = re.sub(r"\d+([.,]\d+)?\s*%", "", re.sub(r"\s*\([^()]*\)", drop, name.lower()))
    return re.sub(r"\s+", " ", key).strip() or name.lower()


def name_text(key, f):
    return f'ingredient: "{key}" ({describe(f).lower()})' if describe(f) else f'ingredient: "{key}"'


def value_key(facet, v):
    """One decision per facet value, whatever its number or spelling: apples and apple, flavourings and flavoring
    (the search's own normalisation: stemmed, American spelling)."""
    return facet, " ".join(tokens(v)) or v.lower()


def value_text(v, facet, examples):
    return f'term: "{v}"   facet: {facet}   examples: {", ".join(sorted(examples)[:3])}'


def main(args):
    out_dir = os.path.join(ROOT, "data", "interpreted")
    rows = {r["product_id"]: r for r in map(json.loads, open(os.path.join(out_dir, "faceted.jsonl"), encoding="utf-8"))}
    pids = args or list(rows)
    plan, examples, named = {}, {}, {}
    for pid in pids:
        routes = route(rows[pid])
        for ing in rows[pid]["ingredients"]:
            f = {k: [en(x) for x in v if en(x)] for k, v in (ing.get("facets") or {}).items()}
            name = en(ing.get("name") or {})
            kind, ident, field = routes[ing["path"]]
            if ident:
                named[(pid, ing["path"])] = (ident, field)
            key = name_key(name, f)
            plan[(pid, ing["path"])] = (f, name, kind, key)
            if kind == "food":
                for k in DESCRIBING:
                    for v in f.get(k, []):
                        if (k, v.lower()) not in VALUE_TABLE:
                            examples.setdefault(value_key(k, v), (v.lower(), set()))[1].add(key)
    names = {name_text(key, f): None for (f, _, kind, key) in plan.values() if kind == "food"}
    values = {value_text(v, k, ex): k for (k, _), (v, ex) in examples.items()}
    name_result = judge("match_name", names, {t: [t.split('"')[1]] for t in names})
    value_result = judge("match_value", values, {t: [t.split('"')[1]] for t in values})

    def value_decision(k, v):
        """[class or None, exact / broader / none, canonical term], from the table or from the judge. The canonical
        term of a judged value is its first spelling in the run."""
        if (k, v.lower()) in VALUE_TABLE:
            canonical, cls, how = VALUE_TABLE[(k, v.lower())]
            return [cls, how, canonical]
        spelling, names_with_it = examples[value_key(k, v)]
        return [*value_result[value_text(spelling, k, names_with_it)], spelling]

    out = []
    for pid in pids:
        for ing in rows[pid]["ingredients"]:
            f, name, kind, key = plan[(pid, ing["path"])]
            row = {"product_id": pid, "path": ing["path"], "text": ing["text"], "kind": kind, "name": name}
            if kind == "food":
                i, how = name_result[name_text(key, f)]
                row["type"] = i if how.startswith("exact") else None
                if how.startswith("broader"):
                    row["broader"] = i
                row["facets"] = {k: [value_decision(k, v) for v in f[k]] for k in DESCRIBING if f.get(k)}
            if kind == "additive":  # the code as written, or the one its name resolves to
                ident, field = named.get((pid, ing["path"]), (None, None))
                row["type"] = {c: CODES.get(re.sub(r"\s", "", c).upper(), []) for c in f.get("code") or [ident]}
                if ident:
                    row["named"] = {"id": ident, "found_in": field}
            if f.get("function"):
                row["function"] = [FUNCTIONS.get(x.lower(), "? " + x) for x in f["function"]]
            for k in ("allergen", "may_contain"):
                if f.get(k):
                    row[k] = [allergen_class(x) or "? " + x for x in f[k]]
            out.append(row)
    json.dump(out, open(os.path.join(out_dir, "matched.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(
        f"{len(out):,} rows of {len(pids):,} products -> {os.path.relpath(os.path.join(out_dir, 'matched.json'), ROOT)}"
    )


if __name__ == "__main__":
    main(sys.argv[1:])
