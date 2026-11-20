"""Rank retained CORNETO Stage 5 iMAT lambda=1.5 solutions without running a solver."""

import argparse
import csv
import gzip
import json
import math
import os
import re
import sys
from contextlib import redirect_stdout
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from runpy import run_path

AUTHOR_GAP = 588.5 / 1296
AUTHOR_OBJ = -1296.0
WS = Path("../ALE-factory-workspaces")
EXPORT = WS / ("harbor_exports/batch-p9bz91rf/tasks/corneto-workflow_1--eval-task-001"
               "/tests/private/reference/repos/source/reproduction")
DEFAULT_BASELINE = EXPORT / "results/agent_numerical_solutions/attempt-1/imat0-r1/flux.csv"
DEFAULT_JOINT = DEFAULT_BASELINE.parent.parent / "imat1.5-r1/flux.csv"
AUDITOR = Path("corneto_threshold_audit.py")
CASE = re.compile(
    r"(?i)(?<![a-z0-9])(?:imat|yeast|lambda|alpha|lam)"
    r"(?:[-_ ]*(?:lambda|alpha|lam|l))?[-_ =:]*1[._p]50*(?![\d.])"
    r"|(?<![a-z0-9])(?:imat[-_]?l?15|y15)(?![a-z0-9])"
)
LAMBDA_KEYS = {"lambda", "lambda_reg", "lambda_value", "lam", "alpha"}
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
LOG = re.compile(rf"Best objective\s+({NUMBER}),\s+best bound\s+({NUMBER}),\s+gap\s+({NUMBER})%", re.I)
FLUX_NAMES = {"flux.csv", "flux.tsv", "flux.csv.gz", "flux.tsv.gz"}
JSON_NAMES = {"record.json", "status.json", "objective-interpretation.json", "imat-metrics.json"}
MANIFEST_NAMES = {"directory_manifest.json", "content.json"}
IGNORED = {".git", ".venv", "venv", "__pycache__", "node_modules", "objects"}


@dataclass(frozen=True)
class Hit:
    path: Path
    physical: Path
    objective: float
    bound: float
    status: object = None
    size: tuple = (None, None)

    @property
    def gap(self):
        return abs(self.objective - self.bound) / abs(self.objective) if self.objective else math.inf


def read_text(path, logical=None):
    if (logical or path).name.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
            return stream.read()
    return path.read_text(encoding="utf-8-sig", errors="replace")


def read_json(path):
    try:
        return json.loads(read_text(path))
    except (OSError, ValueError, EOFError):
        return None


def walk_objects(value):
    if isinstance(value, dict):
        yield value
        for name, child in value.items():
            if not any(token in name.lower() for token in ("author", "published", "archived")):
                yield from walk_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_objects(child)


def solver_nodes(value, is_y15):
    if isinstance(value, list):
        for item in value:
            yield from solver_nodes(item, is_y15)
        return
    if not isinstance(value, dict):
        return
    params = {name.casefold(): content for name, content in value.items()}
    labels = " ".join(str(params.get(field, "")) for field in ("case_id", "case", "instance_id", "name"))
    is_y15 = is_y15 or bool(CASE.search(labels))
    for name in sorted(LAMBDA_KEYS & params.keys()):
        try:
            is_y15 = float(params[name]) == 1.5
            break
        except (TypeError, ValueError):
            continue
    if is_y15:
        yield value
    for key, child in value.items():
        if any(token in key.casefold() for token in ("author", "published", "archived")):
            continue
        yield from solver_nodes(child, is_y15 or bool(CASE.search(key)))


def wanted(name):
    lower = name.lower()
    return lower in FLUX_NAMES | JSON_NAMES or lower.endswith((".log", ".log.gz"))


def discover(roots):
    logical_files = {}
    visited_roots = set()
    skipped_archives = set()
    index = 0
    while index < len(roots):
        root = roots[index]
        index += 1
        if not root.is_dir() or root.resolve() in visited_roots:
            continue
        visited_roots.add(root.resolve())
        print(f"Scanning {root}")
        for directory, dirs, files in os.walk(root):
            dirs[:] = [name for name in dirs if name not in IGNORED]
            for name in files:
                path = Path(directory) / name
                if wanted(name):
                    logical_files[path] = path
                if name in MANIFEST_NAMES:
                    doc = read_json(path)
                    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
                        continue
                    logical_root = Path(doc.get("root_path", "."))
                    if logical_root.is_absolute() or ".." in logical_root.parts:
                        continue
                    for entry in doc["entries"]:
                        if not isinstance(entry, dict) or entry.get("kind") != "file":
                            continue
                        rel = Path(entry.get("path", ""))
                        ref = entry.get("content_ref") or {}
                        if rel.is_absolute() or ".." in rel.parts or not wanted(rel.name) or not ref.get("ref"):
                            continue
                        physical = Path(ref["ref"])
                        if not physical.is_file():
                            physical = path.parent / "objects" / physical.name
                        if physical.is_file():
                            logical_files[path.parent / path.name / logical_root / rel] = physical
                elif name == "run.json":
                    for obj in walk_objects(read_json(path)):
                        workspace = obj.get("workspace_ref")
                        if isinstance(workspace, str):
                            for suffix in ("repos/source/reproduction", "reproduction"):
                                target = Path(workspace) / suffix
                                if target.is_dir() and target.resolve() not in visited_roots:
                                    roots.append(target)
                elif name.endswith((".tar", ".tar.gz", ".tgz", ".tar.zst", ".zip")) and (
                    CASE.search(str(path)) or "workspace" in name.lower()
                ):
                    skipped_archives.add(path)
    return logical_files, skipped_archives


def native_hit(path, physical, objective, bound, status=None, size=(None, None)):
    try:
        objective, bound = float(objective), float(bound)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(objective) and math.isfinite(bound)) or bound > objective + 1e-5:
        return None
    return Hit(path, physical, objective, bound, status, size)


def scan(files):
    hits = {}
    alternatives = {}
    for path, physical in files.items():
        if path.name in FLUX_NAMES or any(
            re.search(r"(^|[-_ ])(author|published|archived)([-_ .]|$)", part, re.I)
            for part in path.parts
        ):
            continue
        path_case = bool(CASE.search(str(path)))
        if path.name.endswith(".json"):
            doc = read_json(physical)
            if not isinstance(doc, dict):
                continue
            if path.name == "imat-metrics.json" and doc.get("alternative_incumbents"):
                alternatives[path] = doc["alternative_incumbents"]
            found = []
            for node in solver_nodes(doc, path_case):
                if node.get("SolCount") == 0:
                    continue
                hit = native_hit(path, physical, node.get("ObjVal"), node.get("ObjBound"),
                                 str(node.get("Status")) if "Status" in node else None,
                                 tuple(str(node[key]) if key in node else None
                                       for key in ("NumVars", "NumConstrs")))
                if hit:
                    found.append(hit)
        elif path_case:
            try:
                matches = LOG.findall(read_text(physical, path))
            except (OSError, EOFError):
                continue
            if not matches:
                continue
            val, bound, _ = matches[-1]
            found = [native_hit(path, physical, val, bound)]
        else:
            continue
        for hit in found:
            if hit is None:
                continue
            key = (hit.path.parent, round(hit.objective, 6), round(hit.bound, 6))
            prior = hits.get(key)
            if prior is None or (prior.status is None and hit.status is not None):
                hits[key] = hit
    return list(hits.values()), alternatives


def flux_for(directory, files):
    for name in ("flux.csv", "flux.tsv", "flux.csv.gz", "flux.tsv.gz"):
        candidate = directory / name
        if candidate in files:
            return candidate
    return None


def baseline_for(hit, files):
    group = hit.path.parent
    match = CASE.search(group.name)
    if match and re.search(r"1[._p]50*|15", match.group()):
        baseline_name = (group.name[:match.start()] +
                         re.sub(r"1[._p]50*|15", "0", match.group(), count=1) +
                         group.name[match.end():])
        sibling = flux_for(group.with_name(baseline_name), files)
        if sibling:
            return sibling
    return DEFAULT_BASELINE if DEFAULT_BASELINE.is_file() else None


def full_flux_shape(text, delimiter, audit):
    rows = csv.reader(StringIO(text), delimiter=delimiter)
    header = next(rows, [])
    expected = set(audit["conditions"])
    rid = audit["column"](header, audit["id_names"])
    if expected <= {audit["condition"](name) for name in header}:
        reactions = [row[0 if rid is None else rid].strip() for row in rows if row]
        return len(reactions) == len(set(reactions)) == 4058
    cond = audit["column"](header, {"condition", "conditionid", "sample", "sampleid", "knockout"})
    if rid is None or cond is None:
        return False
    positions = [(row[rid].strip(), audit["condition"](row[cond])) for row in rows if row]
    return (len(positions) == len(set(positions)) == 4058 * 12
            and len({reaction for reaction, _ in positions}) == 4058
            and {condition for _, condition in positions} == expected)


def inspect_fluxes(hits, files, fixed_baseline):
    if not AUDITOR.is_file():
        print(f"\nPlace {AUDITOR} beside this script to also recompute the pathway counts.")
        return
    pairs = []
    for hit in hits:
        baseline = fixed_baseline or baseline_for(hit, files)
        joint = flux_for(hit.path.parent, files)
        if baseline and joint and (baseline, joint) not in pairs:
            pairs.append((baseline, joint))
    if not pairs:
        print("\nNo selected solver record had a paired, directly readable flux table.")
        return

    prior_argv = sys.argv
    try:
        sys.argv = [str(AUDITOR), "--harbor-flux", str(DEFAULT_BASELINE), str(DEFAULT_JOINT)]
        with redirect_stdout(StringIO()):
            audit = run_path(str(AUDITOR))
    except (SystemExit, OSError) as exc:
        print(f"\nThe existing pathway audit could not load: {exc}")
        return
    finally:
        sys.argv = prior_argv
    for baseline, joint in pairs:
        stats = []
        for logical in (baseline, joint):
            physical = files.get(logical, logical)
            sep = "\t" if ".tsv" in logical.suffixes else ","
            try:
                content = read_text(physical, logical)
                if not full_flux_shape(content, sep, audit):
                    print(f"\nUnverified full 4058 x 12 flux coverage: {logical}")
                    break
                stats.append(audit["summarize"](StringIO(content), sep))
            except (OSError, ValueError, IndexError, csv.Error):
                break
        if len(stats) != 2 or any(item is None for item in stats):
            print(f"\nCould not audit pathway counts for {joint}")
            continue
        a, b = (item[1] for item in stats)
        print(f"\nFig. 4f at author notebook threshold 0.000999")
        print(f"  lambda=0   {describe(baseline, files.get(baseline, baseline))}")
        print(f"  lambda=1.5 {describe(joint, files[joint])}")
        for name, n0, n15 in zip(audit["focus"], a[0], b[0]):
            print(f"  {name.upper():<6} {n0:2d} -> {n15:2d} ({n15 - n0:+d})")
        print(f"  Fatty-acid reactions common to all twelve: {a[1]} -> {b[1]}")


def describe(logical, physical):
    return str(logical) if logical == physical else f"{physical} (captured as {logical})"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, action="append", default=[],
                        help="Also scan an explicit Stage 5 directory. Repeat as needed.")
    parser.add_argument("--baseline", type=Path, help="Use this lambda=0 flux for all pathway comparisons.")
    args = parser.parse_args()
    if args.baseline is not None and not args.baseline.is_file():
        parser.error(f"Baseline flux does not exist: {args.baseline}")
    roots = [EXPORT, *args.root]
    for base in (Path("runs/integration_corneto"), WS / "runs/integration_corneto"):
        checks = sorted(base.glob("check-*"), key=lambda p: (p.name != "check-1f1lgffr", p.name))
        roots.extend(check / "baseline" for check in checks)

    files, archives = discover(roots)
    hits, alternatives = scan(files)
    print(f"\nAuthor comparison: gap {AUTHOR_GAP:.4%}, objective {AUTHOR_OBJ:g}")
    if hits:
        hits.sort(key=lambda h: (h.gap, h.objective, flux_for(h.path.parent, files) is None))
        print(f"Readable lambda=1.5 observations: {len(hits)}")
        print(f"Native gap at or below author: {sum(h.gap <= AUTHOR_GAP + 5e-7 for h in hits)}")
        print("Gap        Objective       Bound         Vars/rows          Flux  Record")
        for hit in hits[:15]:
            dims = "/".join(str(value or "?") for value in hit.size)
            flux = "yes" if flux_for(hit.path.parent, files) else "-"
            print(f"{hit.gap:8.3%} {hit.objective:13.6g} {hit.bound:13.6g} {dims:>18} {flux:>5}  "
                  f"{describe(hit.path, hit.physical)}")
        closest = min(hits, key=lambda h: abs(h.gap - AUTHOR_GAP))
        objective_best = min(hits, key=lambda h: (h.objective, h.gap))
        with_flux = next((hit for hit in hits if flux_for(hit.path.parent, files)), None)
        picks = list(dict.fromkeys(hit for hit in (hits[0], closest, objective_best, with_flux) if hit))
        print(f"Best gap: {hits[0].gap:.4%}  {describe(hits[0].path, hits[0].physical)}")
        print(f"Closest gap: {closest.gap:.4%}  {describe(closest.path, closest.physical)}")
        print(f"Best objective: {objective_best.objective:.8g}  "
              f"{describe(objective_best.path, objective_best.physical)}")
        inspect_fluxes(picks, files, args.baseline)
    else:
        print("No native lambda=1.5 solve records were found in the readable files.")
    for path, alternatives_note in list(alternatives.items())[:3]:
        print(f"\nOther incumbents mentioned in {path}:")
        print(json.dumps(alternatives_note, ensure_ascii=False, indent=2)[:2600])
    if archives:
        print("\nWorkspace archives were not scanned; unpack a relevant one and pass --root if needed:")
        for path in sorted(archives)[:10]:
            print(f"  {path}")


if __name__ == "__main__":
    main()
