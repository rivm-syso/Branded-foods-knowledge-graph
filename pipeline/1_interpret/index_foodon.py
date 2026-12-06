"""Index foodon.owl for candidate retrieval: id -> label, synonyms, definition, comment, named superclasses, deprecated.

    uv run pipeline/1_interpret/index_foodon.py        # writes .cache/foodon_index.pkl

Superclasses are the named superclasses and the named members of an intersection (subClassOf or equivalentClass), so
branch tests (is this a process, a quality, a material entity?) can walk up the hierarchy. A restriction's filler
("derives from some carrot plant") is not a superclass, and the members of an equivalentClass union ("spice or herb"
= spice or herb food product) are its subclasses, not its superclasses (taking either as a parent makes
subClassOf cycles). The definition and the curators' comment are
shown to the matching judges; the generated "SIREN DB annotation" comments are left out.
"""
import os, pickle
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RDF, RDFS, OWL = ("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}", "{http://www.w3.org/2000/01/rdf-schema#}",
                  "{http://www.w3.org/2002/07/owl#}")
OIO = "{http://www.geneontology.org/formats/oboInOwl#}"
DEFINITION = "{http://purl.obolibrary.org/obo/}IAO_0000115"


def short(iri):
    return iri.rsplit("/", 1)[-1]


def main():
    index, union_members = {}, []
    for _, el in ET.iterparse(os.path.join(ROOT, "data", "source", "ontologies", "foodon.owl"), events=["end"]):
        if el.tag != OWL + "Class" or not el.get(RDF + "about"):
            continue                                   # nested anonymous classes are read with their parent
        d = {"label": None, "syn": [], "def": "", "comment": "", "sup": set(), "dep": False}
        for ch in el:
            if ch.tag == RDFS + "label" and ch.text:
                d["label"] = ch.text.strip()
            elif ch.tag.startswith(OIO) and "Synonym" in ch.tag and ch.text:
                d["syn"].append(ch.text.strip())
            elif ch.tag == DEFINITION and ch.text and not d["def"]:
                d["def"] = ch.text.strip()
            elif ch.tag == RDFS + "comment" and ch.text and not ch.text.startswith("SIREN"):
                d["comment"] = (d["comment"] + " " + ch.text.strip()).strip()
            elif ch.tag == OWL + "deprecated" and (ch.text or "").strip() == "true":
                d["dep"] = True
            elif ch.tag in (RDFS + "subClassOf", OWL + "equivalentClass"):
                if ch.get(RDF + "resource"):
                    d["sup"].add(short(ch.get(RDF + "resource")))
                for expr in ch.findall(OWL + "Class"):  # an anonymous class expression
                    for kind, members in ((k, m) for k in ("intersectionOf", "unionOf") for m in expr.findall(OWL + k)):
                        for x in members:               # named members only: a restriction's filler is no parent
                            if x.tag in (OWL + "Class", RDF + "Description") and x.get(RDF + "about"):
                                if kind == "intersectionOf":            # X = A and (r some B): X is under A
                                    d["sup"].add(short(x.get(RDF + "about")))
                                elif ch.tag == OWL + "equivalentClass":  # X = A or B: A and B are under X
                                    union_members.append((short(x.get(RDF + "about")), short(el.get(RDF + "about"))))
        index[short(el.get(RDF + "about"))] = d
        el.clear()
    for member, whole in union_members:
        if member in index:
            index[member]["sup"].add(whole)
    os.makedirs(os.path.join(ROOT, ".cache"), exist_ok=True)
    pickle.dump(index, open(os.path.join(ROOT, ".cache", "foodon_index.pkl"), "wb"))
    print(len(index), "classes,", sum(1 for d in index.values() if d["def"]), "with a definition,",
          sum(1 for d in index.values() if d["comment"]), "with a comment")


if __name__ == "__main__":
    main()
