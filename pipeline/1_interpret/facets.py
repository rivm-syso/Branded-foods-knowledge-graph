# /// script
# requires-python = ">=3.10"
# dependencies = ["vllm"]
# ///
"""From the parsed ingredient trees (data/source/trees.jsonl, pipeline/0_extract/parse.py) to faceted ingredient
rows, with two LLM passes.

    uv run pipeline/1_interpret/facets.py [<product_id> ...]          # all products of trees.jsonl by default

1. tag     For every item with parts under it: is each part an ingredient of its own, or a detail of the item?
           One LLM call per distinct item (prompts/tag.txt).
2. facets  For every ingredient (and the product): its own words, its details, and what it is listed under,
           arranged into facets with English terms. One LLM call per distinct input (prompts/facets.txt).
3. output  Ingredients become rows with their facets; details disappear into their parent's facets.
           Written to data/interpreted/faceted.jsonl.

Model: Gemma 4 31B (pipeline/gemma.py).
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
import gemma
TREES = os.path.join(ROOT, "data", "source", "trees.jsonl")
FACETS = ["source", "part", "state", "process", "quality", "production", "origin", "kind", "function", "code",
          "allergen", "may_contain", "other"]


def run(step, texts):
    """One LLM call per distinct text, with the step's prompt; returns {text: its JSON answer, {} if it is none}."""
    prompt = open(os.path.join(HERE, "prompts", f"{step}.txt"), encoding="utf-8").read()
    texts = list(dict.fromkeys(texts))
    answers = {}
    for t, (out, _) in zip(texts, gemma.chat(prompt, texts)):
        try:
            answers[t] = json.loads(out)
        except json.JSONDecodeError:                  # cut off at the token limit
            answers[t] = {}
    return answers


# ---------------------------------------------------------------- trees

def load(pids):
    """The trees of the given products, or of all; a product whose parse failed (parsed = null) has none."""
    trees = {}
    for line in open(TREES, encoding="utf-8"):
        if not pids or re.match(r'\{"product_id": (\d+)', line).group(1) in pids:
            r = json.loads(line)
            if r["parsed"]:
                trees[str(r["product_id"])] = r["parsed"]["root"]
    return trees


def own_words(node):
    """The node's text without the text of its parts."""
    text = node["raw_nl"]
    for c in reversed(node["children"]):            # parts are written after the item's own words
        i = text.rfind(c["raw_nl"])
        if i >= 0:
            text = text[:i] + text[i + len(c["raw_nl"]):]
    while re.search(r"[(\[][\s,;:]*[)\]]", text):
        text = re.sub(r"[(\[][\s,;:]*[)\]]", "", text)
    return re.sub(r"\s+", " ", text).strip(" ,;:")


def nodes(root, path=""):
    """(path, node, parent) for every node, depth first; the product root has path ''."""
    yield path, root, None
    for i, c in enumerate(root["children"], 1):
        p = f"{path}.{i}" if path else str(i)
        for q, n, par in nodes(c, p):
            yield q, n, par if par is not None else root


# ---------------------------------------------------------------- step 1: tag

def tag_input(node, is_root):
    item = "the whole product" if is_root else f'"{node["raw_nl"]}" ({node.get("name_en")})'
    parts = "\n".join(f'{i}. "{c["raw_nl"]}" ({c.get("name_en")})' for i, c in enumerate(node["children"], 1))
    return f"Item: {item}\nParts:\n{parts}"


def tag_all(trees):
    """Tags the parts of the product and of every ingredient, level by level (a part of a detail is not
    tagged: it belongs to the detail)."""
    result = {pid: {"": "product"} for pid in trees}
    level = 0
    while True:
        inputs, where = {}, {}
        for pid, root in trees.items():
            for path, n, _ in nodes(root):
                if path.count(".") + (1 if path else 0) == level and n["children"] and result[pid].get(path) in ("product", "ingredient"):
                    text = tag_input(n, path == "")
                    inputs[text] = None
                    where[(pid, path)] = (text, len(n["children"]))
        if not inputs:
            return result
        answers = run("tag", inputs)
        for (pid, path), (text, n_parts) in where.items():
            tags = answers[text].get("tags", [])
            if len(tags) != n_parts:
                tags = ["unclear"] * n_parts
            for i, t in enumerate(tags, 1):
                result[pid][f"{path}.{i}" if path else str(i)] = t if t in ("ingredient", "detail") else "unclear"
        level += 1


# ---------------------------------------------------------------- step 2: facets

def facet_input(node, path, tags, under):
    details = [c["raw_nl"] for i, c in enumerate(node["children"], 1)
               if tags.get(f"{path}.{i}" if path else str(i)) == "detail"]
    return (f'ingredient: {chr(34) + own_words(node) + chr(34) if path else "(the whole product)"}\n'
            f"details: {json.dumps(details, ensure_ascii=False)}\nunder: {json.dumps(under, ensure_ascii=False)}")


def facets(trees, tags):
    """Describes the product and every ingredient: its own words, its details, and what it is listed under."""
    inputs, where = {}, {}
    for pid, root in trees.items():
        for path, n, parent in nodes(root):
            if tags[pid].get(path) in ("product", "ingredient"):
                under = "" if parent is None or parent is root else own_words(parent)   # top level: no context
                text = facet_input(n, path, tags[pid], under)
                inputs[text] = None
                where[(pid, path)] = text
    answers = run("facets", inputs)
    return {key: answers[text] for key, text in where.items()}


# ---------------------------------------------------------------- step 3: output

def output(trees, described, pids):
    """One line per product: its rows (the product and every ingredient) with path, verbatim text, declared %, name and
    facets."""
    out_dir = os.path.join(ROOT, "data", "interpreted")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "faceted.jsonl"), "w", encoding="utf-8") as f:
        for pid in pids:
            root = trees[pid]
            rows = [{"path": path, "text": n["raw_nl"], "declared_percent": n.get("declared_percent_text"),
                     "name": d.get("name"), "facets": {k: d.get(k) for k in FACETS if d.get(k)}}
                    for path, n, parent in nodes(root) if (d := described.get((pid, path)))]
            f.write(json.dumps({"product_id": pid, "name": root["raw_nl"], "ingredients": rows}, ensure_ascii=False) + "\n")
    print(f"{len(pids)} products -> {os.path.relpath(os.path.join(out_dir, 'faceted.jsonl'), ROOT)}")


def main(pids):
    trees = load(set(pids))
    tags = tag_all(trees)
    described = facets(trees, tags)
    output(trees, described, [p for p in pids if p in trees] or list(trees))


if __name__ == "__main__":
    main(sys.argv[1:])
