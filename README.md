The paper and resource based on this repository have been submitted to the Resource Track of ESWC2027. The code and resource will likely change following peer-review.

Notes:
- the Readme can be shortened once the paper is written, and refer to the paper for more detail on implementation
- todos: zenodo, w3id and github set to public
- citation file 


# BrandedFoodsKG

BrandedFoodsKG contains the ingredients and label nutrition information of a sample of Dutch branded food products from [LEDA](https://www.voedingscentrum.nl/professionals/productaanbod-en-levensmiddelendatabank/what-is-the-leda-branded-food-database-.aspx), together with generic foods, nutrient values and recipes from the Dutch food composition table [NEVO](https://www.rivm.nl/en/dutch-food-composition-database).

| Contents | Number |
|---|---:|
| Branded products | 106,212 |
| Ingredient occurrences | 1,568,464 |
| Function headings in ingredient lists | 160,957 |
| NEVO generic foods (2025/9.0) | 2,328 |
| NEVO nutrient values | 260,400 |
| Graph statements (N-Quads) | 15,353,740, in 11 named graphs |

## Get the data

The data can be downloaded from [Zenodo](example.com)

| File | Contains |
|---|---|
| `data/source/leda.csv` | The raw LEDA extract: product IDs, names, ingredient declarations and seven label nutrients |
| `data/release/brandedfoodskg.nq.gz` | The complete knowledge graph as compressed N-Quads |
| `data/release/brandedfoodskg.ttl` | The vocabulary. |

These are the paths expected by the scripts. If the downloaded files are supplied together in one folder, put `leda.csv` in `data/source/` and the two `brandedfoodskg` files in `data/release/` before running them.

The vocabulary is also available in [ontology/brandedfoodskg.ttl](ontology/brandedfoodskg.ttl). Identifiers start with `https://w3id.org/brandedfoodskg/`; registration of this address is pending.

### How you can use the Knowledge Graph

In [queries/](queries/) there are five competency questions, and two queries for exporting data:

| Query | Question | Example used|
|---|---|---|
| [cq1_product_ingredients.rq](queries/cq1_product_ingredients.rq) | What does a product declare, and how was each ingredient classified? | Product 510364 |
| [cq2_products_from_source.rq](queries/cq2_products_from_source.rq) | Which products contain an ingredient that is, or comes from, a given food, and is it marked as an allergen? | Milk |
| [cq3_min_share.rq](queries/cq3_min_share.rq) | Which products contain at least a given percentage of an ingredient? | At least 20% carrot |
| [cq4_substance.rq](queries/cq4_substance.rq) | Which products contain an additive substance, whether written as a name or an E-number? | Lecithin |
| [cq4_function.rq](queries/cq4_function.rq) | Which products contain an additive serving a given function? | Emulsifier |
| [cq5_label_vs_nevo.rq](queries/cq5_label_vs_nevo.rq) | How do product label nutrients compare with a NEVO food's values, for products linked by name? | Green pesto |
| [cq5_by_ingredient.rq](queries/cq5_by_ingredient.rq) | How do label nutrients compare with NEVO for products selected by their main ingredient? | Semi-skimmed milk |
| [occurrences.rq](queries/occurrences.rq) | Export ingredient occurrences and function headings, with their position, text and interpretation. | All products |
| [products.rq](queries/products.rq) | Export one row per product, with its name, label nutrition, nutrient basis and preparation state. | All products |

The results of the 'occurrences' and 'products' queries can be merged to get structured information about products and their ingredients in tabular format. 

### Run a query or export CSV

Install [uv](https://docs.astral.sh/uv/), then run

```bash
# Load the release into a local Oxigraph database (about 5 GB on disk).
uv run queries/query.py load

# Run a query and save its results as CSV.
uv run queries/query.py queries/cq1_product_ingredients.rq out.csv

# Export the products as a flat table.
uv run queries/query.py queries/products.rq products.csv
```

Queries run over all named graphs together unless they explicitly select one graph. The N-Quads file can also be loaded into another RDF database. 

### Caveats

- Ingredient parsing was done with an automated pipeline including LLMs, and some hand-corrections were applied, but errors remain.
- Allergen information records what the label states explicitly without reasoning about the ingredients.
- Parsed ingredient percentages are available for 62,847 products (59.2%), but only around 8% ingredient occurrences. Queries about amounts of ingrediesnt 

## Description of the pipeline

Running the pipeline is not necessary to use the KG. This section explains the main steps and where to find detail in the code.

### Pipeline overview

```text
Private LEDA export
    │ Stage 0: select rows and columns from full dataset, parse ingredient lists into json with LLM (sample, extract, parse)
    ▼
data/source/leda.csv + data/source/trees.jsonl
    │ Stage 1: facet ingredients with LLM (facets.py) and map to ontologies (match.py)
    ▼
data/interpreted/faceted.jsonl + matched.json
    │ Stage 2: apply bulk corrections of pipeline errors using pre-built tables
    ▼
data/curated/faceted.jsonl + matched.json
    │ Stage 3: take raw and curated data, and NEVO and write RDF 
    ▼
data/kg/  (one N-Quads file per graph, plus build records)
    │ Stage 4: combine and build knowledge graph
    ▼
data/release/brandedfoodskg.nq.gz + brandedfoodskg.ttl
```

Stages 0 and 1 use Gemma 4 31B and require a GPU (or API key). The model configuration is in [pipeline/gemma.py](pipeline/gemma.py): `google/gemma-4-31b-it`, run with vLLM, FP8 quantisation, temperature 0 and JSON-constrained output.

# Detailed description of the pipeline
## Stage 0: extract products and parse declarations

`sample.py` selects products from a private LEDA export. `extract.py` writes the selected products and the columns used here to `data/source/leda.csv` (which is on Zenodo). `parse.py` then asks an LLM to turn each declaration into a rooted tree of text spans. The LLM prompt is in parse.py.

The published LEDA extract has 13 columns. 

| Columns | Meaning |
|---|---|
| `PDT_ID_PRODUCTNIVEAU` | Product ID |
| `CPV_ID` | Label-version ID |
| `PRODNAAM_DERIVED` | Product name |
| `INGREDIENTTEKST_TRIMMED` | Original ingredient declaration |
| `ENERGIEWAARDEINKCAL_KCAL` | Energy in kcal |
| `VETTOTAAL_G` | Fat in grams |
| `VETZURENVERZADIGD_G` | Saturated fat in grams |
| `KOOLHYDRATEN_G` | Carbohydrates in grams |
| `MONOENDISACCHARIDEN_G` | Sugars in grams |git a
| `EIWITTOTAAL_G` | Protein in grams |
| `ZOUT_G` | Salt in grams |
| `VOEDINGSWAARDE_PER` | Per 100 g, per 100 ml, unknown (`onbekend`), or empty |
| `CPV_BEREID_ONBEREID` | Unprepared (`OBR`), prepared (`BER`), unknown (`ONB`), or empty |

The first 11 columns are filled for all 106,212 products. The basis field has 27,129 entries for per 100 g, 3,675 for per 100 ml, 67 marked unknown, and 75,341 empty. Preparation state has 29,487 unprepared, 929 prepared, 455 unknown, and 75,341 empty.

## Stage 1: describe ingredients and find matching categories

### Interpreting the split raw text

`facets.py` first looks at each node in the tree to seperate ingredients from other information (detail), so that things like allergen or fairtrade statements aren't treatd as ingredients in themselves. 

The model then describes each ingredient with Dutch words and English terms. The facets, modelled loosely after FoodEx2, are:

| Facet | Describes | Examples |
|---|---|---|
| `source` | What the ingredient comes from | Soy, apple, pig, milk |
| `part` | A part or fraction of that source | Oil, flour, protein, whey |
| `state` | Its physical form | Powder, flakes, puree |
| `process` | How it was processed | Dried, roasted, hydrolysed |
| `quality` | A stated quality | Skimmed, full-fat, gluten-free |
| `production` | Production method or label | Organic, free-range, Fairtrade |
| `kind` | Its kind where source and part do not describe it | Cheese |
| Other fields | Function, E-number, allergen, origin or remark | Emulsifier, E322, may contain milk |

### Matching ingredients

`match.py` aims to link the faceted ingredients to Ontology classes. Part of the work is done through lookup tables, and the rest is LLM calls:
1. Deterministic
- Additives are recognised by name or e number, linked to CHEBI classes, their function and groups under EU regulations through the lookup tables in '/tables/additives/'
- Allergens are detected and mapped to FoodOn allergen classes
- Some very common facet values go through a lookup table too to reduce LLM use
2. LLM - matching workflow
- First a local search retrieves FoodOn and ChEBI classes
- An LLM selects an Exact, Broader or None match
- If broader or none, it can propose alternative search terms, and try again with the results

The prompts for this stage are in `pipeline/1_interpret/prompts/` :

| File | Task |
|---|---|
| `tag.txt` | Separate ingredients from details. |
| `facets.txt` | Give ingredient names and characteristics. |
| `match_name.txt` | Choose a category for an ingredient. |
| `match_value.txt` | Choose a category for a characteristic value. |
| `match_requery.txt` | Suggest another search when the candidates do not fit. |

### Lookup tables 

These tables describe additive codes and names, common characteristic terms, standard codes and NEVO mappings. 

#### Additives (`tables/additives/`)

| File | Rows | Purpose |
|---|---:|---|
| `additives.csv` | 618 | E-numbers and sub-specifications, Dutch/English names, permitted functions, source material and ambiguous food/nutrient names. |
| `functions.csv` | 35 | Function names such as emulsifier and preservative, including Dutch label words. Vitamin and mineral entries are not treated as additive functions. |
| `groups.csv` | 34 | Groups such as phosphates, modified starches and bare code families such as E150. A group is used without guessing its member. |
| `labels.csv` | 373 | Additional names, abbreviations, former names and narrower labels for additives, groups and functions. Related labels do not decide additive-name matches. |
| `substance_chebi_mappings.csv` | 273 | Links substance names and their E-numbers to ChEBI classes. |
| `ranges.csv` | 62 | Numeric ranges for browsing E-numbers. These are not superclass relationships. |

`match.py` uses the names and codes to identify additives. `build.py` uses them to classify ingredient occurrences. `lookups.py` writes the reference data into the `additives` graph; only it reads `ranges.csv`.

The tables were transcribed from Regulation (EC) 1333/2008 (consolidated 2026-08-18, English and Dutch), Regulation (EU) 1169/2011 Annex VII Part C, Regulation (EC) 1925/2006, and Wikipedia's “E number” list (revision 1383436756). The `sources` columns record their origins. There are 535 codes and 83 sub-specifications; some Wikipedia entries are outside the current EU list. 

## Stage 2: Curation

The model sometimes gives the same ingredient different names, chooses the wrong category, or treats an ingredient as a detail. The six CSV files in `corrections/` record reviewed decisions.

| File | Why  | What it does | Shape: one row contains |
|---|---|---|---|
| [ingredients_missing_from_parsed_lists.csv](corrections/ingredients_missing_from_parsed_lists.csv) | Some ingredients were incorrectly treated as details and omitted. | Restores a missing food or additive row when its parent exists and its own path is absent. | Product ID, tree path, original text, optional percentage, English name, and food class or additive code. |
| [reviewed_ingredient_meanings.csv](corrections/reviewed_ingredient_meanings.csv) | LLM-chosen names and classifications can be inconsistent or wrong. | Defines reviewed meanings and their characteristics together, for frequent names and targeted cases. | One meaning–characteristic pair: `meaning_id`, repeated Dutch/English labels and meaning class (`type` or `broader`), then the characteristic's `facet`, `term`, optional `class`, and `match`. |
| [ingredient_meanings_by_product_and_position.csv](corrections/ingredient_meanings_by_product_and_position.csv) | Some decisions depend on a particular product and ingredient position. | Assigns a reviewed meaning to that ingredient, with an exact text check. | `product_id`, tree `path`, verbatim `input_text_nl`, and `meaning_id`. |
| [ingredient_meanings_by_dutch_text_and_parent.csv](corrections/ingredient_meanings_by_dutch_text_and_parent.csv) | Recurring Dutch phrases can have different meanings under different parent ingredients. | Assigns a reviewed meaning using the ingredient text and its parent. | Normalised `input_text_nl`, `input_parent_text_nl` (`*` for any parent; empty for top level), and `meaning_id`. |
| [ingredient_meanings_by_english_name.csv](corrections/ingredient_meanings_by_english_name.csv) | Frequent model-produced names and variants need consistent treatment. | Assigns a reviewed meaning to all food rows with the listed English name. | Lower-case model-produced `input_name_en` and `meaning_id`. |
| [ontology_class_replacements_for_remaining_ingredients.csv](corrections/ontology_class_replacements_for_remaining_ingredients.csv) | Some recurring wrong class choices remain outside the reviewed meanings. | Replaces selected class IDs only in food rows with no assigned reviewed meaning. | Fields to change (`where`, separated by `\|`), old class (`from`), replacement class (`to`), and replacement `term`. |

The order of operations is:

```text
Restore missing ingredients
    ↓
Assign a reviewed meaning: product/position → Dutch text/parent → English name
    ↓
Use that meaning's labels, class decision and characteristic definitions
    ↓
For food rows with no assigned meaning: apply class replacements
```

### Stage 3: build the graph

`build.py`, `nevo.py` and `lookups.py` make no model calls. They apply the recorded decisions, reference lookups, fixed text-processing rules and percentage calculations.

- **Products and label nutrition:** Products use GS1's `FoodBeverageTobaccoProduct` class, product name and ingredient statement. Each nutrient value has a number and unit; basis and preparation state are written only where supplied.
- **Ingredient structure:** FoodOn's *has ingredient* relationship (`FOODON:00002420`) connects a product to its ingredients and an ingredient to its sub-ingredients. Occurrences keep the original text, sibling order, footnote markers and declared quantities. Several codes on one row, such as E202/E211, become separate members.
- **Ingredient classes:** An exact reviewed or model match uses the existing class. Otherwise the build creates a class from the decided characteristics, under the broader matched class, or an appropriate kind, part, source or food-material class. Reviewed meanings share a class by meaning ID. Rows with no class or describing characteristics are marked `bfkg:unmatched`.
- **Characteristic classes:** Exact matches use existing classes; broader matches create project classes below them; unmatched values receive project classes of their own. For each characteristic term, reviewed decisions take precedence over model decisions.
- **Additives:** An occurrence uses the ChEBI class of its code's preferred substance name where available, otherwise its E-number class. A group name stays a group. Modified starches are the additive case where a named plant source is kept in a more specific class.
- **FoodOn additions:** A characteristic is attached to a used FoodOn class when all distinct ingredient names assigned to it agree, or reviewed meanings describe it. These additions and the reviewed parent links are kept in `foodon-patch`, not written into the source ontology. ChEBI classes do not receive these descriptive additions.
- **Allergens and notes:** Ingredient allergen marks and product-level `CONTAINS`/`MAY_CONTAIN` summaries use GS1 codes. Allergen-only details are not extra ingredient occurrences. Other label statements remain notes.
- **Functions and production:** Additives inherit the function stated above them where appropriate. Certification labels such as Fairtrade are separated from production methods such as organic. Origin and other remarks remain text.
- **Percentages:** A top-level percentage is a product share. For nested percentages, a relative reading is used when siblings sum to 100 or a child exceeds the parent share; an absolute reading is used when all children are declared and sum to the parent share. Otherwise the graph stores bounds spanning both readings. The original percentage is always kept separately.
- **NEVO:** The 2,328 foods in NEVO 2025/9.0 have nutrient values with units and sources, and 695 have recipes with relative ingredient amounts. Three additional food identifiers preserve references to recipe ingredients removed from that NEVO release; they have names and codes but no nutrient values. Each component has its own property, such as `nevocomp:PROT`.
- **Product/NEVO links:** A product is linked by name only when its Dutch name has the same words as exactly one NEVO food name, ignoring order, case and most punctuation. The ingredient-based CQ5 instead requires a sole top-level ingredient or one of at least 95%, with a FoodOn class unique to the selected NEVO food among NEVO foods. Being made of that food does not necessarily make the product that food.

The scripts use [pyoxigraph](https://pyoxigraph.readthedocs.io/) 0.5.13 to write RDF terms as N-Quads. `used.tsv`, `used_nevo.tsv` and `manifest.json` record used terms and build inputs for the reference and metadata graphs.

### NEVO (`tables/nevo/`)

| File | Rows | Purpose |
|---|---:|---|
| `component_ontology_mappings.csv` | 137 | Map NEVO component codes, such as `PROT`, to what their values measure: CDNO concentration classes and ChEBI/CDNO substances. |
| `component_groups.csv` | 25 | Name NEVO component groups and identify groups that break a total into parts. |
| `food_foodon_mappings.csv` | 462 | Assign exact FoodOn classes to selected NEVO foods; some foods have more than one class. |

`nevo.py` reads all three. Of the component mappings, 67 are exact, 67 use a broader CDNO class and three have no CDNO class. Ninety components have a substance mapping. Mineral totals, isomer sums and weighted sums are not treated as individual ions or molecules. NEVO's cis-only n-3/n-6 clusters have broader mappings to CDNO omega classes.

The component-group table records, for example, that plant and animal protein are parts of total protein. It does not make their values interchangeable or tell a query to add them to the total. FoodOn mappings provide the shared food categories used by the ingredient-based NEVO comparison query.

#### Other mappings (`tables/`)

| File | Rows | Purpose |
|---|---:|---|
| `facet_term_mappings.csv` | 201 | Map model-produced characteristic terms to canonical terms and classes, such as “fiber” → “fibre”. Used by matching and the build. |
| `gs1_term_mappings.csv` | 28 | Map 14 allergen classes and eight certification labels to GS1 codes, and six NEVO components to GS1 label nutrient properties. |
| `foodon_subclass_patch.csv` | 218 | Reviewed parent-class links missing from FoodOn, such as pasteurised cow milk under cow milk. Used when the child class occurs in the graph. |

**The characteristic mappings serve different purposes:** `tables/facet_term_mappings.csv` interprets terms produced by the model; `corrections/reviewed_ingredient_meanings.csv` directly records the characteristics chosen for reviewed meanings. A characteristic with no suitable existing class can receive a new project class.

### Stage 4: package the release

`release.py` combines the per-graph `.nq` files into `brandedfoodskg.nq.gz` and copies the vocabulary beside it. It replaces the output release folder. Graph-specific blank-node labels and a fixed gzip timestamp make repeat packaging of identical graph files reproducible. Renaming input files changes their recorded paths in build metadata, so a rebuild after these renames will differ from an earlier release in that metadata.

### Graph organisation and identifiers

A **named graph** is a separately identified group of statements. This separation lets users distinguish original declarations, interpretations and reference data, or query only selected groups.

| Named graph | Contains |
|---|---|
| `declared` | Products, original ingredient text, label nutrients, occurrence positions, declared quantities and codes |
| `interpreted` | Ingredient classifications, functions, allergens, certification labels, notes and product/NEVO name links |
| `shares` | Product shares calculated from declared ingredient percentages |
| `extension` | New ingredient and characteristic classes created by this project |
| `foodon-patch` | Characteristics and additional parent links for used FoodOn classes |
| `nevo` | NEVO foods, nutrient values and sources, recipes, components and mappings |
| `additives` | E-numbers, substance links, functions, groups, labels and browsing ranges |
| `gs1` | Used GS1 terms, allergen mappings and label-nutrient/NEVO mappings |
| `ontology` | Used external ontology classes and their ancestors |
| `vocabulary` | This project's own vocabulary |
| `meta` | Dataset description, licence information and build provenance |

All project namespaces below start with `https://w3id.org/brandedfoodskg/`:

| Prefix or path | Identifies |
|---|---|
| `bfkg:` → `vocab#` | Project classes and properties, defined in `ontology/brandedfoodskg.ttl` |
| `bfgraph:` → `graph/` | Named graphs |
| `product/<id>` | A LEDA product; its ingredient occurrences use `product/<id>/i/<tree path>` |
| `class:` → `class/` | Project-created ingredient classes |
| `facet:` → `facet/` | Project-created characteristic classes |
| `enumber:` → `enumber/` | E-numbers, additive groups and sub-specifications |
| `function:` → `function/` | Technological function classes |
| `nevo:` → `nevo/` | NEVO foods by code |
| `nevocomp:` → `nevo/component/` | NEVO component properties |

The vocabulary reuses FoodOn, ChEBI, NCBITaxon, RO, CDNO, GS1, SKOS and QUDT terms where applicable. Dataset description and provenance use VoID, DCAT and PROV. The project vocabulary defines the remaining terms, with labels and explanations; `lookups.py` embeds it in the graph and `release.py` copies it into the archive.

For custom queries, ingredient paths can have any depth: `?product FOODON:00002420+ ?occ`. NEVO recipes use the same relationship, so restrict branded-product queries to `gs1:FoodBeverageTobaccoProduct`. The provided queries combine named graphs by default; use `GRAPH bfgraph:declared { ... }`, for example, to restrict a pattern to label declarations.

### Inputs needed to rebuild

| Path | Used by | Availability |
|---|---|---|
| `data/source/leda.csv` | Parse and build | Planned release archive |
| `data/source/trees.jsonl` | Ingredient interpretation | Available on request, or generated by `parse.py` |
| `data/interpreted/faceted.jsonl` | Curation | Original model descriptions; available on request, or generated by `facets.py` |
| `data/interpreted/matched.json` | Curation | Original matching decisions; available on request, or generated by `match.py` |
| `data/source/ontologies/foodon.owl` | FoodOn indexing and reference graph build | [FoodOn release 2026-09-20](http://purl.obolibrary.org/obo/foodon/releases/2026-09-20/foodon.owl) |
| `data/source/ontologies/chebi_release256_2026-10-06.obo.gz` | Search and reference graph build | ChEBI release 256, from its release archive |
| `data/source/ontologies/gs1Voc.ttl` | GS1 reference graph build | [GS1 Web Vocabulary](https://ref.gs1.org/voc/), v1.16 |
| `data/source/nevo/NEVO2025_v9.0/` | NEVO build and product-name links | NEVO-online 2025/9.0; [request the dataset from RIVM](https://www.rivm.nl/en/dutch-food-composition-database/use-of-nevo-online/request-dataset) |

NEVO's input folder contains its food table, nutrient details, component list and recipes. CDNO classes are read through FoodOn; there is no separate CDNO input file.

Once the required inputs are in place:

```bash
# Rebuild from the original model output: stages 2 and 3.
uv run pipeline/run_all.py

# Or rerun from the LEDA extract: parsing, interpretation, curation and build.
# This requires a GPU and all third-party inputs listed above.
uv run pipeline/run_all.py --from parse

# Package the built graphs. This replaces data/release/.
uv run pipeline/4_release/release.py

# Build graphs for selected products into a separate folder.
uv run pipeline/run_all.py 297427 510364 --from build --out data/kg_test
```
| Folder | Purpose |
|---|---|
| `pipeline/0_extract/` | Select products, write the LEDA extract and parse declarations into ingredient trees. |
| `pipeline/1_interpret/` | Describe the ingredients and match them to ontology classes. |
| `pipeline/2_curate/` | Apply reviewed corrections without editing the original model output. |
| `pipeline/3_build/` | Write products, ingredients, reference data and dataset metadata as RDF graphs. |
| `pipeline/4_release/` | Package the graphs and vocabulary for release. |
| `corrections/` | Reviewed ingredient meanings, rules assigning ingredients to them, and repairs to model output. |
| `tables/` | Reference mappings for additives, ingredient characteristics, GS1 codes and NEVO. |
| `ontology/` | Definitions of this project's own classes and properties. |
| `queries/` | The example SPARQL queries, CSV exports and query runner. |

## Python environment

The scripts require Python 3.10 or newer. To set up the Conda environment with Python 3.12:

```
mamba create -n branded_foods_kg python=3.12 pip
conda activate branded_foods_kg
python -m pip install -r requirements.txt
python -m pip check
```

For an existing environment, use `mamba install -n branded_foods_kg python=3.12 pip` instead of `mamba create`.
The equivalent `conda create` and `conda install` commands also work.
The requirements include vLLM and its PyTorch/GPU dependencies for the LLM stages; running these stages also
requires compatible GPU hardware and drivers, and access to the configured model. Installation does not download
the model weights or the source datasets.

The script-level dependency declarations remain available for `uv run`: those commands manage their own script
environments rather than using the Conda packages. To use the installed Conda dependencies directly, invoke
individual scripts with `python`; `pipeline/run_all.py` still launches its stages through `uv run`.

## Development checks

The Python scripts are formatted and linted with Ruff, included in `requirements.txt`. In the active environment, run:

```
ruff check pipeline queries
ruff format --check pipeline queries
```

To apply formatting, run `ruff format pipeline queries`. The Ruff configuration is in `ruff.toml`.

## Sources

- **LEDA:** Westenbrink S, van der Vossen-Wijmenga WP, Toxopeus IB, Milder IEJ, Ocké MC (2021). LEDA, the branded food database in the Netherlands: data challenges and opportunities. *Journal of Food Composition and Analysis*, 104044. https://doi.org/10.1016/j.jfca.2021.104044
- **NEVO:** NEVO online, version 2025/9.0. RIVM, Bilthoven. https://doi.org/10.21945/25A333E7-AC00-4201-8245-ACF3FC2A6BA5
- **FoodOn** (release 2026-09-20): Dooley DM, Griffiths EJ, Gosal GS, et al. (2018). FoodOn: a harmonized food ontology to increase global food traceability, quality control and data integration. *npj Science of Food* 2, 23. https://doi.org/10.1038/s41538-018-0032-6
- **ChEBI** (release 256): Arsalan M, et al. (2026). ChEBI: re-engineered for a sustainable future. *Nucleic Acids Research* 54(D1), D1768–D1778. https://doi.org/10.1093/nar/gkaf1271
- **CDNO** (release 2026-06-10): Andrés-Hernández L, et al. (2022). Establishing a common nutritional vocabulary – from food production to diet. *Frontiers in Nutrition* 9, 928837. https://doi.org/10.3389/fnut.2022.928837
- **NCBI Taxonomy:** Schoch CL, et al. (2020). NCBI Taxonomy: a comprehensive update on curation, resources and tools. *Database* 2020, baaa062. https://doi.org/10.1093/database/baaa062
- **RO:** Smith B, et al. (2005). Relations in biomedical ontologies. *Genome Biology* 6, R46. https://doi.org/10.1186/gb-2005-6-5-r46
- **Other imported OBO ontologies** (including PATO, PO, UBERON, ENVO and BFO): Jackson R, et al. (2021). OBO Foundry in 2021: operationalizing open data principles to evaluate. *Database* 2021, baab069. https://doi.org/10.1093/database/baab069
- **GS1 Web Vocabulary:** v1.16, GS1. https://ref.gs1.org/voc/
- **Gemma 4:** Google DeepMind, `google/gemma-4-31b-it`. https://huggingface.co/google/gemma-4-31b-it
- **EU additive legislation:** Regulation (EC) No 1333/2008, consolidated 2026-08-18. http://data.europa.eu/eli/reg/2008/1333/oj
- **EU food information legislation:** Regulation (EU) No 1169/2011. http://data.europa.eu/eli/reg/2011/1169/oj
- **EU vitamin and mineral legislation:** Regulation (EC) No 1925/2006. http://data.europa.eu/eli/reg/2006/1925/oj
- **Wikipedia:** “E number”, revision 1383436756 (CC BY-SA 4.0), a source of the additive tables.

## Licence

The code and project vocabulary are licensed under the European Union Public Licence v1.2 ([LICENSE](LICENSE)). Included third-party data retains its own terms; the dataset's `meta` graph records this distinction. NEVO-online 2025/9.0 may be used only unchanged, with its source and version stated, and free of charge. External ontology and GS1 terms retain their source licences.

## AI use

Gemma 4 31B is used to parse and interpret ingredient declarations in stages 0 and 1, as described above. The prompts and model configuration are included in the repository.

The coding agent used is an internal deployment of GPT 6.1 Sol/Luna in OpenCode v2.4.4. 

## Before publication

- Add author information and the dataset citation once finalised.
- Complete internal review and manual evaluation.
- Register the w3id address.
- Create the Zenodo record and add its download link here.
