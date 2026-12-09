# /// script
# requires-python = ">=3.10"
# dependencies = ["pyoxigraph==0.5.13"]
# ///
"""Write NEVO-online 2025/9.0 into the KG: its foods with their nutrient values, recipes and sources, and its 137
components, each mapped to CDNO.

    uv run pipeline/3_build/nevo.py <kg_dir>

Run it after build.py and before lookups.py. The KG gets all of NEVO (2,328 foods, 260,400 values, all 137 components),
whichever products it has. Inputs: data/source/nevo/NEVO2025_v9.0/ (the food table, the details with one row per
value, the component list, the recipes) and tables/nevo/ (component_ontology_mappings.csv, component_groups.csv, food_foodon_mappings.csv). Output in
<kg_dir>: nevo.nq (bfgraph:nevo), and used_nevo.tsv (the OBO classes and GS1 terms it names, for lookups.py).

A NEVO food is written as a product is. Its values hang on it as the label values hang on a product, one property
per nutrient: nevocomp:PROT [ gs1:value ; gs1:unitCode ; dcterms:source ] where a product has gs1:proteinPerNutrientBasis
[ gs1:value ; gs1:unitCode ]. Its basis (per 100 g edible part, or 100 ml) is on the food. A recipe is the food having
ingredients (FoodOn 'has ingredient'), each an occurrence classified by another NEVO food, with NEVO's relative amount
as its declared quantity. The component property is NEVO's own, precise term; it says once which CDNO concentration
class it measures (bfkg:measuredQuality) or, where CDNO has only a broader one, which (bfkg:broaderQuality), and which
ChEBI or CDNO substance (bfkg:measuredSubstance). The food table repeats the details' values, and its lists 'contains
traces of' and 'is fortified with' are the values' flags, so only the details and the flags are written.
"""

import collections
import csv
import json
import os
import sys

import pyoxigraph as ox
from build import HAS_INGREDIENT, TRUE, USED, lit, obo, slug, typed, write

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
NEVO_DIR = os.path.join(ROOT, "data", "source", "nevo", "NEVO2025_v9.0")
FILES = {
    k: os.path.join(NEVO_DIR, f"NEVO2025_v9.0{s}.csv")
    for k, s in (
        ("foods", ""),
        ("details", "_Details"),
        ("components", "_Nutrienten_Nutrients"),
        ("recipes", "_Recepten_Recipes"),
    )
}
TABLES = [
    os.path.join(ROOT, "tables", "nevo", t)
    for t in ("component_ontology_mappings.csv", "component_groups.csv", "food_foodon_mappings.csv")
]
RELEASE = "2025/9.0"
CITATION = (
    "NEVO online, version 2025/9.0. RIVM, Bilthoven. https://doi.org/10.21945/25A333E7-AC00-4201-8245-ACF3FC2A6BA5"
)
UNIT = {"g": "GRM", "mg": "MGM", "µg": "MC", "kJ": "KJO", "kcal": "E14"}  # UN/ECE Rec. 20, as gs1:unitCode
BASIS = {"per 100g": "GRM", "per 100ml": "MLT"}
FLAG = {"TR": "bfkg:trace", "+": "bfkg:fortified"}
MAPPING = {"exact": "bfkg:measuredQuality", "broader": "bfkg:broaderQuality"}
RELEASE_IRI = "nevo:release/2025-9.0"


def nvc(code):
    """A NEVO component's property: nevocomp:PROT, nevocomp:F18_2CN6 (a colon in the IRI trips up Turtle tools; the code itself
    is the property's skos:notation)."""
    return "nevocomp:" + code.replace(":", "_")


def number(text, datatype):
    """NEVO writes decimals with a comma; the value keeps NEVO's digits."""
    return typed(text.strip('"').replace(",", "."), datatype)


def read(name):
    rows = list(csv.reader(open(FILES[name], encoding="utf-8", newline=""), delimiter="|"))
    return rows[0], rows[1:]


def table(path):
    return list(csv.DictReader(open(path, encoding="utf-8")))


def nevo_graph():
    _, foods = read("foods")
    _, details = read("details")
    _, component_rows = read("components")
    _, recipes = read("recipes")
    components = {r["code"]: r for r in table(TABLES[0])}
    foodon = {r["code"]: r["foodon"].split("|") for r in table(TABLES[2])}  # each a class the food is: exactly, or as
    # well (pasteurized and whole milk)
    # One value per (food, component). The details list PROT, CHO, FAT, FIBT and ASH under two groups each: the rows
    # are the same but for the group columns, and for 71 values the reference text (the value then has both sources).
    values, sources_of = {}, collections.defaultdict(list)
    for r in details:
        key = (r[3], r[9])
        values.setdefault(key, r)
        if (r[15], r[16]) not in sources_of[key]:
            sources_of[key].append((r[15], r[16]))

    # Sources: NEVO's code and its reference text, as given on each value. A code can have several texts
    # (MI0232.03453R points to the recipe of food 1656 for one food and of food 71 for another), so a source is the
    # pair; the reference file repeats the pairs, in cp1252 with fewer characters (alfa for α), and is not read.
    texts = collections.defaultdict(list)
    for key in values:
        for c, t in sources_of[key]:
            if t not in texts[c]:
                texts[c].append(t)
    source = {
        (c, t): f"nevo:source/{c}" if len(ts) == 1 else f"nevo:source/{c}/{i}"
        for c, ts in texts.items()
        for i, t in enumerate(ts, 1)
    }

    by_food = collections.defaultdict(list)
    for (food, _), r in values.items():
        by_food[food].append(r)
    recipe_rows = collections.defaultdict(list)
    for r in recipes:
        recipe_rows[r[1]].append(r)
    order = {c: i for i, c in enumerate(dict.fromkeys(r[2] for r in component_rows))}  # NEVO's component order

    out = [
        (
            RELEASE_IRI,
            [
                ("rdf:type", "dcat:Dataset"),
                ("dcterms:title", lit("NEVO-online " + RELEASE, "en")),
                (
                    "dcterms:publisher",
                    lit("RIVM (National Institute for Public Health and the Environment), Bilthoven"),
                ),
                ("dcterms:bibliographicCitation", lit(CITATION)),
                (
                    "dcterms:rights",
                    lit(
                        "© RIVM 2025. Use is allowed if unchanged and with the source and version number stated. "
                        "The values here are as published; the mappings to CDNO and ChEBI and the FoodOn "
                        "classes of the foods are ours.",
                        "en",
                    ),
                ),
            ],
        )
    ]
    food_groups = {}
    for f in sorted(foods, key=lambda f: int(f[3])):
        code = f[3]
        food_groups[slug(f[1])] = (f[1], f[2])
        po = [("rdf:type", "bfkg:NevoFood")] + [("rdf:type", obo(c)) for c in foodon.get(code, [])]
        po += [("bfkg:nevoCode", lit(code)), ("rdfs:label", lit(f[4], "nl")), ("rdfs:label", lit(f[5], "en"))]
        po += [("skos:altLabel", lit(f[6], "nl"))] if f[6] else []
        po += [("bfkg:nevoRemark", lit(f[8], "nl"))] if f[8] else []
        po += [
            ("bfkg:category", f"nevo:food-group/{slug(f[1])}"),
            (
                "bfkg:nutrientBasisQuantity",
                [("gs1:value", typed("100.0", "float")), ("gs1:unitCode", lit(BASIS[f[7]]))],
            ),
            ("void:inDataset", RELEASE_IRI),
        ]
        for r in sorted(by_food[code], key=lambda r: order[r[9]]):
            v = [("gs1:value", number(r[12], "float")), ("gs1:unitCode", lit(UNIT[r[13]]))]
            v += [("dcterms:source", source[s]) for s in sources_of[(code, r[9])]]
            v += [(FLAG[r[14]], TRUE)] if r[14] else []
            po.append((nvc(r[9]), v))
        for i, r in enumerate(recipe_rows.get(code, []), 1):
            amount = number(r[7], "decimal")
            if "." not in amount.value:  # a decimal, as the products' declared % are
                amount = typed(amount.value + ".0", "decimal")
            po.append((HAS_INGREDIENT, f"nevo:{code}/i/{i}"))
            out.append(
                (
                    f"nevo:{code}/i/{i}",
                    [
                        ("rdf:type", "bfkg:IngredientOccurrence"),
                        ("bfkg:position", ox.Literal(i)),
                        ("bfkg:nevoFood", f"nevo:{r[4]}"),
                        (
                            "bfkg:declaredQuantity",
                            [
                                ("bfkg:quantityText", lit(r[7].strip('"'))),
                                ("bfkg:value", amount),
                                ("bfkg:unit", "unit:PERCENT"),
                                ("bfkg:quantityKind", "bfkg:NevoRecipeAmount"),
                            ],
                        ),
                    ],
                )
            )
        out.append((f"nevo:{code}", po))

    # Recipe ingredients that are not foods of this release (removed from NEVO): their code and the names the recipe gives.
    for code in sorted({r[4] for r in recipes} - {f[3] for f in foods}, key=int):
        r = next(r for r in recipes if r[4] == code)
        out.append(
            (
                f"nevo:{code}",
                [
                    ("rdf:type", "bfkg:NevoFood"),
                    ("bfkg:nevoCode", lit(code)),
                    ("rdfs:label", lit(r[5], "nl")),
                    ("rdfs:label", lit(r[6], "en")),
                    (
                        "rdfs:comment",
                        lit(f"A recipe ingredient that is not a food of NEVO-online {RELEASE} (removed).", "en"),
                    ),
                ],
            )
        )

    for (c, t), iri in sorted(source.items(), key=lambda kv: kv[1]):
        out.append((iri, [("bfkg:nevoSourceCode", lit(c)), ("dcterms:bibliographicCitation", lit(t.strip()))]))
    for s, (nl, en) in sorted(food_groups.items()):
        out.append(
            (
                f"nevo:food-group/{s}",
                [
                    ("rdf:type", "skos:Concept"),
                    ("skos:inScheme", "nevo:food-group"),
                    ("skos:prefLabel", lit(nl, "nl")),
                    ("skos:prefLabel", lit(en, "en")),
                ],
            )
        )
    out.append(
        (
            "nevo:food-group",
            [("rdf:type", "skos:ConceptScheme"), ("skos:prefLabel", lit(f"NEVO-online {RELEASE} food groups", "en"))],
        )
    )

    # The components, as published, one property each: NEVO's names and unit, its groups, the component a group is
    # named after (PROTPL and PROTAN in "Eiwit totaal": a breakdown of PROT), and our mappings to CDNO and ChEBI.
    groups_of, breakdown_of = collections.defaultdict(list), collections.defaultdict(list)
    breakdown = {(g["group_nl"], g["group_en"]): g["breakdown_of"] for g in table(TABLES[1])}
    group_names = {}
    for r in component_rows:
        g = slug(r[0])
        group_names[g] = (r[0], r[1])
        groups_of[r[2]].append(g)
        if breakdown[(r[0], r[1])]:
            breakdown_of[r[2]].append(breakdown[(r[0], r[1])])
    names = {r[2]: (r[3].strip(), r[4].strip(), r[5]) for r in component_rows}
    for code in sorted(names, key=order.get):
        nl, en, unit = names[code]
        c = components[code]
        po = [
            ("rdf:type", "owl:ObjectProperty"),
            ("rdfs:subPropertyOf", "bfkg:nevoValue"),
            ("skos:notation", lit(code)),
            ("rdfs:label", lit(nl, "nl")),
            ("rdfs:label", lit(en, "en")),
            ("bfkg:nevoUnit", lit(unit)),
        ]
        po += [("bfkg:nevoGroup", f"nevo:component-group/{g}") for g in groups_of[code]]
        po += [("bfkg:nevoBreakdownOf", nvc(b)) for b in breakdown_of[code]]
        po += [(MAPPING[c["match"]], obo(q.replace(":", "_"))) for q in c["quality"].split(";") if q]
        po += [("bfkg:measuredSubstance", obo(c["substance"].replace(":", "_")))] if c["substance"] else []
        out.append((nvc(code), po))
    for g, (nl, en) in group_names.items():
        out.append(
            (
                f"nevo:component-group/{g}",
                [("rdf:type", "bfkg:NevoComponentGroup"), ("rdfs:label", lit(nl, "nl")), ("rdfs:label", lit(en, "en"))],
            )
        )
    return out


def main(kg_dir):
    out_dir = os.path.join(ROOT, kg_dir)
    write(os.path.join(out_dir, "nevo.nq"), "nevo", nevo_graph())
    open(os.path.join(out_dir, "used_nevo.tsv"), "w", encoding="utf-8").write("".join(i + "\n" for i in sorted(USED)))
    manifest_path = os.path.join(out_dir, "manifest.json")
    manifest = json.load(open(manifest_path, encoding="utf-8"))
    files = {os.path.relpath(path, ROOT).replace(os.sep, "/") for path in list(FILES.values()) + TABLES}
    manifest["inputs"] = sorted(set(manifest["inputs"]) | files)
    json.dump(manifest, open(manifest_path, "w", encoding="utf-8"), indent=1)
    print(f"NEVO-online {RELEASE} -> {kg_dir}/nevo.nq")


if __name__ == "__main__":
    main(sys.argv[1])
