#!/usr/bin/env python3
"""
Runs the released shapes of questions 1-13 again on the planted violations and on the mutants, and compares the flagged nodes with the
released results (planted_violations/planted_results.csv and mutants/mutant_nodes.csv).

  python scripts/replay_on_small_graphs.py --folder . [--only 5,8]

Needs only the released files, rdflib and pySHACL. The shapes run in the same way as in replay_on_graph.py.
Shapes that could not be run in the study are left out; their number is printed.
"""
import argparse
import re
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rdflib import RDFS, Graph

from replay_on_graph import flagged_nodes, parse, read


def ontology(folder):
    """The ontology with the closure of rdfs:subClassOf."""
    g = Graph().parse(folder / "ontology.ttl", format="turtle")
    for c in set(g.subjects(RDFS.subClassOf, None)):
        for a in list(g.transitive_objects(c, RDFS.subClassOf)):
            if a != c:
                g.add((c, RDFS.subClassOf, a))
    return g


def triples(text):
    return list(Graph().parse(data=f"{text} .", format="turtle")) if text else []


def healthy(path):
    """The planted graph with its one fault taken out: the value after "healthy:" in the comment of the file is put back."""
    text = path.read_text(encoding="utf-8")
    g = Graph().parse(data=text, format="turtle")
    prop, node = re.search(r"# Planted fault: (\S+) of (\S+)", text).groups()
    value = re.search(r"#\s+healthy: (.+)", text).group(1).strip()
    head = "\n".join(line for line in text.splitlines() if line.startswith("@prefix"))
    (s, p, o), = Graph().parse(data=f"{head}\n{node} {prop} {value} .", format="turtle")
    g.remove((s, p, None))
    g.add((s, p, o))
    return g


def replay(job):
    """Number of mutants that give the released nodes, and whether the planted graph does."""
    folder, q, ttl, planted, wanted, changes = job
    onto, path = ontology(folder), folder / "planted_violations" / f"q{q:02}.ttl"
    got = flagged_nodes(Graph().parse(path, format="turtle") + onto, parse(ttl))[0]
    same_planted = {n.split("/")[-1] for n in got} == planted
    base, same = healthy(path), 0
    for mutant, want in wanted.items():
        g = Graph() + base
        for t in triples(changes[mutant][0]):
            g.remove(t)
        for t in triples(changes[mutant][1]):
            g.add(t)
        same += flagged_nodes(g + onto, parse(ttl))[0] == want
    return same_planted, same, len(wanted)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--folder", default=".")
    p.add_argument("--only", help="question numbers, for example 5,8")
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    folder = Path(args.folder).resolve()
    file_of = {r["generation_id"]: r["shape_file"] for r in read(folder / "shape_table.csv")}
    changes = {r["mutant"]: (r["removed_triple"], r["added_triple"]) for r in read(folder / "mutants" / "mutants.csv")}
    wanted = defaultdict(dict)
    for r in read(folder / "mutants" / "mutant_nodes.csv"):
        if r["result"] != "not run":
            wanted[r["generation_id"]][r["mutant"]] = set(r["flagged_nodes"].split())
    rows = [r for r in read(folder / "planted_violations" / "planted_results.csv") if not args.only or r["question_number"] in args.only.split(",")]
    run = [r for r in rows if r["outcome"] != "not evaluated"]
    jobs = [(folder, int(r["question_number"]), (folder / file_of[r["generation_id"]]).read_text(encoding="utf-8"), set(r["flagged_ids"].split()),
             wanted[r["generation_id"]], changes) for r in run]
    planted = mutants = total = 0
    with ProcessPoolExecutor(args.workers) as pool:
        for i, (r, (ok, same, n)) in enumerate(zip(run, pool.map(replay, jobs)), 1):
            planted, mutants, total = planted + ok, mutants + same, total + n
            print(f"{i}/{len(run)} {'same' if ok and same == n else 'DIFFERENT'} {file_of[r['generation_id']]}: planted {'same' if ok else 'different'}, "
                  f"{same} of {n} mutants same", flush=True)
    print(f"planted violations: {planted} of {len(run)} shapes flag the same nodes as in the study; {len(rows) - len(run)} shapes could not be run in the study")
    print(f"mutants: {mutants} of {total} runs flag the same nodes as in the study")
    return 0 if planted == len(run) and mutants == total else 1


if __name__ == "__main__":
    sys.exit(main())
