# /// script
# requires-python = ">=3.10"
# dependencies = ["pyoxigraph==0.5.13"]
# ///
"""The graphs that come from our tables and the pinned ontologies, after pipeline/3_build/build.py and nevo.py.

    uv run pipeline/3_build/lookups.py <kg_dir>

Reads <kg_dir>/used.tsv, used_nevo.tsv (the OBO classes and GS1 terms the graphs use) and manifest.json, and writes
to the same folder:

  additives.nq    bfgraph:additives   the whole additive table: E-numbers with names, the substances they cover,
                                      permitted functions, sub-specifications, groups, ranges; our function entities
  ontology.nq     bfgraph:ontology    every FoodOn/ChEBI/NCBITaxon/CDNO class used, and all its ancestors, with label
                                      and rdfs:subClassOf, and the FoodOn properties used (has ingredient), as
                                      foodon.owl states them. ChEBI classes take their parents from the ChEBI release,
                                      CDNO classes from FoodOn's import of CDNO; FoodOn's additive groupings are never
                                      a parent
  gs1.nq          bfgraph:gs1         every GS1 Web Vocabulary term used, with its type, English label and comment;
                                      each GS1 allergen code's FoodOn allergen class (skos:exactMatch); each GS1 label
                                      nutrient property's NEVO component property (bfkg:nevoComponent), the join to NEVO
  vocabulary.nq   bfgraph:vocabulary  our properties and classes, ontology/brandedfoodskg.ttl
  meta.nq         bfgraph:meta        the KG as a VoID/DCAT dataset with its named graphs and licence, and the PROV
                                      activity that made it, with the input files, ontology releases and scripts it used
"""

import collections
import csv
import gzip
import json
import os
import pickle
import re
import sys
import pyoxigraph as ox

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from build import GS1, NS, TRUE, enr, lit, obo, write

FOODON = os.path.join(ROOT, "data", "source", "ontologies", "foodon.owl")
CHEBI = os.path.join(ROOT, "data", "source", "ontologies", "chebi_release256_2026-10-06.obo.gz")
GS1_VOC = os.path.join(ROOT, "data", "source", "ontologies", "gs1Voc.ttl")
ONTOLOGY = os.path.join(ROOT, "ontology", "brandedfoodskg.ttl")  # our vocabulary
FOOD_ADDITIVE = "FOODON_03412972"
FOOD_PRODUCT = "FOODON_00001002"
FOOD_MATERIAL = "FOODON_00002403"
PROPERTIES = ["FOODON_00002420", "RO_0009001"]  # has ingredient, and its parent has substance added
OBO = "http://purl.obolibrary.org/obo/"


def table(name):
    return list(csv.DictReader(open(os.path.join(ROOT, "tables", "additives", name), encoding="utf-8")))


def triples(path, format):
    """subject IRI -> [(predicate IRI, object)] of an RDF file, blank nodes left out."""
    out = collections.defaultdict(list)
    for t in ox.parse(path=path, format=format):
        if isinstance(t.subject, ox.NamedNode) and not isinstance(t.object, ox.BlankNode):
            out[t.subject.value].append((t.predicate.value, t.object))
    return out


# ---------------------------------------------------------------- additives


def additives_graph():
    out = []
    covers = collections.defaultdict(list)
    for r in table("substance_chebi_mappings.csv"):
        for code in r["codes"].split("|"):
            covers[code].append(r["chebi"].replace(":", "_"))
    ranges = table("ranges.csv")
    for r in table("functions.csv"):
        out.append(
            (
                f"function:{r['id']}",
                [
                    ("rdf:type", "owl:Class"),
                    ("rdfs:label", lit(r["name_nl"], "nl")),
                    ("rdfs:label", lit(r["name_en"], "en")),
                ]
                + ([("skos:broader", f"function:{r['broader']}")] if r["broader"] else []),
            )
        )
    for r in table("additives.csv"):
        code = r["code"]
        po = [("rdf:type", "owl:Class"), ("rdfs:label", lit(code))]
        po += [("skos:prefLabel", lit(r["name_nl"], "nl"))] if r["name_nl"] else []
        po += [("skos:prefLabel", lit(r["name_en"], "en"))] if r["name_en"] else []
        po += [("rdfs:subClassOf", enr(r["parent"]))] if r["parent"] else []
        po += [("bfkg:coversSubstance", obo(c)) for c in dict.fromkeys(covers[code])]
        po += [("bfkg:permittedFunction", f"function:{f}") for f in r["functions"].split("|") if f]
        po += [("bfkg:derivedFromText", lit(x)) for x in r["derived_from"].split("|") if x]
        po += [("bfkg:sameSubstanceAs", enr(x)) for x in r["same_as"].split("|") if x]
        number = int(re.match(r"E(\d+)", code).group(1))
        inside = [x for x in ranges if int(x["from"]) <= number <= int(x["to"])]
        if inside:  # navigation only, not a superclass
            narrowest = min(inside, key=lambda x: int(x["to"]) - int(x["from"]))
            po.append(("bfkg:inRange", enr(narrowest["id"].replace(":", "-"))))
        out.append((enr(code), po))
    for r in table("groups.csv"):
        g = enr(r["id"].replace(":", "-"))
        po = [("rdf:type", "owl:Class"), ("bfkg:groupKind", lit(r["kind"]))]
        po += [("rdfs:label", lit(r["code"]))] if r["code"] else []
        po += [("skos:prefLabel", lit(r["name_nl"], "nl"))] if r["name_nl"] else []
        po += [("skos:prefLabel", lit(r["name_en"], "en"))] if r["name_en"] else []
        out.append((g, po))
        out += [(enr(m), [("rdfs:subClassOf", g)]) for m in r["members"].split("|") if m]
    for r in ranges:
        out.append(
            (
                enr(r["id"].replace(":", "-")),
                [("rdf:type", "skos:Concept"), ("skos:prefLabel", lit(r["name_en"], "en"))]
                + ([("skos:broader", enr(r["parent"].replace(":", "-")))] if r["parent"] else []),
            )
        )
    kinds = {
        "alt": "skos:altLabel",
        "abbrev": "skos:altLabel",
        "former": "skos:hiddenLabel",
        "narrower": "bfkg:narrowerLabel",
        "related": "bfkg:relatedLabel",
    }
    for r in table("labels.csv"):
        e = r["entity"]
        s = f"function:{e[2:]}" if e.startswith("F:") else enr(e.replace(":", "-"))
        out.append((s, [(kinds.get(r["type"], "skos:altLabel"), lit(r["label"], r["lang"] or None))]))
    return out, {c for cs in covers.values() for c in cs}


# ---------------------------------------------------------------- ontology module


def chebi_release():
    """Every ChEBI term (all stars): id -> label, is_a parents, obsolete."""
    out, term = {}, None
    for line in gzip.open(CHEBI, "rt", encoding="utf-8"):
        if line.startswith("["):
            term = {"label": None, "sup": [], "dep": False} if line.startswith("[Term]") else None
        elif term is not None and line.startswith("id: "):
            out[line[4:].strip().replace(":", "_")] = term
        elif term is not None and line.startswith("name: "):
            term["label"] = line[6:].strip()
        elif term is not None and line.startswith("is_a: "):
            term["sup"].append(line[6:].split()[0].replace(":", "_"))
        elif term is not None and line.startswith("is_obsolete: true"):
            term["dep"] = True
    return out


def ontology_graph(used):
    foodon = pickle.load(open(os.path.join(ROOT, ".cache", "foodon_index.pkl"), "rb"))
    chebi = chebi_release()
    has_subclass = {p for d in foodon.values() for p in d["sup"]}
    above = {}

    def ancestors(i):
        if i not in above:
            seen, todo = set(), [i]
            while todo:
                for s in foodon.get(todo.pop(), {}).get("sup", ()):
                    if s not in seen:
                        seen.add(s)
                        todo.append(s)
            above[i] = seen
        return above[i]

    grouping = {FOOD_ADDITIVE} | {i for i in has_subclass if i.startswith("FOODON_") and FOOD_ADDITIVE in ancestors(i)}

    def entry(i):
        if i.startswith("CHEBI_"):
            return chebi.get(i)
        d = foodon.get(i)  # parents: OBO ids only (the index also holds owl#Thing)
        return d and {
            "label": d["label"],
            "dep": d["dep"],
            "sup": sorted(s for s in d["sup"] if s not in grouping and re.fullmatch(r"[A-Za-z]+_\w+", s)),
        }

    out, todo, seen = [], sorted(used), set()
    while todo:
        i = todo.pop()
        if i in seen:
            continue
        seen.add(i)
        d = entry(i)
        if not d:  # not a class of these releases (a property)
            continue
        po = [("rdf:type", "owl:Class")] + ([("rdfs:label", lit(d["label"]))] if d["label"] else [])
        po += [("rdfs:subClassOf", obo(s)) for s in d["sup"]]
        po += [("owl:deprecated", TRUE)] if d["dep"] else []
        out.append((obo(i), po))
        todo += [s for s in d["sup"] if s not in seen]
    return out


def property_graph():
    """The FoodOn/RO properties we use, as foodon.owl states them: label, definition, parent, domain, range."""
    stated = triples(FOODON, ox.RdfFormat.RDF_XML)
    take = {
        NS["rdfs"] + "label": "rdfs:label",
        OBO + "IAO_0000115": "skos:definition",
        NS["rdfs"] + "subPropertyOf": "rdfs:subPropertyOf",
        NS["rdfs"] + "domain": "rdfs:domain",
        NS["rdfs"] + "range": "rdfs:range",
    }
    out = []
    for i in PROPERTIES:
        po = [("rdf:type", "owl:ObjectProperty")]
        for p, o in stated[OBO + i]:
            if p in take:
                po.append((take[p], o if isinstance(o, ox.NamedNode) else lit(o.value, "en" if "IAO" in p else None)))
        out.append((obo(i), po))
    return out


# ---------------------------------------------------------------- GS1 Web Vocabulary excerpt


def gs1_graph(used):
    """The GS1 terms used, as gs1Voc.ttl states them (type, English label and comment), the FoodOn class of each
    allergen code (tables/gs1_term_mappings.csv) and the NEVO component of each label nutrient."""
    stated = triples(GS1_VOC, ox.RdfFormat.TURTLE)
    foodon_of = {code: key for (kind, key), code in GS1.items() if kind == "allergen" and code}
    nevo_of = {prop: key for (kind, key), prop in GS1.items() if kind == "nutrient"}
    out = []
    for t in sorted(used):
        po = [
            (p, o)
            for p, o in stated.get(NS["gs1"] + t, [])
            if p == NS["rdf"] + "type" or p in (NS["rdfs"] + "label", NS["rdfs"] + "comment") and o.language == "en"
        ]
        po += [("skos:exactMatch", obo(foodon_of[t]))] if t in foodon_of else []
        po += [("bfkg:nevoComponent", f"nevocomp:{nevo_of[t].replace(':', '_')}")] if t in nevo_of else []  # NEVO's
        if po:  # property for the same nutrient
            out.append((f"gs1:{t}", [(f"<{p}>" if p.startswith("http") else p, o) for p, o in po]))
    return out, {foodon_of[t] for t in used if t in foodon_of}


# ---------------------------------------------------------------- vocabulary and meta

DESCRIPTION = (
    "A knowledge graph of the ingredient declarations and label nutrition of Dutch branded food products "
    "(LEDA), linked to FoodOn and ChEBI, together with the Dutch food composition table NEVO."
)
LICENCE = "<http://publications.europa.eu/resource/authority/licence/EUPL_1_2>"  # EUPL-1.2, EU licence authority table
RIGHTS = (
    "BrandedFoodsKG is licensed under the European Union Public Licence v1.2 (EUPL-1.2), except the third-party "
    "data it contains, which keep their own terms: the graph bfgraph:nevo is NEVO-online 2025/9.0 (RIVM, Bilthoven), "
    "which may be used only unchanged, with its source and version stated, and free of charge; the classes in "
    "bfgraph:ontology and bfgraph:gs1 keep the licences of FoodOn, ChEBI, NCBITaxon, CDNO and the GS1 Web Vocabulary."
)

GRAPHS = [
    (
        "declared",
        "What the label says: the product with its name, ingredient declaration and nutrition "
        "declaration, and each ingredient occurrence with its verbatim text, position, declared quantity "
        "and code.",
    ),
    (
        "interpreted",
        "Our reading of the label: one type per ingredient, functions, allergen marks, may contain, "
        "quality labels, notes, and the NEVO food a product is named as.",
    ),
    ("extension", "Classes and facet values we minted where FoodOn and ChEBI have none."),
    ("foodon-patch", "Facets of the FoodOn classes the ingredients are typed with, and subclass links FoodOn lacks."),
    ("shares", "Ingredient shares of the product, computed from the declared percentages."),
    (
        "nevo",
        "NEVO-online 2025/9.0 (RIVM) as published: foods, nutrient values with their sources, recipes, the "
        "components (one property each, with our mappings to CDNO and ChEBI) and food groups.",
    ),
    ("additives", "The additive table: E-numbers, the substances they cover, permitted functions, groups."),
    (
        "gs1",
        "The GS1 Web Vocabulary terms used, each GS1 allergen code's FoodOn allergen class, and each label "
        "nutrient's NEVO component.",
    ),
    (
        "ontology",
        "The FoodOn, ChEBI, NCBITaxon and CDNO classes used, with all their ancestors, and the FoodOn properties used.",
    ),
    ("vocabulary", "Our own properties and classes (ontology/brandedfoodskg.ttl)."),
    ("meta", "This description of the dataset and how it was made."),
]


def meta_graph(manifest):
    """The KG as a VoID/DCAT dataset whose named graphs are its subsets, all generated by one PROV activity (build.py,
    nevo.py, then lookups.py) that used the input files, ontology releases and the scripts."""
    scripts = [
        os.path.join(ROOT, "pipeline", s)
        for s in (
            "1_interpret/match.py",
            "1_interpret/search.py",
            "3_build/build.py",
            "3_build/nevo.py",
            "3_build/lookups.py",
        )
    ]
    files = set(manifest["inputs"]) | {
        os.path.relpath(path, ROOT).replace(os.sep, "/")
        for path in [FOODON, CHEBI, GS1_VOC, ONTOLOGY, os.path.join(ROOT, "tables", "additives", "ranges.csv")]
        + scripts
    }
    dataset, build = "<https://w3id.org/brandedfoodskg/dataset>", "<https://w3id.org/brandedfoodskg/dataset/build>"
    out = [
        (
            dataset,
            [
                ("rdf:type", "dcat:Dataset"),
                ("rdf:type", "void:Dataset"),
                ("dcterms:title", lit("BrandedFoodsKG", "en")),
                ("dcterms:description", lit(DESCRIPTION, "en")),
                ("dcterms:license", LICENCE),
                ("dcterms:rights", lit(RIGHTS, "en")),
                (
                    "void:classPartition",
                    [
                        ("void:class", "gs1:FoodBeverageTobaccoProduct"),
                        ("void:entities", ox.Literal(len(manifest["products"]))),
                    ],
                ),
            ]
            + [("void:subset", f"bfgraph:{g}") for g, _ in GRAPHS]
            + [("prov:wasGeneratedBy", build)],
        )
    ]
    out += [
        (
            f"bfgraph:{g}",
            [("rdf:type", "void:Dataset"), ("dcterms:description", lit(d, "en")), ("prov:wasGeneratedBy", build)],
        )
        for g, d in GRAPHS
    ]
    out.append(
        (
            build,
            [
                ("rdf:type", "prov:Activity"),
                ("rdfs:label", lit("pipeline/3_build: build.py, nevo.py, then lookups.py", "en")),
            ]
            + [("prov:used", [("rdf:type", "prov:Entity"), ("dcterms:identifier", lit(f))]) for f in sorted(files)],
        )
    )
    return out


def main(kg_dir):
    out_dir = os.path.join(ROOT, kg_dir)
    used = {
        line.strip() for f in ("used.tsv", "used_nevo.tsv") for line in open(os.path.join(out_dir, f), encoding="utf-8")
    }
    vocabulary = list(ox.parse(path=ONTOLOGY, format=ox.RdfFormat.TURTLE))
    used |= {
        "gs1:" + x.value[len(NS["gs1"]) :]
        for t in vocabulary
        for x in (t.predicate, t.object)
        if isinstance(x, ox.NamedNode) and x.value.startswith(NS["gs1"])
    }
    additives, substances = additives_graph()
    gs1, allergen_classes = gs1_graph({u[4:] for u in used if u.startswith("gs1:")})
    classes = (
        {u for u in used if not u.startswith("gs1:")} | substances | allergen_classes | {FOOD_PRODUCT, FOOD_MATERIAL}
    )
    ontology = ontology_graph(classes)
    write(os.path.join(out_dir, "additives.nq"), "additives", additives)
    write(os.path.join(out_dir, "gs1.nq"), "gs1", gs1)
    write(os.path.join(out_dir, "ontology.nq"), "ontology", property_graph() + ontology)
    write(
        os.path.join(out_dir, "vocabulary.nq"),
        "vocabulary",
        [(t.subject, [(t.predicate, t.object)]) for t in vocabulary],
    )
    write(os.path.join(out_dir, "meta.nq"), "meta", meta_graph(json.load(open(os.path.join(out_dir, "manifest.json")))))
    print(f"additives, gs1, ontology ({len(ontology):,} classes), vocabulary, meta -> {kg_dir}/")


if __name__ == "__main__":
    main(sys.argv[1])
