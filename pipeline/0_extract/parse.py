# /// script
# requires-python = ">=3.10"
# dependencies = ["vllm", "pydantic"]
# ///
"""Parse each product's ingredient declaration into a rooted tree with an LLM.

    uv run pipeline/0_extract/parse.py          # data/source/leda.csv -> data/source/trees.jsonl

One call per product: its id, name and declaration in (model_input), a tree out: the product as the root, every
ingredient, sub-ingredient and remark as a node with its Dutch text span, an English name and its declared
percentage, in the order of the declaration. The rules and examples are in PARSE_PROMPT. Model: Gemma 4 31B
(pipeline/gemma.py), the output constrained to the JSON schema of ProductTree and then validated against it. A record
whose output does not validate keeps the raw output and parsed = null.

Output, one JSON line per product: product_id, product_name_nl, source (the declaration), raw_model_output, parsed
({product_id, root}, or null), finish_reason (length = cut off at MAX_OUTPUT_TOKENS), valid_json.
"""

import csv
import json
import os
import sys

from pydantic import BaseModel, Field, field_validator

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import gemma

PRODUCTS = os.path.join(ROOT, "data", "source", "leda.csv")
TREES = os.path.join(ROOT, "data", "source", "trees.jsonl")
MAX_OUTPUT_TOKENS = 20000


class ExtractedNode(BaseModel):
    raw_nl: str
    name_en: str
    declared_percent_text: str | None = None
    children: list["ExtractedNode"] = Field(default_factory=list)

    @field_validator("raw_nl", "name_en")
    @classmethod
    def non_empty_text(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("text fields must be non-empty")
        return value

    @field_validator("declared_percent_text")
    @classmethod
    def clean_percent(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


ExtractedNode.model_rebuild()


class ProductTree(BaseModel):
    product_id: int
    root: ExtractedNode


PARSE_PROMPT = """Convert Dutch ingredient text into one rooted JSON tree.

Return exactly:
{
  "product_id": int,
  "root": {
    "raw_nl": str,
    "name_en": str,
    "declared_percent_text": str | null,
    "children": [node, ...]
  }
}

Each node has:
- `raw_nl`: original Dutch span
- `name_en`: English label for that same span
- `declared_percent_text`: exact percentage text on that node, or null
- `children`: nested child nodes

Rules:
- Use the Dutch product name as the root `raw_nl`.
- Use an English rendering of the product name as the root `name_en`.
- Put all ingredients and product-level trailing text under `root.children`.
- Keep list order.
- Keep every percentage exactly where it was written.
- Put percentages in `declared_percent_text`, not in `name_en`.
- Use child nodes for bracketed, square-bracketed, and colon-led sublists when they are about the parent span.
- Split claim-like qualifiers into child nodes when they annotate an ingredient rather than define its physical form. Examples: `scharrelEI` -> parent `EI`, child `scharrel`; `vrije-uitloopeigeel` -> parent `eigeel`, child `vrije uitloop`; `varkensvlees Beter Leven 1 ster` -> parent `varkensvlees`, child `Beter Leven 1 ster`; `gekookte zalm MSC-gecertificeerd` -> parent `gekookte zalm`, child `MSC-gecertificeerd`.
- Keep process/form words on the ingredient node rather than splitting them off. Examples: `gerookte zalm`, `gepasteuriseerde melk`, `gistextract`, `citroensapconcentraat`, `soja-eiwitisolaat`.
- Keep role words if they are present in the source.
- Preserve structure rather than simplifying it.

Examples:

Input product: `Wrap Hummus Falafel`
Input declaration: `33% wrap rode biet (TARWEbloem, rode biet), 17% hummus (kikkererwten, SESAMpasta)`

Output shape:
- root.raw_nl = `Wrap Hummus Falafel`
- first child raw_nl = `33% wrap rode biet (TARWEbloem, rode biet)`
- first child name_en = `beetroot wrap`
- first child declared_percent_text = `33%`
- first child children = `TARWEbloem`, `rode biet`

Input declaration: `48% emmertarwebloem, 6,9% desem (emmertarwe, tarwe)`

Correct nodes:
- `raw_nl: "48% emmertarwebloem"`, `name_en: "emmer wheat flour"`, `declared_percent_text: "48%"`
- `raw_nl: "6,9% desem (emmertarwe, tarwe)"`, `name_en: "sourdough"`, `declared_percent_text: "6,9%"`
- children: `emmertarwe`, `tarwe`

Input declaration: `emulgatoren (E471, lecithines)`

Correct node:
- parent `raw_nl: "emulgatoren (E471, lecithines)"`, `name_en: "emulsifiers"`
- children: `E471`, `lecithines`

Input declaration: `Kan pitten bevatten.`

Correct node:
- attach as a child of the product root

Output JSON only.
"""


def model_input(product_id, product_name_nl, ingredient_text):
    return json.dumps(
        {"product_id": product_id, "product_name_nl": product_name_nl, "ingredient_declaration_nl": ingredient_text},
        ensure_ascii=False,
    )


def main():
    products = list(csv.DictReader(open(PRODUCTS, encoding="utf-8", newline="")))
    inputs = [
        model_input(int(p["PDT_ID_PRODUCTNIVEAU"]), p["PRODNAAM_DERIVED"], p["INGREDIENTTEKST_TRIMMED"])
        for p in products
    ]
    outputs = gemma.chat(PARSE_PROMPT, inputs, schema=ProductTree.model_json_schema(), max_tokens=MAX_OUTPUT_TOKENS)
    with open(TREES, "w", encoding="utf-8") as f:
        for p, (text, finish) in zip(products, outputs):
            try:
                parsed = ProductTree.model_validate_json(text).model_dump()
            except ValueError:
                parsed = None
            f.write(
                json.dumps(
                    {
                        "product_id": int(p["PDT_ID_PRODUCTNIVEAU"]),
                        "product_name_nl": p["PRODNAAM_DERIVED"],
                        "source": p["INGREDIENTTEKST_TRIMMED"],
                        "raw_model_output": text,
                        "parsed": parsed,
                        "finish_reason": finish,
                        "valid_json": parsed is not None,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


if __name__ == "__main__":
    main()
