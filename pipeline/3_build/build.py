# /// script
# requires-python = ">=3.10"
# dependencies = ["pyoxigraph==0.5.13"]
# ///
"""Build the knowledge graph for a set of products from the faceted rows, the matcher's decisions and the LEDA rows.

    uv run pipeline/3_build/build.py <kg_dir> <faceted.jsonl> <matched.json> <leda.csv> [<product_id> ...]

Inputs: the faceted rows (pipeline/1_interpret/facets.py), the matcher's decisions for them (match.py), as curated
(pipeline/2_curate), the products' LEDA rows (data/source/leda.csv), and NEVO's food names (a product named as a
NEVO food is classified as it, nevo_by_name). The product node, allergen codes and quality
labels use the GS1 Web Vocabulary; tables/gs1_term_mappings.csv maps our allergen classes and quality labels to GS1 codes.
Output in <kg_dir> (data/kg/ in pipeline/run_all.py), one N-Quads file per named graph, written by Oxigraph:

  declared.nq       bfgraph:declared      copy: product, LEDA data, occurrences with text, position, declared % and code
  interpreted.nq    bfgraph:interpreted   the decisions: one type per ingredient, functions, allergen marks, notes,
                                          the NEVO food a product is named as
  extension.nq      bfgraph:extension     classes and facet values we mint where FoodOn/ChEBI has none
  foodon-patch.nq   bfgraph:foodon-patch  facets of a FoodOn class that every name typed with it agrees on
  shares.nq         bfgraph:shares        arithmetic on declared percentages
  used.tsv, manifest.json                 for lookups.py: the classes and GS1 terms used; the products and input files

The build makes no LLM calls and reads no meaning from text: it copies, looks up decisions already made and our
tables, and does arithmetic. Its rules and the model: README.md. A statement is written as (subject, [(predicate,
object), ...]): terms as CURIEs (bfkg:position, FOODON:03301449) or RDF literals, a blank node as a list of
(predicate, object) pairs, as [ ... ] in Turtle.
"""

import collections
import csv
import functools
import hashlib
import itertools
import json
import os
import re
import sys
import unicodedata
import pyoxigraph as ox

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "pipeline", "1_interpret"))
import match  # the matcher's own reading of a row: en(), describe(), allergen_class()
from search import label

HAS_INGREDIENT = "FOODON:00002420"  # FoodOn "has ingredient": the parent has the occurrence as an ingredient
FOOD_MATERIAL = "FOODON_00002403"  # FoodOn 'food material': every minted class is at least one

BFKG = "https://w3id.org/brandedfoodskg/"
NS = {
    "product": BFKG + "product/",
    "bfkg": BFKG + "vocab#",
    "bfgraph": BFKG + "graph/",
    "class": BFKG + "class/",
    "bfclass": BFKG + "class/",
    "bffacet": BFKG + "facet/",
    "enumber": BFKG + "enumber/",
    "function": BFKG + "function/",
    "facet": BFKG + "facet/",
    "nevo": BFKG + "nevo/",
    "nevocomp": BFKG + "nevo/component/",
    "gs1": "https://ref.gs1.org/voc/",
    "unit": "http://qudt.org/vocab/unit/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "dcterms": "http://purl.org/dc/terms/",
    "dcat": "http://www.w3.org/ns/dcat#",
    "void": "http://rdfs.org/ns/void#",
    "prov": "http://www.w3.org/ns/prov#",
}
DESCRIBING = match.DESCRIBING  # source, part, state, process, quality, kind: they go on the class
LABEL_ORDER = ["kind", "part", "source", "state", "process", "quality"]  # "flavouring (celery)", in this order
NUTRIENTS = [
    ("ENERGIEWAARDEINKCAL_KCAL", "energy", "E14"),  # the seven values of Reg. 1169/2011 art. 30(1), in
    ("VETTOTAAL_G", "fat", "GRM"),  # its order, as GS1 properties <x>PerNutrientBasis with
    ("VETZURENVERZADIGD_G", "saturatedFat", "GRM"),  # UN/ECE Rec. 20 unit codes (E14 kilocalorie, GRM
    ("KOOLHYDRATEN_G", "carbohydrates", "GRM"),  # gram); energy in kcal only. The only nutrient
    ("MONOENDISACCHARIDEN_G", "sugars", "GRM"),  # columns in the LEDA files
    ("EIWITTOTAAL_G", "protein", "GRM"),
    ("ZOUT_G", "salt", "GRM"),
]
BASIS = {"per100g": "GRM", "per100ml": "MLT"}  # VOEDINGSWAARDE_PER; "onbekend" or empty: no basis
PREPARATION = {"OBR": "UNPREPARED", "BER": "PREPARED", "ONB": "UNSPECIFIED"}  # CPV_BEREID_ONBEREID: onbereid, bereid,
# onbekend (read from the data: OBR raw chicken, cheese; BER tea, soup)
COMPARATORS = [
    (r"<|kleiner dan|minder dan", "bfkg:LessThan"),
    (r">|meer dan", "bfkg:GreaterThan"),
    (r"≤|max\.?|maximaal", "bfkg:AtMost"),
    (r"≥|ten ?minste|minimaal|min\.?", "bfkg:AtLeast"),
    (r"ca\.?|circa", "bfkg:Approximately"),
]
MARKERS = "*¹²³⁴⁵°"
ROMAN = re.compile(r"i|ii|iii|iv|v|vi|vii|viii|ix|x")


# ---------------------------------------------------------------- inputs


def read_leda(path, pids):
    """product id -> its LEDA row, each cell stripped, None when empty."""
    rows = csv.DictReader(open(path, encoding="utf-8", newline=""))
    return {
        r["PDT_ID_PRODUCTNIVEAU"]: {k: v.strip() or None for k, v in r.items()}
        for r in rows
        if r["PDT_ID_PRODUCTNIVEAU"] in pids
    }


def read_tables():
    def table(name):
        return csv.DictReader(open(os.path.join(ROOT, "tables", "additives", name), encoding="utf-8"))

    additives = {r["code"]: r for r in table("additives.csv")}
    groups = {r["code"]: r["id"] for r in table("groups.csv") if r["code"]}
    chebi = {}  # (code, substance name) -> ChEBI id
    for r in table("substance_chebi_mappings.csv"):
        for code in r["codes"].split("|"):
            chebi[(code, r["substance"].lower())] = r["chebi"].replace(":", "_")
    functions = {}  # Dutch or English function name -> function id
    for r in table("functions.csv"):
        functions.update(
            {n.lower(): r["id"] for n in (r["name_nl"], r["name_en"]) if n}
        )  # no "" key: 6 lack a Dutch name
    for r in table("labels.csv"):
        if r["entity"].startswith("F:"):
            functions[r["label"].lower()] = r["entity"][2:]
    return additives, groups, chebi, functions


ADDITIVES, GROUP_CODES, CHEBI_BY_NAME, FUNCTIONS = read_tables()
GROUPS_TABLE = {
    r["id"]: r for r in csv.DictReader(open(os.path.join(ROOT, "tables", "additives", "groups.csv"), encoding="utf-8"))
}
MODIFIED_STARCHES = {"G:modified_starches", *GROUPS_TABLE["G:modified_starches"]["members"].split("|")}
# The one kind of additive whose source is kept: a modified starch is a starch treated chemically,
# and the label names the plant ("gemodificeerd maïszetmeel"). It is typed with a class minted under its additive class
# (modified maize starch under Modified starches) that carries the source. Other additives' sources are left out.
STARCH_SOURCES = {}  # source term -> its usual decision on modified starches (main)
SUBCLASS_PATCH = [
    (r["class"], r["parent"])
    for r in csv.DictReader(open(os.path.join(ROOT, "tables", "foodon_subclass_patch.csv"), encoding="utf-8"))
]
GS1_TABLE = os.path.join(ROOT, "tables", "gs1_term_mappings.csv")
GS1 = {(r["kind"], r["key"]): r["gs1"] for r in csv.DictReader(open(GS1_TABLE, encoding="utf-8"))}
# ("allergen", FoodOn EU-14 class) -> AllergenTypeCode-..; ("label", canonical production value) -> a
# PackagingMarkedLabelAccreditationCode, or "" for a quality label GS1 has no code for
NEVO_FOODS = os.path.join(ROOT, "data", "source", "nevo", "NEVO2025_v9.0", "NEVO2025_v9.0.csv")  # names, for the
# products named as a NEVO food (nevo_by_name)


# ---------------------------------------------------------------- writing terms

USED = set()  # every OBO class and GS1 term used, for lookups.py


@functools.lru_cache(maxsize=1 << 16)
def node(x):
    """A CURIE -> its IRI node: bfkg:position, gs1:productName, FOODON:03301449 (any other prefix is an OBO
    ontology, http://purl.obolibrary.org/obo/FOODON_03301449); <IRI> as written."""
    if x.startswith("<"):
        return ox.NamedNode(x[1:-1])
    prefix, local = x.split(":", 1)
    if prefix == "gs1":
        USED.add(x)
    return ox.NamedNode(NS.get(prefix, f"http://purl.obolibrary.org/obo/{prefix}_") + local)


def lit(s, lang=None):
    return ox.Literal(s, language=lang)


def typed(v, datatype):
    return ox.Literal(v, datatype=node(f"xsd:{datatype}"))


def decimal(v):
    """A number as an xsd:decimal, in its shortest form without an exponent (8e-05 -> 0.00008)."""
    s = repr(float(v))
    return typed(s if "e" not in s else f"{float(v):.12f}".rstrip("0"), "decimal")


def num(v):
    """A number rounded to 4 decimals, as an xsd:decimal."""
    return decimal(round(float(v), 4))


TRUE = ox.Literal(True)
BLANK = itertools.count(1)


def quads(graph, blocks):
    """(subject, [(predicate, object)]) blocks -> quads in bfgraph:<graph>. Terms are CURIEs or RDF terms; an object
    that is a list of pairs is a blank node, labelled by the graph and a counter, so a rerun writes the same file."""

    def term(x):
        return node(x) if isinstance(x, str) else x

    g = node(f"bfgraph:{graph}")
    for s, pos in blocks:
        for p, o in pos:
            if isinstance(o, list):
                b = ox.BlankNode(f"{graph.replace('-', '')}{next(BLANK)}")
                yield ox.Quad(term(s), term(p), b, g)
                yield from quads(graph, [(b, o)])
            else:
                yield ox.Quad(term(s), term(p), term(o), g)


def write(path, graph, blocks):
    with open(path, "wb") as f:
        ox.serialize(quads(graph, blocks), f, format=ox.RdfFormat.N_QUADS)


def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "x"


def occ(pid, path):
    return f"product:{pid}/i/{path}"


def obo(i):
    """An OBO class by its id in FoodOn's index, as a CURIE: FOODON_03301449 -> FOODON:03301449. FoodOn gives 43
    classes a Wikidata IRI; the index keeps its last segment (Q5503208)."""
    USED.add(i)
    if re.fullmatch(r"Q\d+", i):
        return f"<https://www.wikidata.org/wiki/{i}>"
    return i.replace("_", ":", 1)


def class_id(iri):
    """The index id of a class written by obo(): FOODON:03301449 -> FOODON_03301449."""
    return iri.rsplit("/", 1)[1][:-1] if iri.startswith("<") else iri.replace(":", "_", 1)


def enr(code):
    return "enumber:" + code.replace("(", "-").replace(")", "")  # E450(i) -> enumber:E450-i


def nl(x):
    return str(x.get("nl") or "").strip() if isinstance(x, dict) else ""


# ---------------------------------------------------------------- lookups in our tables


def function_id(x):
    """A function facet entry -> our function id: the Dutch words first (a closed legal list), then the English."""
    return FUNCTIONS.get(nl(x).lower()) or FUNCTIONS.get(match.en(x).lower())


def normalise_code(s):
    """'E 450 i', 'E450I', 'e160a(ii)', 'E160B[II]' -> the table's form (E450(i), E160a(ii)); None if not a code.
    A trailing letter is a sub-letter or a roman numeral; the table decides which (E161i is a letter)."""
    m = re.fullmatch(r"(?:E|INS)?\s*[-.]?\s*(\d{3,4})\s*([a-z]*)\s*(?:[(\[]\s*([ivx]+)\s*[)\]])?", s.strip(), re.I)
    if not m:
        return None
    number, tail, roman = m.group(1), m.group(2).lower(), (m.group(3) or "").lower()
    forms = [f"E{number}{tail}({roman})"] if roman else [f"E{number}{tail}"]
    if not roman and ROMAN.fullmatch(tail):
        forms.append(f"E{number}({tail})")
    if not roman and len(tail) > 1 and ROMAN.fullmatch(tail[1:]):
        forms.append(f"E{number}{tail[0]}({tail[1:]})")
    # a sub-specification our table lacks (E160a(ii), Reg. 231/2012) is its code: the weakest true reading
    forms += (
        ([f"E{number}{tail}"] if roman else [])
        + ([f"E{number}{tail[:1]}"] if len(tail) > 1 else [])
        + ([f"E{number}"] if tail else [])
    )
    return next((f for f in forms if f in ADDITIVES or f in GROUP_CODES), forms[0])


def split_codes(x):
    """One code facet value may hold several codes ("E160b(i)/E160b(ii)", "E300/301", "E300-E920")."""
    parts = [y for y in re.split(r"\s*[/,;&+]\s*|\s+(?:en|and)\s+|(?<=[\dIiVv)])\s*-\s*(?=E\s*\d)", x) if y.strip()]
    return [
        f"E{y}" if re.fullmatch(r"\d{3,4}\w*", y.strip()) and parts[0].strip().upper().startswith("E") else y
        for y in parts
    ]


def code_by_name(x):
    """A name written where a code belongs ("acesulfame-K"): the code or group our tables give that name."""
    i = match.ADDITIVE_NAMES.get(match.norm(x.replace("-", " "))) or match.ADDITIVE_NAMES.get(match.norm(x))
    return i if i and not i.startswith("F:") else None


def additive_type(code):
    """The type of an additive: the ChEBI class of the code's preferred name; else the additive class; a bare
    family code is its group, as is a group named on the label ("fosfaten", "gemodificeerd zetmeel"); a code outside
    the table gets no type."""
    if code.startswith("G:"):
        return enr(code.replace(":", "-"))
    if code in ADDITIVES:
        linked = CHEBI_BY_NAME.get((code, ADDITIVES[code]["name_en"].lower()))
        return obo(linked) if linked else enr(code)
    if code in GROUP_CODES:
        return enr(GROUP_CODES[code].replace(":", "-"))
    return None


def squash(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def written_span(code_text, text):
    """The verbatim span of a code in the row text ('E 270' for E270, '160a' in 'E153-160a-E171'), or None if the label
    does not write the complete code."""
    chars = squash(code_text)
    if not chars:
        return None
    pattern = r"[\s\-.()\[\]]*".join(map(re.escape, chars))
    if chars[0] == "e":  # the E may be left out
        pattern = r"(?:e[\s\-.]*)?" + r"[\s\-.()\[\]]*".join(map(re.escape, chars[1:]))
    for m in re.finditer(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])", text, re.I):
        span, end = m.group(0), m.end()
        closing = ")" if span.count("(") > span.count(")") else "]" if span.count("[") > span.count("]") else ""
        if closing:
            tail = re.match(rf"\s*{re.escape(closing)}", text[end:])
            if not tail:
                continue
            end += tail.end()
        if re.match(r"[a-z0-9]|\s*[(\[]\s*[ivx]+\s*[)\]]", text[end:], re.I):
            continue
        return text[m.start() : end]
    return None


# ---------------------------------------------------------------- declared quantities


def quantity(text):
    """(value, comparator) for '86%', '<1%', 'ten minste 25%', '(34%)', '18%*'; None for anything else ('60% vol.',
    '148 g per 100 g')."""
    m = re.fullmatch(rf"\s*\(?\s*(.*?)\s*(\d+(?:[.,]\d+)?)\s*%\s*\)?[\s{MARKERS}]*", text or "")
    if not m:
        return None
    word = m.group(1).strip().lower()
    comparator = next((iri for pattern, iri in COMPARATORS if re.fullmatch(pattern, word)), None) if word else ""
    return None if comparator is None else (float(m.group(2).replace(",", ".")), comparator)


def marker(text):
    """A footnote marker written after the node's own words ('86% varkensvlees*', 'VRIJE-UITLOOPEI**')."""
    head = re.split(r"[(\[:]", text)[0]
    found = re.findall(rf"(?<=[^\s{MARKERS}])([{MARKERS}]+)", head)
    return found[-1] if found else None


# ---------------------------------------------------------------- collectors

INTERPRETED, SHARES = [], []  # (subject, [(predicate, object)]) blocks
VALUES = {}  # facet: IRI -> [facet, term, set of superclasses]
MINTED = {}  # description key -> Counter of (name en, name nl, has a production or origin remark)
ABOVE = collections.defaultdict(collections.Counter)  # description key -> Counter of the name judge's "broader" classes
VARIANTS = collections.defaultdict(
    collections.Counter
)  # minted key -> Counter of its rows' facet descriptions (key_of)
VALUE_DECISIONS = {}  # (facet, lemma) -> the one decision for that value (main)
PATCH = collections.defaultdict(dict)  # FoodOn/ChEBI class -> {name key: its description key}
REVIEWED = {}  # FoodOn/ChEBI class -> description key a correction table gives it
MEANING_CLASSES = collections.defaultdict(set)  # reviewed meaning id -> actual class references in this build
ALLERGENS = collections.defaultdict(dict)  # product id -> {GS1 allergen code: CONTAINS / MAY_CONTAIN}
NOTED = collections.defaultdict(set)  # subject -> what notes() wrote on it, for the current product


def value_iri(facet, term, decision):
    """A facet value as the value judge or facet_term_mappings.csv decided it: exact -> the class; broader -> a minted value
    under that class; none (or no answer) -> a minted value on its own. A value from the table comes with its
    canonical term ("oils" -> oil), which names the minted value."""
    d = list(decision or [])
    lemma = match.value_key(facet, (d[2] if len(d) > 2 and d[2] else term))[1]
    d = VALUE_DECISIONS.get((facet, lemma), d)  # one decision per value, the reviewed one first
    i, how = (d + [None, "none"])[:2]
    term = d[2] if len(d) > 2 and d[2] else term
    how = (how or "none").split(",")[0]
    if i and how == "exact":
        return obo(i)
    iri = f"facet:{facet}-{slug(lemma)}"  # named by the lemma: silver onion = silver onions
    v = VALUES.setdefault(iri, [facet, term, set()])
    if i and how == "broader":
        v[2].add(obo(i))
    return iri


def description(f, decided):
    """facet -> sorted value IRIs, for the describing facets of a food row, from the matcher's per-value decisions."""
    out = {}
    for k in DESCRIBING:
        if f.get(k):
            got = decided.get(k, [])
            out[k] = sorted({value_iri(k, t, d) for t, d in zip(f[k], got) if len(t.strip()) > 1})  # not "a"
    return {k: v for k, v in out.items() if v}


def corrected(facets):
    """facet -> sorted value IRIs for a row a correction table decided (pipeline/2_curate/curate.py): its own values,
    [class, exact / broader / none, term] each, in place of the facets pass's."""
    return {k: sorted({value_iri(k, d[2], d) for d in v}) for k, v in facets.items() if v}


def key_of(values):
    return tuple(sorted((k, v) for k, vs in values.items() for v in vs))


def mint_key(values, broader):
    """A minted class's identity: its values, with kind and part as one role (the facets pass puts "acid"
    of lemon in either), and, when no kind or part says what the food is, the class the name judge found it under:
    "rundvlees" and "runder gelatine" both come with source cattle only, and are not one class. VARIANTS keeps the
    facets as the rows gave them, for the class's description."""
    key = tuple(sorted({("head" if k in ("kind", "part") else k, v) for k, vs in values.items() for v in vs}))
    if broader and not any(k == "head" for k, _ in key):
        key += (("genus", obo(broader)),)
    VARIANTS[key][key_of(values)] += 1
    return key


def value_decisions(mrows):
    """(facet, lemma) -> the one decision every row gets for that value: the correction tables' where they have
    one, else the value judge's; the most frequent of either."""
    seen = collections.defaultdict(lambda: (collections.Counter(), collections.Counter()))
    for rows in mrows.values():
        for r in rows:
            if r.get("kind") == "food":
                for facet, ds in (r.get("facets") or {}).items():
                    for d in ds:
                        if d and len(d) > 2 and d[2]:
                            seen[(facet, match.value_key(facet, d[2])[1])][0 if r.get("correction") else 1][
                                tuple(d)
                            ] += 1
    return {k: list((reviewed or judged).most_common(1)[0][0]) for k, (reviewed, judged) in seen.items()}


# ---------------------------------------------------------------- one product


def build(pid, rec, mrows, L, routes):
    """The product's declared statements; its interpreted ones and shares go to INTERPRETED and SHARES. routes:
    match.route(rec), the matcher's own routing from our tables (no LLM): the kind of every row, whatever the matched
    file says."""
    NOTED.clear()
    by_path = {r["path"]: r for r in rec["ingredients"]}
    decided = {r["path"]: r for r in mrows}
    facets = {p: (r.get("facets") or {}) for p, r in by_path.items()}
    flat = {p: {k: [match.en(x) for x in v if match.en(x)] for k, v in fs.items()} for p, fs in facets.items()}
    kind = {p: routes[p][0] for p in by_path}
    for p in by_path:  # a row a correction table decides by its own key or text is an
        m = decided.get(p, {})  # ingredient, though the facets pass left it only remarks ("E"
        if (
            kind[p] == "note"
            and m.get("kind") == "food"
            and m.get("corrected_by") in ("row", "text")  # and "H" in
            and not match.ONLY_ALLERGENS.match(by_path[p]["text"])
        ):  # a vitamin list, "SCHAR")
            kind[p] = "food"
            facets[p] = {x: v for x, v in facets[p].items() if x != "other"}  # the remark was the row's name
            flat[p] = {x: v for x, v in flat[p].items() if x != "other"}
    parent = {}
    for p in by_path:
        q = p
        while q:
            q = q.rsplit(".", 1)[0] if "." in q else ""
            if q in by_path:
                break
        parent[p] = q  # the nearest row above it; the product ("") at top level
    children = collections.defaultdict(list)
    for p in sorted(by_path, key=lambda p: [int(x) for x in p.split(".")] if p else []):
        if p and kind[p] != "note":
            children[parent[p]].append(p)

    def heads(p):
        return facets[p].get("function") or (facets[p].get("kind", []) if match.function_words(facets[p]) else [])

    product_iri = f"product:{pid}"
    declared = [product(pid, L, children[""])]
    plain = {}  # path -> plain declared %, for the shares
    for p, row in by_path.items():
        f, fs, k = flat[p], facets[p], kind[p]
        if k == "note":  # not an ingredient (match.route): no occurrence
            on = product_iri if not parent[p] else occ(pid, parent[p])
            marks = [
                x
                for key in ("allergen", "source", "kind", "part")
                for x in fs.get(key, [])
                if match.en(x) and match.allergen_class(match.en(x).lower())
            ]
            if marks and "." in p:  # "bevat : selderij", "specerijen (SELDERIJ)": an allergen mark
                notes(pid, on, {"allergen": marks})  # on the parent
            else:  # a statement: one note on the product, its allergens in the
                notes(pid, product_iri, {x: fs[x] for x in ("allergen", "may_contain") if fs.get(x)})  # summary
                INTERPRETED.append((product_iri, [("bfkg:note", lit(row["text"].strip(), "nl"))]))
            continue
        if not p:  # the product's remarks: pieces of one sentence joined
            fs = dict(fs, other=sentences(fs.get("other", []), L.get("INGREDIENTTEKST_TRIMMED")))
        elif k == "slot" and fs.get("source"):  # "emulgator (TARWE)": the source is an allergen mark
            fs = dict(fs, allergen=fs.get("allergen", []) + fs["source"])
        notes(pid, product_iri if not p else occ(pid, p), fs)
        if not p:
            continue
        s = occ(pid, p)
        slot = k == "slot" or (
            k == "additive" and children[p] and match.function_words(fs) and not routes[p][1]
        )  # codes
        # on a slot head, its function word in the function or the kind
        d = [
            ("rdf:type", "bfkg:FunctionSlot" if slot else "bfkg:IngredientOccurrence"),
            ("bfkg:declaredText", lit(row["text"], "nl")),
        ]
        if parent[p] == (p.rsplit(".", 1)[0] if "." in p else ""):
            d.append(("bfkg:position", ox.Literal(children[parent[p]].index(p) + 1)))  # the rank among the sibling
            # occurrences: a statement or a folded detail leaves no gap
        mk = marker(row["text"])
        if mk:
            d.append(("bfkg:footnoteMarker", lit(mk)))
        if row.get("declared_percent"):
            d.append(declared_quantity(row["declared_percent"], p, plain))

        # functions: the row's own, else (for a member) its slot's
        own = [(x, function_id(x)) for x in heads(p)]  # a slot's function word may be its kind ("meelverbeteraar")
        of_slot = [function_id(x) for x in heads(parent[p])] if kind.get(parent[p]) == "slot" else []
        functions = list(dict.fromkeys([fid for _, fid in own if fid] or [fid for fid in of_slot if fid]))
        i = [("bfkg:declaredFunction" if slot else "bfkg:hasFunction", f"function:{x}") for x in functions]
        i += [("bfkg:functionText", lit(nl(x) or match.en(x), "nl")) for x, fid in own if not fid]

        if k == "food":  # the matcher's name decision, if it took the row for a food
            m = decided.get(p, {}) if decided.get(p, {}).get("kind") == "food" else {}
            values = corrected(m["facets"]) if m.get("correction") else description(f, m.get("facets", {}))
            if m.get("type"):
                i.insert(0, ("rdf:type", obo(m["type"])))
                PATCH[m["type"]][(m.get("name", "").lower(), match.describe(f))] = key_of(values)
                if m.get("correction"):
                    REVIEWED[m["type"]] = key_of(values)
            elif values:
                key = mint_key(values, m.get("broader"))
                mint(key, m, row, f, fs)
                if m.get("broader"):
                    ABOVE[key][obo(m["broader"])] += 1
                i.insert(0, ("rdf:type", ("minted", key)))
            else:
                i.insert(0, ("bfkg:unmatched", TRUE))

            if m.get("correction"):
                classes = [o for pred, o in i if pred == "rdf:type"]
                MEANING_CLASSES[m["correction"]].update(classes or [None])

        if k == "additive":
            codes = list(
                dict.fromkeys(
                    (normalise_code(y) or code_by_name(y), y) for x in f.get("code", []) for y in split_codes(x)
                )
            )
            codes = [(c, x) for c, x in codes if c]
            ident = routes[p][1]
            if ident:  # named without a code ("citroenzuur"): the code it names
                codes = [(ident, None)]
            if len(codes) > 1 and not children[p]:  # split only into the codes the label writes ("SOJALECITHINE*"
                written = [(c, x) for c, x in codes if written_span(x, row["text"])]  # got E322 and E476 from the
                by_name = match.additive_by_name(row, fs)[0]  # facets pass, written nowhere)
                codes = written or ([(by_name, None)] if by_name else [])
            starch = len(codes) == 1 and codes[0][0] in MODIFIED_STARCHES and not (children[p] and not ident)
            if children[p] and not ident and (slot or len(codes) != 1):
                for c, x in codes:  # the members are child rows ("E414 & E444 (acacia gom & saib)"):
                    if written_span(x, row["text"]):  # the codes stay as written, on the row
                        d.append(("bfkg:declaredCode", enr(c)))
                i = [(q, o) for q, o in i if q in ("bfkg:declaredFunction", "bfkg:functionText")]
            elif len(codes) == 1:  # one additive, also a named row whose children are that
                c, x = codes[0]  # same additive ("gemodificeerd zetmeel (maïs, aardappel)",
                # "E955 kunstmatige zoetstoffen (sucralose)")
                t = additive(c, x, row["text"], d)
                sources = starch_source(f, decided.get(p, {})) if t and starch else []
                if sources:  # modified maize starch, under Modified starches (or E1422)
                    key = mint_key({"kind": [t], "source": sources}, None)
                    mint(key, decided.get(p, {}), row, f, fs)
                    i.insert(0, ("rdf:type", ("minted", key)))
                else:
                    i.insert(0, ("rdf:type", t) if t else ("bfkg:unmatched", TRUE))
            elif not codes:
                i.insert(0, ("bfkg:unmatched", TRUE))
            else:  # "E202/E211": one member per code; the row itself is a group
                i = [(q, o) for q, o in i if q != "bfkg:hasFunction"]  # the members carry it, with their types
                if "/" in row["text"]:
                    d.append(("bfkg:memberSeparator", lit("/")))
                for n, (c, x) in enumerate(codes, 1):
                    member = occ(pid, f"{p}-{n}")
                    d.append((HAS_INGREDIENT, member))
                    md = [("rdf:type", "bfkg:IngredientOccurrence"), ("bfkg:position", ox.Literal(n))]
                    t = additive(c, x, row["text"], md)
                    declared.append((member, md))
                    INTERPRETED.append(
                        (
                            member,
                            [("rdf:type", t) if t else ("bfkg:unmatched", TRUE)]
                            + [("bfkg:hasFunction", f"function:{x}") for x in functions],
                        )
                    )

        d += [(HAS_INGREDIENT, occ(pid, c)) for c in children[p]]
        declared.append((s, d))
        if i:
            INTERPRETED.append((s, i))
    shares(pid, by_path, plain, parent, children)
    allergen_summary(pid)
    if incomplete(children[""], kind, by_path, plain, L):
        INTERPRETED.append((product_iri, [("bfkg:incompleteStatement", TRUE)]))
    return declared


MINOR = re.compile(
    r"(zee|keuken|jodium|gejodeerd |nitriet)?zout|water|zuursel|stremsel|(starter|zuursel)?culture?s?|"
    r"kweek|enzym\w*|melkzuurbacteri\w*",
    re.I,
)
CULTURE = re.compile(r"zuursel|stremsel|cultu|kweek|enzym|melkzuurbacteri", re.I)


def incomplete(top, kind, by_path, plain, L):
    """A statement that leaves out the product's main ingredient, read conservatively: either the top level
    is one function slot or additive and the list declares a share under 90% ("Gem.k. gouda 48+": "anti
    klontermiddel: aardappelzetmeel (2%)"); or it is only slots, additives and minor foods, among them a culture,
    rennet or enzyme ("Milner extra belegen 30+": "zout, zuursel, stremsel, conserveermiddel (E251), kleurstof"). And
    the list does not name the product (no row head in the name, no name word in a row): salt, water, a sweetener
    or an additive sold as such ("conserveermiddel (E211)" for sodium benzoate) list only themselves."""
    if not top:
        return False
    name = (L.get("PRODNAAM_DERIVED") or "").lower()
    texts = " ".join(r["text"].lower() for p, r in by_path.items() if p)
    heads = {p: re.split(r"[(\[:]", by_path[p]["text"], maxsplit=1)[0].strip(" *0123456789,.%").lower() for p in top}
    if any(h and h in name for h in heads.values()) or any(w in texts for w in re.findall(r"[^\W\d_]{4,}", name)):
        return False
    added = {p for p in top if kind[p] in ("slot", "additive")}
    minor = {p for p in top if p not in added and MINOR.fullmatch(heads[p])}
    if len(top) == 1 and added:
        return any(v < 90 for v in plain.values())
    return len(added) + len(minor) == len(top) and any(CULTURE.search(heads[p]) for p in minor)


def allergen_summary(pid):
    """The product's allergens in GS1's form, from the marks and may-contain values on all its rows: one details node
    per allergen (an untyped gs1:AllergenDetails: the range of gs1:hasAllergen says so), CONTAINS when any row marks
    it, else MAY_CONTAIN (GS1 gives one level). This is the only place a "may contain" is stated."""
    found = ALLERGENS.get(pid)
    if found:
        INTERPRETED.append(
            (
                f"product:{pid}",
                [
                    (
                        "gs1:hasAllergen",
                        [
                            ("gs1:allergenType", f"gs1:{code}"),
                            ("gs1:allergenLevelOfContainmentCode", f"gs1:LevelOfContainmentCode-{level}"),
                        ],
                    )
                    for code, level in sorted(found.items(), key=lambda x: (x[1], x[0]))
                ],
            )
        )


def additive(code, written, text, d):
    """Declared code (only if the label writes it) on d, and the occurrence's type by the ladder. written is None for
    an additive named without a code: it is typed the same way, with no declared code."""
    span = written_span(written, text) if written else None
    if span:
        if not any(p == "bfkg:declaredText" for p, _ in d):
            d.append(("bfkg:declaredText", lit(span, "nl")))
        d.append(("bfkg:declaredCode", enr(code)))
    return additive_type(code)


def sentences(remarks, declaration):
    """A product's remarks, where several are pieces of one sentence of the declaration, joined into that sentence
    : the facets pass took the allergen names out of "Dit product kan sporen van noten en andere allergenen
    bevatten." and left "Dit product kan sporen van" / "en andere" / "bevatten"."""
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", declaration or "") if s.strip()]

    def inside(x, s):
        return bool(nl(x)) and nl(x).lower().strip(" .") in s.lower()

    out, joined = [], set()
    for x in remarks:
        hits = [s for s in parts if inside(x, s)]
        if len(hits) == 1 and sum(inside(y, hits[0]) for y in remarks) > 1:
            if hits[0] not in joined:
                joined.add(hits[0])
                out.append({"nl": hits[0]})
        else:
            out.append(x)
    return out


def mint(key, m, row, f, fs):
    """Count a row's names for the minted class of its description key: the corrected row's concept labels, else the
    row's own name; whether the row has a production or origin remark ("free-range egg" says more than the class)."""
    name = m.get("label") or row.get("name") or {}
    dutch = {x: [nl(v) for v in fs.get(x, []) if nl(v)] for x in match.REMARKS}
    remark = bool(f.get("production") or f.get("origin"))
    MINTED.setdefault(key, collections.Counter())[
        (match.name_key(match.en(name), f), match.name_key(nl(name), dutch), remark)
    ] += 1


def starch_source(f, m):
    """The source values of a modified starch, decided: the row's own (its correction table's, else the value
    judge's), else as the same term was decided on other modified starches (STARCH_SOURCES: rows the matcher took for
    additives were never decided, "E1422 (maïs)"). A term never decided ("starch", a word run in from the next
    ingredient) is left out."""
    if m.get("correction"):
        own = corrected({"source": (m.get("facets") or {}).get("source", [])}).get("source", [])
    else:
        own = (
            description({"source": f.get("source", [])}, {"source": (m.get("facets") or {}).get("source", [])}).get(
                "source", []
            )
            if (m.get("facets") or {}).get("source")
            else []
        )
    if own:
        return own
    out = []
    for t in f.get("source", []):
        d = STARCH_SOURCES.get(t.lower())
        if d:
            out.append(value_iri("source", t, d))
    return sorted(set(out))


def starch_sources(recs, mrows, routes):
    """Source term -> the decision it most often got on modified starches with one source and one decision."""
    seen = collections.defaultdict(collections.Counter)
    for rec in recs:
        decided = {r["path"]: r for r in mrows[rec["product_id"]]}
        for x in rec["ingredients"]:
            src = [match.en(v) for v in (x.get("facets") or {}).get("source", []) if match.en(v)]
            dec = ((decided.get(x["path"]) or {}).get("facets") or {}).get("source") or []
            if routes[rec["product_id"]][x["path"]][1] in MODIFIED_STARCHES and len(src) == len(dec) == 1:
                seen[src[0].lower()][tuple(dec[0])] += 1
    return {t: list(c.most_common(1)[0][0]) for t, c in seen.items()}


def declared_quantity(q, p, plain):
    """The declared quantity: its text, and its value (as written, unrounded), comparator and unit when it is a %."""
    out = [("bfkg:quantityText", lit(q))]
    parsed = quantity(q)
    if parsed:
        value, comparator = parsed
        out += ([("bfkg:comparator", comparator)] if comparator else []) + [
            ("bfkg:value", decimal(value)),
            ("bfkg:unit", "unit:PERCENT"),
            ("bfkg:quantityKind", "bfkg:QUID"),
        ]
        if not comparator:
            plain[p] = value
    return ("bfkg:declaredQuantity", out)


def shares(pid, by_path, plain, parent, children):
    """Declared % -> share of the product. A top-level % is the share. Below a parent with a point share
    s, the declared siblings decide the basis: relative (% × s) when they sum to 100 (±1) or one of
    them is above s, which only a relative % can be; absolute (the % itself) when every child is declared and they sum
    to s (±5% of s, at most 1); else the interval spanning both readings. Below a parent without one: nothing."""
    point = {}
    for p in by_path:  # parents come before their children
        if p not in plain:
            continue
        v, q = plain[p], parent[p]
        if not q:
            point[p] = v
            share = [("bfkg:value", num(v)), ("bfkg:method", "bfkg:DeclaredTopLevel")]
        elif q in point:
            s, siblings = point[q], [plain[c] for c in children[q] if c in plain]
            total = sum(siblings)
            if 99 <= total <= 101 or max(siblings) > s + 0.001:
                point[p] = v * s / 100
                share = [("bfkg:value", num(v * s / 100)), ("bfkg:method", "bfkg:DeclaredRelativeTimesParent")]
            elif all(c in plain for c in children[q]) and abs(total - s) <= min(1, 0.05 * s):  # every child declared
                point[p] = v
                share = [("bfkg:value", num(v)), ("bfkg:method", "bfkg:DeclaredAbsolute")]
            else:
                share = [
                    ("bfkg:lowerBound", num(v * s / 100)),
                    ("bfkg:upperBound", num(min(v, s))),
                    ("bfkg:method", "bfkg:DeclaredBasisUnclear"),
                ]
        else:
            continue
        SHARES.append((occ(pid, p), [("bfkg:estimatedShareOfProduct", share)]))


def product(pid, L, top):
    """The product node: its LEDA id, name and ingredient declaration, in GS1 terms, and its nutrition declaration.
    Nothing else of LEDA: the KG is about ingredients and nutrients."""
    po = [("rdf:type", "gs1:FoodBeverageTobaccoProduct"), ("bfkg:ledaId", lit(pid))]
    po += [
        (prop, lit(L[col], "nl"))
        for col, prop in (
            ("PRODNAAM_DERIVED", "gs1:productName"),
            ("INGREDIENTTEKST_TRIMMED", "gs1:ingredientStatement"),
        )
        if L.get(col)
    ]
    po += [(HAS_INGREDIENT, occ(pid, p)) for p in top]
    return (f"product:{pid}", po + nutrition(L))


def nutrition(L):
    """The label's nutrition declaration in GS1's form: the seven values as gs1:<x>PerNutrientBasis on the
    product, zero or not, and the basis (per 100 g / 100 ml) and preparation state the values are for, when LEDA
    gives them. The value nodes are not typed: rdfs:range already says what they are."""
    values = [(prop, unit, L[col]) for col, prop, unit in NUTRIENTS if L.get(col)]
    if not values:
        return []
    out = [
        (
            f"gs1:{prop}PerNutrientBasis",
            [("gs1:value", typed(repr(round(float(v), 4)), "float")), ("gs1:unitCode", lit(unit))],
        )
        for prop, unit, v in values
    ]
    unit = BASIS.get(re.sub(r"\s", "", (L.get("VOEDINGSWAARDE_PER") or "").lower()))
    if unit:
        out += [
            ("gs1:nutrientBasisQuantity", [("gs1:value", typed("100.0", "float")), ("gs1:unitCode", lit(unit))]),
            ("gs1:nutrientBasisQuantityType", "gs1:NutrientBasisQuantityCode-BY_MEASURE"),
        ]
    state = PREPARATION.get(L.get("CPV_BEREID_ONBEREID") or "")
    if state:
        out.append(("gs1:preparationInformation", [("gs1:preparationCode", f"gs1:PreparationTypeCode-{state}")]))
    return out


def name_key(s):
    """A name as its lower-case words in sorted order, punctuation dropped but < > % + kept: 'Halfvolle melk' and
    NEVO's 'Melk halfvolle' have one key, 'Rundvlees <5 g vet' and 'Rundvlees >5 g vet' two."""
    return tuple(sorted(re.sub(r"[^\w<>%+ ]", " ", s.lower()).split()))


def nevo_by_name():
    """name key -> the NEVO food with that Dutch name. A product whose name has the key of exactly one NEVO food is
    classified as that food (bfkg:nevoFoodByName); a key two foods share decides nothing."""
    rows = list(csv.reader(open(NEVO_FOODS, encoding="utf-8", newline=""), delimiter="|"))
    code, name = rows[0].index("NEVO-code"), rows[0].index("Voedingsmiddelnaam/Dutch food name")
    codes = collections.defaultdict(set)
    for r in rows[1:]:
        codes[name_key(r[name])].add(r[code])
    return {k: c.pop() for k, c in codes.items() if len(c) == 1}


def notes(pid, s, fs):
    """Allergen marks, may contain, production, origin and other remarks of a row or of the product. Allergens are GS1
    allergen codes (EU-14 level), the FoodOn class mapped to each in bfgraph:gs1. An allergen mark is kept on the row
    (bfkg:allergenMark); every mark and every "may contain" goes into the product's GS1 allergen summary, which is
    where "may contain" is stated. A may-contain word without a code stays as text on the row. A quality label is
    bfkg:certification with its GS1 code."""
    out = []
    for facet, prop, level in (
        ("allergen", "bfkg:allergenMark", "CONTAINS"),
        ("may_contain", "bfkg:mayContain", "MAY_CONTAIN"),
    ):
        for x in fs.get(facet, []):
            cls = match.allergen_class(match.en(x)) if match.en(x) else None
            code = GS1.get(("allergen", cls)) if cls else None
            if code:
                USED.add(cls)  # the FoodOn class the code maps to, for the ontology module
                if facet == "allergen":
                    out.append((prop, f"gs1:{code}"))
                before = ALLERGENS[pid].get(code)
                ALLERGENS[pid][code] = "CONTAINS" if "CONTAINS" in (before, level) else "MAY_CONTAIN"
            else:
                out.append((f"{prop}Text", lit(nl(x) or match.en(x), "nl")))
    for facet, prop in (("production", "bfkg:productionText"), ("origin", "bfkg:originText"), ("other", "bfkg:note")):
        for x in fs.get(facet, []):
            out += [(prop, lit(nl(x), "nl"))] if nl(x) else []
            out += [(prop, lit(match.en(x), "en"))] if facet != "other" and match.en(x) else []
            known = match.VALUE_TABLE.get((facet, match.en(x).lower()))
            if known:  # a production value of facet_term_mappings.csv: also as a class
                canonical, cls, _ = known
                label_code = GS1.get(("label", canonical))
                iri = f"gs1:{label_code}" if label_code else obo(cls) if cls else f"facet:production-{slug(canonical)}"
                if not label_code and not cls:
                    VALUES.setdefault(iri, ["production", canonical, set()])
                if label_code is not None:  # a quality label: GS1's code, else our minted value
                    out.append(("bfkg:certification", iri))
                else:  # a production method: FoodOn class or minted value
                    out.append(("bfkg:production", iri))
    out = [x for x in dict.fromkeys(out) if x not in NOTED[s]]  # a child's allergen mark may repeat its parent's
    NOTED[s].update(out)
    if out:
        INTERPRETED.append((s, out))


# ---------------------------------------------------------------- classes: minted, and facets of FoodOn classes


def value_label(iri):
    if iri.startswith("enumber:"):  # an additive class as the kind of a minted modified starch
        return next(
            r["name_en"]
            for c, r in list(ADDITIVES.items()) + list(GROUPS_TABLE.items())
            if enr(c.replace(":", "-")) == iri
        )
    if iri.startswith("facet:"):
        return VALUES[iri][1]
    return re.sub(r"\s+food (product|material)$", "", label(class_id(iri)))


def facets_of(key):
    """The facets a minted class is described with: those of the description its rows give most often."""
    return VARIANTS[key].most_common(1)[0][0] if VARIANTS[key] else tuple(x for x in key if x[0] != "genus")


def class_iris():
    """A minted class's IRI: a hash of its description key, with the full IRIs of its values. It stays the same as long
    as the class is defined by the same values, whatever their labels."""
    iris = {
        key: "class:" + hashlib.sha1("\n".join(f"{k} {node(v).value}" for k, v in key).encode()).hexdigest()[:10]
        for key in MINTED
    }
    assert len(set(iris.values())) == len(iris)
    return iris


def public_curie(iri):
    """Readable output prefixes; these aliases do not change any published IRI."""
    if iri.startswith("class:"):
        return "bfclass:" + iri.split(":", 1)[1]
    if iri.startswith("facet:"):
        return "bffacet:" + iri.split(":", 1)[1]
    return iri


def write_class_mappings(out_dir, iris):
    """Link local review keys and created characteristic classes to actual graph IRIs.

    Only meanings encountered in the selected branded-product build are included.
    Multiple keys can resolve to the same class; a key is not itself a class IRI.
    """
    with open(os.path.join(ROOT, "corrections", "reviewed_ingredient_meanings.csv"), encoding="utf-8") as f:
        labels = {r["meaning_id"]: r for r in csv.DictReader(f)}
    with open(os.path.join(out_dir, "reviewed_meaning_class_mappings.csv"), "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["meaning_id", "label_en", "label_nl", "resulting_class", "class_iri", "class_origin"])
        for meaning, refs in sorted(MEANING_CLASSES.items()):
            resolved = sorted({iris[r[1]] if isinstance(r, tuple) else r for r in refs if r is not None})
            for iri in resolved or [None]:
                origin = "project-created" if iri and iri.startswith("class:") else "external" if iri else "unmatched"
                writer.writerow(
                    [
                        meaning,
                        labels[meaning]["label_en"],
                        labels[meaning]["label_nl"],
                        public_curie(iri) if iri else "",
                        node(iri).value if iri else "",
                        origin,
                    ]
                )
    with open(
        os.path.join(out_dir, "created_characteristic_class_mappings.csv"), "w", encoding="utf-8", newline=""
    ) as f:
        writer = csv.writer(f)
        writer.writerow(["facet", "canonical_term", "resulting_class", "class_iri", "class_origin"])
        for iri, (facet, term, _) in sorted(VALUES.items()):
            writer.writerow([facet, term, public_curie(iri), node(iri).value, "project-created"])


def class_names(names):
    """A minted class's English and Dutch names, most frequent first: those of rows without a production or origin
    remark where there are any, with doubled words collapsed ("brown brown candy sugar sugar"; "cous cous" stays)."""
    plain = {k: v for k, v in names.items() if not k[2]} or names
    ranked = sorted(plain.items(), key=lambda x: (-x[1], x[0]))

    def once(n):
        return re.sub(r"\b(\w{5,})(?:\s+\1\b)+", r"\1", n, flags=re.I)

    return (
        list(dict.fromkeys(once(n) for (n, _, _), _ in ranked if n)),
        list(dict.fromkeys(once(n) for (_, n, _), _ in ranked if n)),
    )


def extension(iris):
    out = []
    first = {key: (class_names(names)[0] or [""])[0].lower() for key, names in MINTED.items()}
    shared = collections.Counter(first.values())
    for key, names in sorted(MINTED.items(), key=lambda kv: iris[kv[0]]):
        en_names, nl_names = class_names(names)
        facets = facets_of(key)
        if en_names and shared[en_names[0].lower()] > 1:  # classes with one name ("flavouring" of celery, of apricot):
            extra = [value_label(v) for f in LABEL_ORDER for k, v in facets if k == f]  # the label says what tells
            extra = [x for x in dict.fromkeys(extra) if x.lower() not in en_names[0].lower()]  # them apart
            if extra:
                en_names[0] = f"{en_names[0]} ({', '.join(extra)})"
        po = [("rdf:type", "owl:Class")]
        po += [("rdfs:label", lit(en_names[0], "en"))] if en_names else []
        po += [("rdfs:label", lit(nl_names[0], "nl"))] if nl_names else []
        po += [("skos:altLabel", lit(n, "en")) for n in en_names[1:]] + [
            ("skos:altLabel", lit(n, "nl")) for n in nl_names[1:]
        ]
        po += [(f"bfkg:{k}", v) for k, v in facets]
        genus = next(
            ([v for k, v in facets if k == g] for g in ("kind", "part", "source") if any(k == g for k, _ in facets)), []
        )
        if ABOVE[key]:  # the class the name judge found it to be a kind of, the most
            po.append(("rdfs:subClassOf", sorted(ABOVE[key].items(), key=lambda x: (-x[1], x[0]))[0][0]))  # frequent
        elif (
            len(genus) == 1
            and not genus[0].startswith("NCBITaxon:")
            and not (genus[0].startswith("facet:") and not VALUES[genus[0]][2])
        ):
            po.append(("rdfs:subClassOf", genus[0]))
        else:  # no genus, an organism (a food is not one) or a minted value
            po.append(("rdfs:subClassOf", obo(FOOD_MATERIAL)))  # with nothing above it
        out.append((iris[key], po))
    for iri, (facet, term, above) in sorted(VALUES.items()):
        out.append(
            (
                iri,
                [("rdf:type", "owl:Class"), ("rdfs:label", lit(term, "en")), ("bfkg:facet", lit(facet))]
                + [("rdfs:subClassOf", x) for x in sorted(above)],
            )
        )
    return out


def foodon_patch():
    """A facet value goes on FoodOn class X only when every distinct name typed with X carries it (and it is not
    X itself): the weakest reading the matcher's decisions agree on. A class that a correction table types
    with (corrections/) takes that table's facets instead: they were reviewed as a description of X.
    ChEBI classes get no facets: a chemical is defined by its structure, not by the words of its name (citroenzuur
    is citric acid, not a lemon product)."""
    out = []
    for x, keys in sorted(PATCH.items()):
        if x.startswith("CHEBI_"):
            continue
        common = set(REVIEWED[x]) if x in REVIEWED else set.intersection(*(set(k) for k in keys.values()))
        common -= {(f, obo(x)) for f in DESCRIBING}
        if common:
            out.append((obo(x), [(f"bfkg:{f}", v) for f, v in sorted(common)]))
    for c, parent in SUBCLASS_PATCH:  # "X (qualifier)" under X where FoodOn has not put it
        if c in USED:
            out.append((obo(c), [("rdfs:subClassOf", obo(parent))]))
    return out


# ---------------------------------------------------------------- output


def main(args):
    out_dir, faceted, matched, leda_path, ids = os.path.join(ROOT, args[0]), args[1], args[2], args[3], set(args[4:])
    os.makedirs(out_dir, exist_ok=True)
    mrows = collections.defaultdict(list)
    for r in json.load(open(matched, encoding="utf-8")):
        mrows[r["product_id"]].append(r)
    wanted = ids or set(mrows)
    recs = [r for r in map(json.loads, open(faceted, encoding="utf-8")) if r["product_id"] in wanted]
    leda = read_leda(leda_path, wanted)
    routes = {rec["product_id"]: match.route(rec) for rec in recs}
    VALUE_DECISIONS.update(value_decisions(mrows))
    STARCH_SOURCES.update(starch_sources(recs, mrows, routes))
    by_name = nevo_by_name()
    with open(os.path.join(out_dir, "declared.nq"), "wb") as f:  # written product by product
        for rec in recs:
            pid = rec["product_id"]
            ox.serialize(
                quads("declared", build(pid, rec, mrows[pid], leda[pid], routes[pid])), f, format=ox.RdfFormat.N_QUADS
            )
            food = by_name.get(name_key(leda[pid]["PRODNAAM_DERIVED"] or ""))
            if food:
                INTERPRETED.append((f"product:{pid}", [("bfkg:nevoFoodByName", f"nevo:{food}")]))

    iris = class_iris()
    write(
        os.path.join(out_dir, "interpreted.nq"),
        "interpreted",
        ((s, [(p, iris[o[1]] if isinstance(o, tuple) else o) for p, o in po]) for s, po in INTERPRETED),
    )
    write(os.path.join(out_dir, "extension.nq"), "extension", extension(iris))
    write(os.path.join(out_dir, "foodon-patch.nq"), "foodon-patch", foodon_patch())
    write(os.path.join(out_dir, "shares.nq"), "shares", SHARES)
    write_class_mappings(out_dir, iris)
    open(os.path.join(out_dir, "used.tsv"), "w", encoding="utf-8").write("".join(i + "\n" for i in sorted(USED)))
    inputs = [
        faceted,
        matched,
        leda_path,
        NEVO_FOODS,
        GS1_TABLE,
        os.path.join(ROOT, "tables", "foodon_subclass_patch.csv"),
        os.path.join(ROOT, "tables", "facet_term_mappings.csv"),
        os.path.join(ROOT, "corrections", "reviewed_ingredient_meanings.csv"),
    ] + [
        os.path.join(ROOT, "tables", "additives", t)
        for t in ("additives.csv", "groups.csv", "substance_chebi_mappings.csv", "functions.csv", "labels.csv")
    ]
    json.dump(
        {
            "products": sorted(r["product_id"] for r in recs),
            "inputs": [os.path.relpath(p, ROOT).replace(os.sep, "/") for p in inputs],
        },
        open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8"),
        indent=1,
    )
    print(f"{len(recs):,} products, {len(MINTED):,} minted classes, {len(VALUES):,} minted facet values -> {args[0]}/")


if __name__ == "__main__":
    main(sys.argv[1:])
