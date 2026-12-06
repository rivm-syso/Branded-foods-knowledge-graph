## TODO: 
- add author and citation info once abstract is finalized
- internal review of code and resource
-

# BrandedFoodsKG

A knowledge graph of the ingredient declarations and label nutrition of Dutch branded food products (LEDA), linked to
FoodOn and ChEBI, together with the Dutch food composition table NEVO.

Each product's ingredient list is kept as written on the label and as an ordered, nested tree of ingredient
occurrences. Every occurrence keeps its verbatim text, position and declared percentage, and is typed with a FoodOn or
ChEBI class, or with a class we mint where they have none. E-numbers, additive functions, allergens and quality labels
link to controlled codes (EU Regulation 1333/2008, the GS1 Web Vocabulary). All of NEVO 2025 is included, with its
nutrient values and recipes, its components mapped to CDNO and ChEBI and its commodity foods to FoodOn; products named
as a NEVO food are linked to it, and the label nutrients to NEVO's components, so labels and NEVO compare. Of LEDA, the
graph holds each product's id, name, ingredient declaration and label nutrients.

| | |
|---|---|
| Products | 106,212 |
| Ingredient occurrences | 1.73 million, at every nesting level |
| NEVO 2025/9.0 | 2,328 foods, 260,400 nutrient values, 695 recipes |
| Triples | 15.4 million, in 11 named graphs |

IRIs use `https://w3id.org/brandedfoodskg/` (registration pending).

## Data

The raw input and the knowledge graph are published together on Zenodo; unpacked into `data/`, they are:

- **The raw input**, `data/source/leda.csv`: the LEDA extract of the KG's 106,212 products
  (`pipeline/0_extract/extract.py`), UTF-8, one row per product: `PDT_ID_PRODUCTNIVEAU` and `CPV_ID` (the product and
  the version of its label), `PRODNAAM_DERIVED` (name), `INGREDIENTTEKST_TRIMMED` (the declaration), the seven EU label
  nutrients of Reg. 1169/2011 art. 30(1) (`ENERGIEWAARDEINKCAL_KCAL`, `VETTOTAAL_G`, `VETZURENVERZADIGD_G`,
  `KOOLHYDRATEN_G`, `MONOENDISACCHARIDEN_G`, `EIWITTOTAAL_G`, `ZOUT_G`), their basis `VOEDINGSWAARDE_PER` (per 100g,
  per 100ml, onbekend) and state `CPV_BEREID_ONBEREID` (OBR unprepared, BER prepared, ONB unknown; given for 30,871
  products). Nothing else of LEDA.
- **The knowledge graph**, `data/release/brandedfoodskg.nq.gz`: all eleven named graphs as N-Quads, which load into
  any triple store (GraphDB, Jena, Virtuoso, Oxigraph, rdflib), with the vocabulary `brandedfoodskg.ttl` (as in
  [ontology/](ontology/brandedfoodskg.ttl)). It is what `queries/` runs on.

From the raw input to the graph, the pipeline also reads, in `data/source/`: `ontologies/foodon.owl` (FoodOn release
[2026-09-20](http://purl.obolibrary.org/obo/foodon/releases/2026-09-20/foodon.owl)),
`ontologies/chebi_release256_2026-10-06.obo.gz` (ChEBI release 256), `ontologies/gs1Voc.ttl` (the GS1 Web Vocabulary
v1.16), and NEVO-online 2025/9.0 in `nevo/NEVO2025_v9.0/`, which the `nevo` graph republishes as a knowledge graph;
NEVO's source files can be downloaded from
[RIVM](https://www.rivm.nl/en/dutch-food-composition-database/use-of-nevo-online/request-dataset). The parsed
declarations and the LLM output the published graph was built from are available on request.

## Pipeline

```
LEDA export         not public
   │  0 extract     pipeline/0_extract     draw the products, write the LEDA extract, parse each declaration into a
   ▼                                       tree with an LLM
data/source/        LEDA extract (the raw input), ingredient trees, NEVO 2025, FoodOn, ChEBI, GS1
   │  1 interpret   pipeline/1_interpret   two LLM passes over each tree (tag, facets), then FoodOn/ChEBI matching
   ▼                                       by local search and LLM judges
data/interpreted/   the LLM output
   │  2 curate      pipeline/2_curate      the curation step: the reviewed corrections in corrections/ in place of
   ▼                                       the LLM's decisions
data/curated/
   │  3 build       pipeline/3_build       the graphs, one N-Quads file per named graph; no LLM, deterministic
   ▼
data/kg/
   │  4 release     pipeline/4_release     the graphs in one gzipped N-Quads file
   ▼
data/release/       the knowledge graph
```

The LLM of stages 0 and 1 is Gemma 4 31B (`google/gemma-4-31b-it` at a fixed revision, run locally with vLLM in FP8,
temperature 0, its output constrained to JSON; `pipeline/gemma.py`). The prompts are in `pipeline/0_extract/parse.py`
and `pipeline/1_interpret/prompts/`.

```
uv run pipeline/run_all.py --from parse     # stages 0 to 3 from data/source/leda.csv; stages 0 and 1 need a GPU
uv run pipeline/run_all.py                  # stages 2 and 3 from the LLM output in data/interpreted/, about 10 minutes
uv run pipeline/4_release/release.py        # data/release/
```

`run_all.py` takes product ids to build only those products, `--from <step>` to start at another step, and `--out`
for another folder than `data/kg/`. From the same LLM output, a rerun gives byte-identical files, the release
included; the LLM steps give comparable, not identical, output on other hardware. Python 3.14;
[uv](https://docs.astral.sh/uv/) runs every script with the libraries it declares inline (the build `pyoxigraph`,
stages 0 and 1 `vllm`, `pydantic` and `pandas`). `sample.py` and `extract.py` show how the raw input was drawn from
LEDA; they need the LEDA export, which is not public.

| Stage | Step | Reads | Writes |
|---|---|---|---|
| 0 extract | `sample.py`: products drawn at random among those with an ingredient declaration and all seven label nutrients | a LEDA export | product ids |
| | `extract.py`: the LEDA columns the KG uses | the ids, the export | `data/source/leda.csv` |
| | `parse.py`: **LLM**, each declaration a rooted tree of text spans, the output constrained to a JSON schema | `leda.csv` | `data/source/trees.jsonl` |
| 1 interpret | `facets.py`: **LLM**, the tag and facets passes | `trees.jsonl` | `data/interpreted/faceted.jsonl` |
| | `match.py`: additives, functions and allergens through our tables; names and facet values through local search and an **LLM** judge (`search.py`, index by `index_foodon.py`) | the faceted rows | `data/interpreted/matched.json` |
| 2 curate | `curate.py`: the correction tables applied | `data/interpreted/`, `corrections/` | `data/curated/` |
| 3 build | `build.py`: the graphs `declared`, `interpreted`, `extension`, `foodon-patch`, `shares` | `data/curated/`, `data/source/leda.csv`, `tables/`, NEVO's food names | `data/kg/` |
| | `nevo.py`: the graph `nevo`, all of NEVO-online 2025/9.0 | `data/source/nevo/`, `tables/nevo/` | `data/kg/` |
| | `lookups.py`: the graphs `additives`, `gs1`, `ontology`, `vocabulary`, `meta` | `data/kg/`, `tables/additives/`, the ontologies | `data/kg/` |
| 4 release | `release.py`: one N-Quads file, with the vocabulary | `data/kg/` | `data/release/` |

### Stage 1: from trees to faceted, matched ingredients

**Tag** (`prompts/tag.txt`): for the product and every ingredient that has parts under it, each part is either an
`ingredient` of its own or a `detail` of the item (what it is made of, its kind, how it is made, an allergen, a
label, its origin, another name, a remark). The parts of a detail are not tagged. **Facets** (`prompts/facets.txt`):
for the product and every ingredient, one call with its own words (its text without its parts), its details and the
item it is listed under. The answer is the full name plus facets, each entry with the Dutch words and an English
term. Details are not rows; their words are in their parent's facets. The facets follow FoodEx2's where the data
needs them:

| Facet | FoodEx2 | Examples |
|---|---|---|
| source | source, source-commodities | soy, apple, pig, milk, cocoa (a whole food is just its source) |
| part | part-nature | oil, juice, flour, starch, protein, fibre, extract, syrup, whey, peel |
| state | physical-state | powder, flakes, pieces, puree, paste |
| process | process, extent-of-cooking | concentrated, modified, hydrolysed, dried, roasted, isolated |
| quality | qualitative-info, fat-content | natural, skimmed, full-fat, gluten-free |
| production | production-method | organic, free-range, Beter Leven, Fairtrade |
| origin, kind, function, code, allergen, may_contain, other | (none; kind is the base term when source and part do not say it) | country, cheese, emulsifier, E-number, allergen words, may-contain statements |

**Matching** (`match.py`):
- **Additives, functions and allergens** go through our tables and FoodOn's 14 allergen-labelling classes, with no
  LLM. `route()` decides which rows are additives: a row with a code, or a row whose name the additive tables know
  (its Dutch or English name, a kind or part value, or its process and part read together: "gemodificeerd
  maïszetmeel" → the modified starches), when it stands under one of our additive functions, or under none and the
  name is in the EU lists and names no food or nutrient (`additives.csv` column `also_food`: karamel, vitamine C). A
  function word alone is a slot without members; a row with only remarks is a note. The build applies the same
  function.
- **Each distinct ingredient name** goes to a name judge (`prompts/match_name.txt`): which candidate is this food? The
  answer is exact (the row's `type`), broader (the class a minted class will sit under) or none. The name is judged
  without a percentage and without a bracket that repeats one of the row's remarks ("whey powder (milk)" → "whey
  powder"), with the row's describing facets.
- **Each facet value** goes to `tables/facet_values.csv` first (the reviewed vocabulary of the closed facets: the
  English term, its canonical term and a FoodOn/ChEBI/PATO class, exact or broader, covering 86–99% of the uses of
  part, state, process, quality and production), otherwise to a value judge (`prompts/match_value.txt`). One decision
  is made per value, whatever its number or spelling.
- **Candidates** come from `search.py`, a local search over the pinned FoodOn and 3-star ChEBI, ranked as OLS4 ranks:
  every query word must match, exact labels first; words stemmed (Porter) and in American spelling; within a tier,
  names with fewer and more generic extra words first. A label that is the query plus "food product" counts as exact
  (FoodOn gives "garlic" as a synonym of the bulb and the plant, not of "garlic food product"), and whole plants are
  not candidates for a name. A name gets FoodOn and ChEBI classes, a facet value classes in its facet's branch. Each
  candidate is shown with its label, synonyms, parents, definition and comment. An item without an exact class gets
  one requery round (`prompts/match_requery.txt`); the second answer replaces the first only when it is better.

### Stage 2: curation

`curate.py` applies the correction tables in `corrections/` to the LLM output.

- **Folded members** (`folded_members.csv`): the tag pass folded the first member of 235 compounds into the compound.
  The 93 that are ingredients are restored as rows with their class or code: the milk in "gezoete gecondenseerde MELK
  (MELK, suiker)", which otherwise reads as sugar alone, the salt in "gejodeerd zout (keukenzout, kaliumjodaat)". The
  rest stay details (allergen words, origins, the parent's own code, percentages).
- **Concepts** for the food rows (953 concepts): the most frequent English names (88% of the food rows), every
  protein ingredient and egg white, which share the Dutch word "eiwit", and names whose minted class duplicated or
  misread a FoodOn class. `concepts.csv` holds a concept's labels, its FoodOn/ChEBI class or the class a minted class
  goes under, and its facet values (`values.csv`). Three keys lead to a concept, the first that fits wins: `rows.csv`,
  a row whose meaning depends on the product (Dutch "paprika" is the vegetable in 1,504 rows; "eiwit" is egg white
  when the label marks the egg allergen or says free-range); `texts.csv`, a Dutch text and its parent's text, for
  texts the facets pass named in several ways ("zuursel" as souring agent and starter culture); `names.csv`, an
  English name. A decided row gets the concept's class and facets, and the build mints one class per concept.
- Typical decisions: zout → table salt, not ChEBI sodium chloride; melk → cow milk (EU: milk alone is cow's milk);
  ei → chicken egg food product, not the anatomical egg; function words (meelverbeteraar, vitaminen) → no class, a
  role is not a material; mistranslations read from the Dutch (rode bessen → red currant, taugé → bean sprout);
  FoodOn's class where one exists (gedroogde knoflook → garlic (dehydrated)).
- **Values** (`value_map.csv`), for food rows no concept decides: canonical values (UBERON milk → cow milk, ChEBI
  'fragrance' → food flavoring material, *Zea mays* subsp. *mays* → *Zea mays*).

### Stage 3: the build's rules

`build.py` makes no LLM calls and reads no meaning from text: it copies, looks up decisions and tables, and does
arithmetic.

- **Product**: `gs1:FoodBeverageTobaccoProduct` with `bfkg:ledaId`, `gs1:productName`, `gs1:ingredientStatement`, and
  the seven label values as `gs1:<x>PerNutrientBasis [ gs1:value ; gs1:unitCode ]` (energy in kcal), with
  `gs1:nutrientBasisQuantity` (100 g or 100 ml) and `gs1:preparationInformation` where LEDA gives them.
- **Ingredient tree**: the product has its top-level occurrences, each occurrence its sub-ingredients, with FoodOn's
  *has ingredient* (`FOODON:00002420`). Occurrences are `bfkg:IngredientOccurrence` or `bfkg:FunctionSlot`, at
  `product/<id>/i/<tree path>`, with `bfkg:declaredText`, `bfkg:position` among the sibling occurrences, a footnote
  marker, and the declared quantity (text, value, comparator: "ten minste 25%"). A row with several codes ("E202/E211")
  gets members `<path>-1`, `<path>-2`.
- **Types**: a food row gets the name judge's exact class, else a minted `class:` keyed on its decided facet values
  (kind and part count as one role; with neither, the name judge's broader class is part of the key), under the
  broader class the judge found, else under its kind, part or source value, else under FoodOn 'food material'. An
  additive gets the ChEBI class of its code's preferred name, else `enumber:<code>`, a group named on the label its
  group; a modified starch named with its plant gets a class minted under its additive class with the plant as
  source. A row with no class and no describing facet is `bfkg:unmatched`.
- **Facet values**: one decision per (facet, lemma) for all rows, the correction tables' first: exact → the class;
  broader → a minted `facet:<facet>-<lemma>` under it; none → a minted value on its own.
- **FoodOn patch**: a facet value goes on a FoodOn class only when every distinct name typed with it carries it, or
  the correction tables describe the class; ChEBI classes get none (a chemical is defined by its structure, not by the
  name it was matched from). FoodOn classes "X (qualifier)" that FoodOn does not put under X are put under it
  (`tables/foodon_subclass_patch.csv`, reviewed: cow milk (pasteurized) under cow milk).
- **Allergens**: allergen words become GS1 allergen codes at EU-14 level (word → FoodOn allergen class → GS1 code,
  `tables/gs1_codes.csv`). A mark on a row is `bfkg:allergenMark`; each product gets GS1's summary `gs1:hasAllergen [
  gs1:allergenType ; gs1:allergenLevelOfContainmentCode CONTAINS | MAY_CONTAIN ]`, the only place "may contain" is
  stated. A child that only names allergens ("bevat: selderij", "specerijen (SELDERIJ)") is a mark on its parent, not
  an occurrence; a row of only remarks is a `bfkg:note` on the product.
- **Functions** by the Dutch word first, then the English; a slot's members take its function. **Quality labels**
  (Beter Leven, Fairtrade, MSC, ...) are `bfkg:certification` with their GS1 code; production methods (organic,
  free-range) `bfkg:production`; origin and other remarks stay text.
- **Shares** (`bfkg:estimatedShareOfProduct`): a top-level % is the share; below a parent with a share s, the declared
  siblings decide the basis: relative (% × s) when they sum to 100 or one exceeds s, absolute when every child is
  declared and they sum to s, else the interval spanning both readings.
- **NEVO** (`nevo.py`): a NEVO food is written as a product is, its values one property per component
  (`nevocomp:PROT [ gs1:value ; gs1:unitCode ; dcterms:source ]`), its recipe as *has ingredient* occurrences with
  NEVO's relative amounts; commodity foods with an exact FoodOn class (`tables/nevo/foodon.csv`) are also typed with it.
- **Products named as a NEVO food** (`build.py`): a product whose name has the words of exactly one NEVO food's Dutch
  name, in any order, case and punctuation aside (`<`, `>`, `%`, `+` kept), is classified as that food:
  `bfkg:nevoFoodByName` ("Halfvolle melk": Melk halfvolle). Only names that say it outright; linking the other products
  to a generic food is a judgement (which pesto, which processing, raw or prepared) left to the user.
- **Writing**: the statements are made as RDF terms with [pyoxigraph](https://pyoxigraph.readthedocs.io/) and
  serialised by Oxigraph as N-Quads, one file per named graph; blank nodes are labelled by their graph and a counter,
  so a rerun writes the same files. `lookups.py` reads FoodOn, the GS1 Web Vocabulary and our vocabulary with the
  same library.

## Model

| Prefix | Namespace | What |
|---|---|---|
| `bfkg:` | `https://w3id.org/brandedfoodskg/vocab#` | our classes and properties ([ontology/brandedfoodskg.ttl](ontology/brandedfoodskg.ttl)) |
| `bfgraph:` | `…/graph/` | the named graphs |
| (base) | `…/product/` | products; occurrences as `<id>/i/<tree path>` |
| `class:` | `…/class/` | ingredient classes we mint, keyed on their facet values |
| `facet:` | `…/facet/` | facet values we mint (a process, a part) |
| `enumber:` | `…/enumber/` | E-numbers, additive groups and sub-specifications |
| `function:` | `…/function/` | technological functions of additives (Reg. 1333/2008 Annex I) |
| `nevo:` | `…/nevo/` | NEVO foods by NEVO code |
| `nevocomp:` | `…/nevo/component/` | NEVO components (nutrients), one property each |

Reused: FoodOn (*has ingredient*, food classes), ChEBI, NCBITaxon, RO, CDNO, the GS1 Web Vocabulary (product, label
nutrition, allergen and label codes), SKOS, QUDT, VoID, DCAT, PROV.

| Named graph | Contents |
|---|---|
| `declared` | what the label says: products with name, declaration and nutrition; occurrences with verbatim text, position, declared quantity, code |
| `interpreted` | our reading: one type per occurrence, functions, allergen marks, quality labels, notes, the NEVO food a product is named as |
| `extension` | classes and facet values we mint |
| `foodon-patch` | facets of the FoodOn classes used, and subclass links FoodOn lacks |
| `shares` | each occurrence's share of the product, computed from the declared percentages |
| `nevo` | NEVO 2025/9.0: foods, values with sources, recipes, components mapped to CDNO and ChEBI |
| `additives` | the additive tables: E-numbers, substances, permitted functions, groups |
| `gs1` | the GS1 terms used, with each allergen code's FoodOn class |
| `ontology` | the FoodOn, ChEBI, NCBITaxon and CDNO classes used, with all their ancestors |
| `vocabulary` | our vocabulary (the ontology file) |
| `meta` | the dataset (VoID, DCAT) with its licence, and how it was made (PROV: the inputs and scripts used) |

## Reference tables

The tables in `tables/` are curated reference data; the stages look them up.

- **Additives** (`tables/additives/`): every way an additive is written on a label (E-code, function word, group name,
  chemical name) resolved to one entity. Transcribed from Reg. (EC) 1333/2008 (consolidated 2026-08-18, EN and NL:
  Annex I functional classes, Annex II Part B codes and names, Part C groups), Reg. (EU) 1169/2011 Annex VII Part C
  (label category names) and the Wikipedia "E number" list (revision 1383436756). `functions.csv` (35 functions),
  `additives.csv` (535 codes and 83 sub-specifications: names, functions, source material, `also_food`),
  `groups.csv` (34: EU Part C groups, modified starches, code families such as E150), `ranges.csv` (Wikipedia's
  numeric ranges, for navigation only: the numbering is not a classification), `labels.csv` (373 more names),
  `substance_chebi.csv` (each English substance name linked to ChEBI 256 by exact name, or curated). A mention
  resolves to the most specific entity that carries it; a group name to the group, never a guessed member.
- **NEVO** (`tables/nevo/`): `components.csv` maps the 137 components to a CDNO concentration class, `exact` (67) or
  `broader` (67: CDNO has only a wider class; 3 have none), and to the ChEBI substance measured (90). Minerals are
  totals (CDNO's "dietary X", not the ion classes); isomer sums ("C18:1 cis") and weighted sums (retinol activity
  equivalents) are broader; n-3 and n-6 clusters are cis-only, so CDNO's omega classes are broader.
  `component_groups.csv` holds NEVO's component groups; `foodon.csv` NEVO's commodity foods with an exact FoodOn class
  (462), by exact label or synonym, or curated.
- `facet_values.csv` (the closed facets' vocabulary, above), `gs1_codes.csv` (EU-14 FoodOn allergen classes and
  quality labels to GS1 codes; the label nutrients to their NEVO components), and
  `foodon_subclass_patch.csv`.

## Queries

The competency questions (CQs), one query each (CQ4 and CQ5 have two), and two exports, in [queries/](queries/). Each CQ is a
template: its comment states the question, the example it runs with, and what to change to ask it for another.

```
uv run queries/query.py load                                         # data/release/ into an Oxigraph store
uv run queries/query.py queries/cq1_product_ingredients.rq out.csv   # any query to CSV
```

| File | Question | Example | Rows | Time |
|---|---|---|---|---|
| `cq1_product_ingredients.rq` | CQ1. What does product P declare, and what is each ingredient? | product 510364 | 29 occurrences | < 1 s |
| `cq2_products_from_source.rq` | CQ2. Which products contain, at any depth, an ingredient that is or comes from X, and do they declare it as an allergen? | milk | 35,184 products | 30 s |
| `cq3_min_share.rq` | CQ3. Which products contain at least N% of X? | 20% carrot | 880 occurrences | 10 s |
| `cq4_substance.rq` | CQ4. Which products contain substance S, however the label writes it? | lecithin | 5 classes | 7 s |
| `cq4_function.rq` | CQ4. Which products contain an additive with function F, however the label writes it? | emulsifier | 25 classes | 11 s |
| `cq5_label_vs_nevo.rq` | CQ5. How do the labels of products that are NEVO food F compare with NEVO's values? | green pesto (by name) | 6 nutrients, 44 products | 8 s |
| `cq5_by_ingredient.rq` | CQ5, for products made of F: their only top-level ingredient, or one of at least 95%, has a FoodOn class of F's | semi-skimmed milk | 6 nutrients, 135 products | 34 s |
| `occurrences.rq` | One row per ingredient occurrence of every product | | | 5 min |
| `products.rq` | One row per product: name, label nutrients, their basis and state | | | 4 min |

Times are for Oxigraph on a laptop. Queries see the union of the named graphs. An occurrence reaches its product
through *has ingredient* at any depth (`?product FOODON:00002420+ ?occ`); NEVO recipes use the same property, so
filter on `FILTER EXISTS { ?product a gs1:FoodBeverageTobaccoProduct }`, and match the occurrences before the path.

## Sources

- **LEDA**, the Dutch branded food database: Westenbrink S, van der Vossen-Wijmenga WP, Toxopeus IB, Milder IEJ, Ocké
  MC (2021). LEDA, the branded food database in the Netherlands: data challenges and opportunities. *Journal of Food
  Composition and Analysis*, 104044. https://doi.org/10.1016/j.jfca.2021.104044
- **NEVO**: NEVO online, version 2025/9.0. RIVM, Bilthoven. https://doi.org/10.21945/25A333E7-AC00-4201-8245-ACF3FC2A6BA5
- **FoodOn** (release 2026-09-20): Dooley DM, Griffiths EJ, Gosal GS, et al. (2018). FoodOn: a harmonized food
  ontology to increase global food traceability, quality control and data integration. *npj Science of Food* 2, 23.
  https://doi.org/10.1038/s41538-018-0032-6
- **ChEBI** (release 256): Arsalan M, et al. (2026). ChEBI: re-engineered for a sustainable future. *Nucleic Acids
  Research* 54(D1), D1768–D1778. https://doi.org/10.1093/nar/gkaf1271
- **CDNO** (release 2026-06-10): Andrés-Hernández L, et al. (2022). Establishing a common nutritional vocabulary – from
  food production to diet. *Frontiers in Nutrition* 9, 928837. https://doi.org/10.3389/fnut.2022.928837
- **NCBI Taxonomy**: Schoch CL, et al. (2020). NCBI Taxonomy: a comprehensive update on curation, resources and tools.
  *Database* 2020, baaa062. https://doi.org/10.1093/database/baaa062
- **RO**: Smith B, et al. (2005). Relations in biomedical ontologies. *Genome Biology* 6, R46.
  https://doi.org/10.1186/gb-2005-6-5-r46
- The other OBO ontologies whose classes appear as ancestors through FoodOn's imports (PATO, PO, UBERON, ENVO, BFO and
  others): Jackson R, et al. (2021). OBO Foundry in 2021: operationalizing open data principles to evaluate
  ontologies. *Database* 2021, baab069. https://doi.org/10.1093/database/baab069
- **GS1 Web Vocabulary** v1.16, GS1. https://ref.gs1.org/voc/
- **Gemma 4**: Google DeepMind, `google/gemma-4-31b-it`, https://huggingface.co/google/gemma-4-31b-it
- **EU legislation**: Regulation (EC) No 1333/2008 on food additives (consolidated 2026-08-18),
  http://data.europa.eu/eli/reg/2008/1333/oj; Regulation (EU) No 1169/2011 on the provision of food information to
  consumers (consolidated 2025-04-01), http://data.europa.eu/eli/reg/2011/1169/oj
- **Wikipedia**, "E number" (CC BY-SA 4.0), a source of the additive tables.


## AI Use

The coding agent used in this repo is an internal deployment of GPT 5.4 in Opencode v2.4.4.

## Licence

The code and the vocabulary are licensed under the European Union Public Licence v1.2 ([LICENSE](LICENSE)).

