#!/usr/bin/env python3
"""
Converts the public PHM 2016 data and the synthetic observations into the instance graph of the study.

  python scripts/build_instance_graph.py --phm <folder> --folder . --out graph.nt.gz [--check instance_graph.nt.gz]

Needs only the released files, the public data set, pandas and rdflib. --phm is the folder of the PHM Society 2016 data challenge;
it is searched for the five files named in FILES. --folder is the folder with ontology.ttl and synthetic_observations.csv.
--check compares the result with the released graph, triple by triple.

This is a short version of the conversion in the authoring tool, limited to what these files need. It writes the same triples.
Two properties of the conversion matter for the results:
  - The removal-rate file names no machine. The conversion then uses machine 1, for the observation and for a step that is not known yet.
  - CMP-test-000.csv had been saved by a spreadsheet program before the conversion, which keeps 11 characters per number
    (481639228.333 became 481639228.3). The script rounds the public file in the same way.
"""
import argparse
import gzip
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from rdflib import RDF, RDFS, SKOS, XSD, Graph, Literal, Namespace

CMPO, INST, SOSA = Namespace("https://example.org/cmpo#"), Namespace("https://example.org/cmpo/instance/"), Namespace("http://www.w3.org/ns/sosa/")
FILES = ["CMP-test-000.csv", "CMP-test-005.csv", "CMP-test-010.csv", "CMP-test-015.csv", "CMP-test-removalrate.csv"]
ROUNDED = "CMP-test-000.csv"
CONTEXT = {"WAFER_ID", "STAGE", "MACHINE_ID", "CHAMBER", "TIMESTAMP"}


def camel(header):
    """NEW_SPEED -> NewSpeed; names that are already in mixed case stay as they are."""
    if any(c.islower() for c in header) and any(c.isupper() for c in header):
        return "".join(c for c in header if c.isalnum())
    return "".join(p[:1].upper() + p[1:].lower() for p in header.replace("_", " ").split())


def convert(tables, ontology):
    """The set of triples for the tables, in the given order (the first table that names a step decides its tool)."""
    label = {str(o).strip(): str(s).split("#")[-1] for s, o in ontology.subject_objects(SKOS.altLabel)}
    observable = {str(s).split("#")[-1] for s in ontology.transitive_subjects(RDFS.subClassOf, SOSA.ObservableProperty)}
    triples, steps = set(), set()
    for name, df in tables:
        term = {c: label.get(c) or label.get(c.upper()) or camel(c) for c in df.columns if c not in CONTEXT}
        unknown = [c for c, t in term.items() if t not in observable and t != "machineDataId"]
        if unknown:
            sys.exit(f"{name}: columns without an observable property in the ontology: {unknown}")
        for i, row in enumerate(df.to_dict("records"), 1):
            wafer_id, stage = str(row["WAFER_ID"]), str(row["STAGE"]).strip()
            machine = str(int(row.get("MACHINE_ID", 1)))
            wafer, step, tool = INST[f"wafer_{wafer_id}"], INST[f"step_{stage}_{wafer_id}"], INST[f"machine_{machine}"]
            triples |= {(tool, RDF.type, CMPO.Tool), (tool, CMPO.toolId, Literal(machine)),
                        (wafer, RDF.type, CMPO.Wafer), (wafer, CMPO.hasWaferId, Literal(wafer_id))}
            platforms = [tool]
            if "CHAMBER" in row:
                number = int(row["CHAMBER"])
                platforms.append(INST[f"chamber_{number}"])
                triples |= {(platforms[1], RDF.type, CMPO.Chamber), (platforms[1], CMPO.chamberNumber, Literal(number))}
            if step not in steps:
                steps.add(step)
                triples |= {(step, RDF.type, CMPO.PolishingStep), (step, CMPO.stageLabel, Literal(stage)), (step, CMPO.hasInput, wafer),
                            (step, CMPO.hasOutput, wafer), (step, CMPO.executedOn, tool)}
            shared = [(CMPO.duringStep, step), (SOSA.hasFeatureOfInterest, wafer), *((CMPO.madeOnPlatform, p) for p in platforms)]
            if "TIMESTAMP" in row:
                time = datetime.fromtimestamp(row["TIMESTAMP"], tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                shared += [(SOSA.resultTime, Literal(time, datatype=XSD.dateTime)), (CMPO.rawTimestamp, Literal(float(row["TIMESTAMP"]), datatype=XSD.decimal))]
            if "MACHINE_DATA" in row:
                shared.append((CMPO.machineDataId, Literal(int(row["MACHINE_DATA"]))))
            for column, t in term.items():
                if t == "machineDataId" or pd.isna(row[column]):
                    continue
                obs = INST[f"obs_{wafer_id}_{stage}_{i:05d}_{camel(column)}"]
                triples |= {(obs, RDF.type, CMPO.CMPObservation), (obs, SOSA.observedProperty, CMPO[t]),
                            (obs, SOSA.hasSimpleResult, Literal(float(row[column]), datatype=XSD.float)), *((obs, p, o) for p, o in shared)}
    return triples


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--phm", required=True)
    p.add_argument("--folder", default=".")
    p.add_argument("--out", required=True)
    p.add_argument("--check", help="released graph to compare with")
    args = p.parse_args()
    if Path(args.out).exists():
        sys.exit(f"{args.out} exists already")
    tables = []
    for name in FILES:
        path = next(iter(sorted(Path(args.phm).rglob(name))), None)
        if path is None:
            sys.exit(f"{name} not found in {args.phm}")
        df = pd.read_csv(path)
        if name == ROUNDED:
            numbers = df.select_dtypes("float").columns
            df[numbers] = df[numbers].apply(lambda c: c.map(lambda v: round(v, 10 - len(str(int(v))))))
        tables.append((name, df))
    folder = Path(args.folder)
    tables.append(("synthetic_observations.csv", pd.read_csv(folder / "synthetic_observations.csv")))
    lines = sorted(f"{s.n3()} {q.n3()} {o.n3()} .\n" for s, q, o in convert(tables, Graph().parse(folder / "ontology.ttl", format="turtle")))
    with open(args.out, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as f:
        f.write("".join(lines).encode("utf-8"))
    print(f"{len(lines)} triples -> {args.out}")
    if args.check:
        with gzip.open(args.check, "rt", encoding="utf-8") as f:
            released = set(f)
        missing, extra = released - set(lines), set(lines) - released
        print(f"released graph: {len(released)} triples; missing here: {len(missing)}, only here: {len(extra)}")
        for x in [*sorted(missing)[:3], *sorted(extra)[:3]]:
            print("  ", x.strip())
        sys.exit(1 if missing or extra else 0)


if __name__ == "__main__":
    main()
