#!/usr/bin/env python3
"""Generate manifest entries for rule files changed on the current branch.

Finds rule JSON files (`<product>/<from>-to-<to>.json`) added or modified between the
merge base with `--base` and HEAD. For each file it pins the last commit on HEAD that
touched it and computes the SHA-256 of the exact bytes at that commit.

Output is in manifest.json format, containing only the changed entries. With several
products, the output is an object keyed by product. Existing `dependencies` are kept.
Use `--write` to merge the entries into each product's manifest.json instead.

Only committed changes are used: a manifest must pin an existing commit, so uncommitted
rule files are reported and skipped.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_manifests as vm  # noqa: E402

RULE_FILE_RE = re.compile(r"^(?P<from>\d+(?:\.\d+){1,3})-to-(?P<to>\d+(?:\.\d+){1,3})\.json$")


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def git_bytes(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout


def default_base(root: Path) -> str:
    for ref in ("origin/main", "main"):
        if subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=root, capture_output=True).returncode == 0:
            return ref
    raise SystemExit("cannot find 'origin/main' or 'main'; pass --base")


def rule_path(path: str) -> tuple[str, str] | None:
    """Return (product, file) for `<product>/<from>-to-<to>.json`, else None."""
    parts = path.split("/")
    if len(parts) != 2 or parts[0].startswith(".") or not RULE_FILE_RE.match(parts[1]):
        return None
    return parts[0], parts[1]


def entry_sort_key(entry: dict) -> tuple:
    return vm.version_key(entry["toVersion"]), vm.version_key(entry["fromVersion"])


def generate(root: Path, base: str, products: set[str] | None = None,
             warn=lambda msg: print(f"WARNING: {msg}", file=sys.stderr)) -> dict[str, list[dict]]:
    merge_base = git(root, "merge-base", base, "HEAD").strip()
    changes = git(root, "diff", "--name-status", "--no-renames", merge_base, "HEAD", "--", "*.json")

    result: dict[str, list[dict]] = {}
    for line in changes.splitlines():
        status, path = line.split("\t", 1)
        parsed = rule_path(path)
        if parsed is None:
            continue
        product, name = parsed
        if products and product not in products:
            continue
        if status == "D":
            warn(f"{path} was deleted; remove its entry from {product}/{vm.MANIFEST_NAME} if it is no longer published")
            continue

        commit = git(root, "log", "-1", "--format=%H", "HEAD", "--", path).strip()
        data = git_bytes(root, "show", f"{commit}:{path}")
        report = vm.Report()
        doc = vm.load_json(data, path, report)
        if doc is not None:
            vm.validate_rule_file(product, doc, path, name, report)
        for err in report.errors:
            warn(err)

        m = RULE_FILE_RE.match(name)
        entry = {"fromVersion": m["from"], "toVersion": m["to"], "file": name,
                 "commit": commit, "sha256": hashlib.sha256(data).hexdigest()}
        existing = next((e for e in load_manifest(root, product)["rules"] if e.get("file") == name), None)
        if existing and "dependencies" in existing:
            entry["dependencies"] = existing["dependencies"]
        result.setdefault(product, []).append(entry)

    for entries in result.values():
        entries.sort(key=entry_sort_key, reverse=True)

    dirty = [line[3:] for line in git(root, "status", "--porcelain", "--untracked-files=all", "--", "*.json").splitlines()]
    for path in dirty:
        parsed = rule_path(path.strip('"'))
        if parsed and (not products or parsed[0] in products):
            warn(f"{path} has uncommitted changes and was skipped; commit it first")
    return result


def load_manifest(root: Path, product: str) -> dict:
    path = root / product / vm.MANIFEST_NAME
    if not path.is_file():
        return {"schemaVersion": vm.SCHEMA_VERSION, "rules": []}
    return json.loads(path.read_text(encoding="utf-8"))


def merge(manifest: dict, entries: list[dict]) -> dict:
    by_file = {e["file"]: e for e in entries}
    rules = [by_file.pop(r["file"], r) for r in manifest["rules"]]
    rules.extend(by_file.values())
    rules.sort(key=entry_sort_key, reverse=True)
    return {**manifest, "rules": rules}


def dumps(obj: object) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--base", help="branch to compare against (default: origin/main, else main)")
    parser.add_argument("--product", action="append", help="limit to a product (repeatable)")
    parser.add_argument("--write", action="store_true", help="merge the entries into each product's manifest.json")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    products = set(args.product) if args.product else None
    result = generate(root, args.base or default_base(root), products)
    if not result:
        print("No committed rule file changes found.", file=sys.stderr)
        return 0

    if args.write:
        for product, entries in sorted(result.items()):
            path = root / product / vm.MANIFEST_NAME
            path.write_bytes(dumps(merge(load_manifest(root, product), entries)).encode("utf-8"))
            print(f"Updated {product}/{vm.MANIFEST_NAME} ({len(entries)} entr{'y' if len(entries) == 1 else 'ies'})",
                  file=sys.stderr)
        return 0

    manifests = {p: {"schemaVersion": vm.SCHEMA_VERSION, "rules": e} for p, e in sorted(result.items())}
    sys.stdout.write(dumps(next(iter(manifests.values())) if len(manifests) == 1 else manifests))
    return 0


if __name__ == "__main__":
    sys.exit(main())
