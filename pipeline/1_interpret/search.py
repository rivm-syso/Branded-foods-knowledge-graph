"""Search our pinned FoodOn and 3-star ChEBI by name: the candidate source for the matching judges.

What can be found: every class in .cache/foodon_index.pkl (index_foodon.py) and every 3-star class of our
ChEBI release, except deprecated classes, the classification imports (FoodEx2, GS1, US CFR, EC, Codex, CCPR,
EuroFIR) and FoodOn's additive groupings ("food thickening additive"; the additive substances under them stay).

How names are compared: lower case, words of letters and digits, stop words dropped, British spelling made
American, then each word stemmed with the Porter stemmer: "flavourings" -> "flavor", "potatoes" -> "potato", "fermented" and "fermentation" -> "ferment". A word that FoodOn
also writes as two words is split ("cornflakes" -> "corn flake", "lowfat" -> "low fat"). The same normalisation is
applied to labels, synonyms and queries.

How classes are ranked (modelled on OLS4, which requires every query word, and ranks exact labels first and label
words above synonym words):
  1. a label equal to the query, or to the query plus "food product" ("garlic food product" for "garlic": FoodOn
     gives the bare name as a synonym to the part and the plant, "garlic bulb" and "garlic plant", but not to the
     food class)
  2. a synonym equal to the query
  3. a label that contains every query word
  4. a synonym that contains every query word
  5. a label or synonym with some of the query words, by weighted Jaccard: the IDF of the shared words over the IDF
     of all words of query and name together
Within tiers 3 and 4, fewer and more generic extra words rank first: the penalty is the summed IDF of the name's
words that are not in the query, so "honey food product" (food, product: common) comes before "honey bun" (bun:
rare). A word's IDF is the lower of its IDF within FoodOn and within ChEBI, so a word generic in either vocabulary
counts as generic ("food" is common in FoodOn and absent from ChEBI). FoodOn's class-naming words food, product
and material cost nothing, so "honey food product" is the plain honey class it names.
Ties: shorter label, then label, then id, so the order is the same on every run.
"""
import collections, functools, gzip, math, os, pickle, re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CHEBI_RELEASE = os.path.join(ROOT, "data", "source", "ontologies", "chebi_release256_2026-10-06.obo.gz")
EXCLUDED_LABEL = re.compile(r"\((efsa foodex2|gs1 gpc|us cfr|ec|codex|ccpr|eurofir)\)|obsolete|labelling", re.I)
FOOD_ADDITIVE = "FOODON_03412972"          # FoodOn's additive classification: its groupings are never a target
STOP = {"a", "an", "and", "or", "of", "the", "in", "on", "with", "from", "for", "to", "by", "at", "as"}
NAMING = {"food", "product", "materi"}      # FoodOn's class-naming words ("honey food product"): no penalty (stemmed)
FOOD_PRODUCT = {"food", "product"}          # a label that is the query plus these words counts as an exact label
STEM_SPELLING = {"yoghurt": "yogurt", "aluminium": "aluminum", "chilli": "chili", "caesium": "cesium"}   # after stemming


# ---------------------------------------------------------------- the classes

def load_chebi():
    """3-star ChEBI classes: id -> label, synonyms, definition, comment, superclasses (in the form of FoodOn's index)."""
    out, term = {}, None
    for line in gzip.open(CHEBI_RELEASE, "rt", encoding="utf-8"):
        if line.startswith("["):
            term = ({"label": None, "syn": [], "def": "", "comment": "", "sup": set(), "dep": False, "star": False}
                    if line.startswith("[Term]") else None)
        elif term is not None and line.startswith("id: "):
            out[line[4:].strip().replace(":", "_")] = term
        elif term is not None and line.startswith("name: "):
            term["label"] = line[6:].strip()
        elif term is not None and line.startswith("synonym: "):
            term["syn"].append(line.split('"')[1])
        elif term is not None and line.startswith("def: "):
            term["def"] = line.split('"')[1]
        elif term is not None and line.startswith("comment: "):
            term["comment"] = line[9:].strip()
        elif term is not None and line.startswith("is_a: "):
            term["sup"].add(line[6:].split()[0].replace(":", "_"))
        elif term is not None and line.startswith("subset: 3:STAR"):
            term["star"] = True
        elif term is not None and line.startswith("is_obsolete: true"):
            term["dep"] = True
    return {i: d for i, d in out.items() if d["star"]}


INDEX = pickle.load(open(os.path.join(ROOT, ".cache", "foodon_index.pkl"), "rb"))
for i, d in load_chebi().items():             # substances are typed with ChEBI, so all of 3-star ChEBI
    if i in INDEX:                                          # FoodOn's ChEBI import has no ChEBI synonyms
        INDEX[i]["syn"] = INDEX[i]["syn"] + d["syn"]
        INDEX[i]["def"] = INDEX[i]["def"] or d["def"]
        INDEX[i]["comment"] = INDEX[i]["comment"] or d["comment"]
    else:
        INDEX[i] = d
_anc = {}


def ancestors(i):
    if i not in _anc:
        seen, todo = set(), [i]
        while todo:
            for s in INDEX.get(todo.pop(), {}).get("sup", ()):
                if s not in seen:
                    seen.add(s); todo.append(s)
        _anc[i] = seen
    return _anc[i]


def label(i):
    return (INDEX.get(i) or {}).get("label") or i


HAS_SUBCLASS = {p for d in INDEX.values() for p in d["sup"]}
ADDITIVE_GROUPING = {FOOD_ADDITIVE} | {i for i in HAS_SUBCLASS if i.startswith("FOODON_") and FOOD_ADDITIVE in ancestors(i)}


def findable(i):
    d = INDEX[i]
    return bool(d["label"]) and not d["dep"] and not EXCLUDED_LABEL.search(d["label"]) and i not in ADDITIVE_GROUPING


# ---------------------------------------------------------------- normalised words

def american(w):
    w = re.sub(r"our(s|ed|ing|ings|y)?$", r"or\1", w)      # flavour(ing), colour(ed), savoury
    w = re.sub(r"^sulph", "sulf", w)                       # sulphite
    w = re.sub(r"ys(e|ed|es|ing)$", r"yz\1", w)            # hydrolysed
    if len(w) > 5:
        w = re.sub(r"is(e|ed|es|er|ing|ation|ations)$", r"iz\1", w)   # caramelised, stabiliser
    return re.sub(r"([^aeiou])re$", r"\1er", w) if len(w) > 4 else w   # fibre, litre


def _consonant(w, i):
    return w[i] not in "aeiou" and (w[i] != "y" or i == 0 or not _consonant(w, i - 1))


def _measure(stem):
    """Porter's m: the number of vowel-consonant sequences in the stem."""
    form = "".join("c" if _consonant(stem, i) else "v" for i in range(len(stem)))
    return re.sub(r"(.)\1+", r"\1", form).count("vc")


def _has_vowel(stem):
    return any(not _consonant(stem, i) for i in range(len(stem)))


def _double(w):
    return len(w) > 1 and w[-1] == w[-2] and _consonant(w, len(w) - 1)


def _cvc(w):
    return (len(w) > 2 and _consonant(w, len(w) - 3) and not _consonant(w, len(w) - 2) and _consonant(w, len(w) - 1)
            and w[-1] not in "wxy")


STEP2 = [("ational", "ate"), ("tional", "tion"), ("enci", "ence"), ("anci", "ance"), ("izer", "ize"), ("bli", "ble"),
         ("alli", "al"), ("entli", "ent"), ("eli", "e"), ("ousli", "ous"), ("ization", "ize"), ("ation", "ate"),
         ("ator", "ate"), ("alism", "al"), ("iveness", "ive"), ("fulness", "ful"), ("ousness", "ous"), ("aliti", "al"),
         ("iviti", "ive"), ("biliti", "ble"), ("logi", "log")]
STEP3 = [("icate", "ic"), ("ative", ""), ("alize", "al"), ("iciti", "ic"), ("ical", "ic"), ("ful", ""), ("ness", "")]
STEP4 = ["al", "ance", "ence", "er", "ic", "able", "ible", "ant", "ement", "ment", "ent", "ion", "ou", "ism", "ate",
         "iti", "ous", "ive", "ize"]


def porter(w):
    """The Porter stemmer (Porter 1980, with the usual bli/logi revision): fermented, fermentation -> ferment."""
    if len(w) <= 2:
        return w
    if w.endswith("sses") or w.endswith("ies"):                                   # step 1a
        w = w[:-2]
    elif w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    cut = False                                                                   # step 1b
    if w.endswith("eed"):
        w = w[:-1] if _measure(w[:-3]) > 0 else w
    elif w.endswith("ed") and _has_vowel(w[:-2]):
        w, cut = w[:-2], True
    elif w.endswith("ing") and _has_vowel(w[:-3]):
        w, cut = w[:-3], True
    if cut:
        if w.endswith(("at", "bl", "iz")):
            w += "e"
        elif _double(w) and w[-1] not in "lsz":
            w = w[:-1]
        elif _measure(w) == 1 and _cvc(w):
            w += "e"
    if w.endswith("y") and _has_vowel(w[:-1]):                                    # step 1c
        w = w[:-1] + "i"
    for rules in (STEP2, STEP3):                                                  # steps 2 and 3
        for suffix, replacement in rules:
            if w.endswith(suffix):
                if _measure(w[:-len(suffix)]) > 0:
                    w = w[:-len(suffix)] + replacement
                break
    for suffix in STEP4:                                                          # step 4
        if w.endswith(suffix):
            stem = w[:-len(suffix)]
            if _measure(stem) > 1 and (suffix != "ion" or stem.endswith(("s", "t"))):
                w = stem
            break
    if w.endswith("e"):                                                           # step 5
        m = _measure(w[:-1])
        if m > 1 or (m == 1 and not _cvc(w[:-1])):
            w = w[:-1]
    if _measure(w) > 1 and _double(w) and w.endswith("l"):
        w = w[:-1]
    return w


@functools.cache
def stem(w):
    w = porter(american(w))
    return STEM_SPELLING.get(w, w)


def raw_words(name):
    return [w for w in re.findall(r"[a-z0-9]+", re.sub(r"\s*\(sensu food\)", "", name.lower())) if w not in STOP]


SPLIT = {}                                    # a compound FoodOn also writes as two words -> the two words
for i, d in INDEX.items():
    if i.startswith("FOODON_") and findable(i):
        for n in [d["label"]] + d["syn"]:
            ws = raw_words(n)
            for a, b in zip(ws, ws[1:]):
                if len(a) > 2 and len(b) > 2 and a.isalpha() and b.isalpha():
                    SPLIT.setdefault(stem(a + b), (stem(a), stem(b)))     # cornflakes -> corn flake, lowfat -> low fat


def tokens(name):
    """The normalised words of a name, in order: stemmed, American spelling, compounds split."""
    out = []
    for w in raw_words(name):
        out.extend(SPLIT.get(stem(w), (stem(w),)))
    return out


NAMES = collections.defaultdict(list)         # class -> [(is synonym, normalised words)]
POSTINGS = collections.defaultdict(set)       # word -> classes with the word in a label or synonym
for i in INDEX:
    if findable(i):
        for syn, n in [(False, INDEX[i]["label"])] + [(True, s) for s in INDEX[i]["syn"]]:
            t = tokens(n)
            if t:
                NAMES[i].append((syn, t))
                for w in t:
                    POSTINGS[w].add(i)
def _idf(group):
    """IDF within one vocabulary: ChEBI, or FoodOn with its other imports."""
    members = [i for i in NAMES if i.startswith("CHEBI_") == group]
    df = collections.Counter(w for i in members for w in {w for _, t in NAMES[i] for w in t})
    return lambda w: math.log(len(members) / (df[w] + 1))


_foodon, _chebi = _idf(False), _idf(True)
IDF = {w: min(_foodon(w), _chebi(w)) for w in POSTINGS}   # generic in either vocabulary: food (FoodOn), acid (ChEBI)


# ---------------------------------------------------------------- search

@functools.cache
def search(query, n=100):
    """Up to n findable classes for a query, best first (tiers and penalty as in the module docstring).

    Classes with every query word come from the intersection of the word lists. Only when they are fewer than n are
    classes with some of the words added: the 10n with the highest summed IDF of the query words they have."""
    q = set(tokens(query))
    if not q:
        return ()
    pool = set.intersection(*(POSTINGS.get(w, set()) for w in q))
    if len(pool) < n:
        share = collections.Counter()
        for w in q:
            for i in POSTINGS.get(w, ()):
                share[i] += IDF[w]
        pool |= set(sorted(share, key=lambda i: (-share[i], i))[:10 * n])
    best = {}
    for i in pool:
        for syn, t in NAMES[i]:
            words = set(t)
            hit = q & words
            if not hit:
                continue
            penalty = round(sum(IDF[w] for w in words - q - NAMING), 3)
            if words == q or (not syn and hit == q and words - q <= FOOD_PRODUCT):
                key = (0 + syn, 0.0, 0.0)              # "garlic food product" is the plain garlic class: an exact label
            elif hit == q:
                key = (2 + syn, 0.0, penalty)
            else:
                key = (4, -round(sum(IDF.get(w, 0) for w in hit) / (sum(IDF.get(w, 0) for w in q | words) or 1), 3), 0.0)
            best[i] = min(best.get(i, key), key)
    ranked = sorted(best, key=lambda i: (best[i], len(INDEX[i]["label"]), INDEX[i]["label"], i))
    return tuple(ranked[:n])
