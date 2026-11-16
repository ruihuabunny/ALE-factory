"""Recompute CORNETO fatty-acid activity from existing Stage 5 and Harbor fluxes."""

import argparse
import csv
import io
import math
import re
import tarfile
import zipfile
from collections import defaultdict
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--harbor-flux", nargs=2, type=Path, metavar=("LAMBDA_0", "LAMBDA_1_5"),
                    help="Use these explicit Harbor CSV/TSV flux files in lambda order.")
args = parser.parse_args()

ws = Path("../ALE-factory-workspaces")
source = ws / ("harbor_exports/batch-p9bz91rf/tasks/corneto-workflow_1--eval-task-001"
               "/tests/private/reference/repos/source/reproduction")
stage = source / "results/agent_numerical_solutions/attempt-1"
mapping = source / "attempt-1/imat-postprocessing/reaction-subsystem.csv"
focus = "pfk2 aco1 plc1 ipk1 rnr4 arg82".split()
conditions = focus + "opi3 ram1 cho2 vps15 sis2 pfk27".split()
levels = (1e-6, 0.001 * (1 - 0.001))

def key(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())

def condition(text):
    return re.sub(r"(?:del|ko)(?:vswt)?$", "", key(text))

def column(header, names):
    return next((i for i, name in enumerate(header) if key(name) in names), None)

id_names = {"id", "reaction", "reactionid", "reactionname", "rxn", "rxnid", "rxnname"}
with mapping.open(encoding="utf-8-sig", newline="") as stream:
    rows = csv.reader(stream)
    header = next(rows)
    rid = column(header, id_names)
    pathway = column(header, {"subsystem", "pathway"})
    if pathway is None:
        raise SystemExit(f"Missing subsystem column in {mapping}: {header}")
    ids = {row[0 if rid is None else rid].strip() for row in rows
           if row and key(row[pathway]) == "fattyaciddegradation"}

if len(ids) != 82:
    raise SystemExit(f"Expected 82 pathway reactions, got {len(ids)} in {mapping}")

def summarize(stream, delimiter):
    rows = csv.reader(stream, delimiter=delimiter)
    header = next(rows, [])
    positions = {condition(name): i for i, name in enumerate(header)}
    rid = column(header, id_names)
    values = {}
    if all(name in positions for name in conditions):
        rid = 0 if rid is None else rid
        for row in rows:
            if row and row[rid].strip() in ids:
                reaction = row[rid].strip()
                if reaction in values:
                    return
                values[reaction] = [float(row[positions[name]]) for name in conditions]
    else:
        cond = column(header, {"condition", "conditionid", "sample", "sampleid", "knockout"})
        flux = column(header, {"flux", "fluxvalue", "value", "netflux"})
        if None in (rid, cond, flux):
            return
        grouped = defaultdict(dict)
        for row in rows:
            if row and row[rid].strip() in ids:
                reaction, name = row[rid].strip(), condition(row[cond])
                if name in grouped[reaction]:
                    return
                grouped[reaction][name] = float(row[flux])
        if any(not set(conditions) <= row.keys() for row in grouped.values()):
            return
        values = {reaction: [row[name] for name in conditions]
                  for reaction, row in grouped.items()}
    if values.keys() != ids or not all(math.isfinite(v) for row in values.values() for v in row):
        return
    if all(v in (0.0, 1.0, -1.0) for row in values.values() for v in row):
        return  # A binary activity table cannot establish threshold sensitivity.
    result = []
    for eps in levels:
        active = [tuple(abs(v) >= eps for v in row) for row in values.values()]
        result.append((tuple(map(sum, zip(*active))), sum(map(all, active))))
    return tuple(result)

def add_matrix(found, name, stream):
    try:
        stats = summarize(stream, "\t" if name.lower().endswith(".tsv") else ",")
        if stats is not None:
            found[name] = stats
    except (UnicodeError, ValueError, IndexError, csv.Error):
        pass

def matrices(files, archives=False):
    found = {}
    for path in files:
        name = path.name.lower()
        if not archives and name.endswith((".csv", ".tsv")):
            with path.open(encoding="utf-8-sig", newline="") as stream:
                add_matrix(found, str(path), stream)
        elif archives and name.endswith((".tar", ".tar.gz", ".tgz", ".tar.zst", ".zip")):
            if name.endswith(".zip"):
                with zipfile.ZipFile(path) as archive:
                    for member in archive.namelist():
                        if member.lower().endswith((".csv", ".tsv")):
                            with archive.open(member) as stream:
                                add_matrix(found, f"{path}!{member}", io.TextIOWrapper(stream, encoding="utf-8-sig"))
            else:
                try:
                    with tarfile.open(path, "r|*") as archive:
                        for member in archive:
                            if member.isfile() and member.name.lower().endswith((".csv", ".tsv")):
                                with archive.extractfile(member) as stream:
                                    try:
                                        text = stream.read().decode("utf-8-sig")
                                    except UnicodeError:
                                        continue
                                    add_matrix(found, f"{path}!{member.name}", io.StringIO(text))
                except (tarfile.TarError, OSError, EOFError):
                    print(f"Could not read archive: {path}")

    return found

def difference(a, b):
    return tuple(y - x for x, y in zip(a, b))

def matches(found, expected, common):
    pairs = {}
    for p0, a in found.items():
        for p15, b in found.items():
            if difference(a[0][0], b[0][0])[:len(focus)] == expected and (a[0][1], b[0][1]) == common:
                pairs.setdefault((a, b), (p0, p15))
    return pairs

roots = [p for base in (Path("jobs"), ws / "jobs")
         for p in base.glob("corneto-workflow_1*p9bz91rf*") if p.is_dir()]
files_stage = sorted({p for folder in ("imat0-r1", "imat1.5-r1")
                      for p in (stage / folder).rglob("*") if p.is_file()})
files_harbor = sorted({p for root in roots for p in root.rglob("*") if p.is_file()})
missing = False
for label, files, expected, common in (
    ("Stage 5", files_stage, (28, 58, -7, -2, -47, -13), (0, 0)),
    ("Harbor", files_harbor, (3, -8, 30, -12, 11, 16), (0, 3)),
):
    manual = args.harbor_flux if label == "Harbor" else None
    if manual:
        found = matrices(manual)
        names = tuple(map(str, manual))
        pairs = {(found[names[0]], found[names[1]]): names} if all(name in found for name in names) else {}
    else:
        found = matrices(files)
        pairs = matches(found, expected, common)
        if not pairs:
            found.update(matrices(files, archives=True))
            pairs = matches(found, expected, common)
    if not pairs:
        missing = True
        print(f"\n{label}: no raw-flux pair matched the original 1e-6 scores.")
        print("Search roots:", stage if label == "Stage 5" else roots)
        print("Recognized matrices:", *found, sep="\n  ")
        print("Other candidate files:", *(str(p) for p in files
              if re.search(r"flux|imat|\.npz$|\.tar|\.tgz$|\.zip$", p.name, re.I)), sep="\n  ")
        continue
    for (a, b), (p0, p15) in pairs.items():
        print(f"\n{label}\n  lambda=0   {p0}\n  lambda=1.5 {p15}")
        if difference(a[0][0], b[0][0])[:len(focus)] != expected or (a[0][1], b[0][1]) != common:
            print("WARNING: At 1e-6 this pair differs from the reported criterion values.")
        print(f"{'condition':<12} {'delta @ 1e-6':>14} {'delta @ 0.000999':>18}")
        for name, d1, d2 in zip(focus, difference(a[0][0], b[0][0]), difference(a[1][0], b[1][0])):
            print(f"{name.upper():<12} {d1:>+14d} {d2:>+18d}")
        print(f"Common across all 12: {a[0][1]} -> {b[0][1]} at 1e-6; "
              f"{a[1][1]} -> {b[1][1]} at 0.000999")

if missing:
    raise SystemExit(1)