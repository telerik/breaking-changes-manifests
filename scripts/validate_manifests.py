#!/usr/bin/env python3
"""Validate product manifests and the rule files they pin.

Modes:
  local   Schema, semantics, paths and version metadata, plus Git checks that every
          manifest entry's pinned commit is reachable and its blob matches the
          declared SHA-256.
  remote  Fetch every pinned rule file over HTTP (GitHub Raw by default) and verify
          its SHA-256. Optionally verify the mutable main-branch manifest URL
          serves the committed manifest.

Uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
DEFAULT_REPOSITORY = "telerik/breaking-changes-manifests"
DEFAULT_URL_TEMPLATE = "https://raw.githubusercontent.com/{repository}/{ref}/{product}/{file}"

VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

MANIFEST_KEYS = {"schemaVersion", "rules"}
ENTRY_REQUIRED = {"fromVersion", "toVersion", "file", "commit", "sha256"}
ENTRY_OPTIONAL = {"dependencies"}
DEPENDENCY_KEYS = {"product", "fromVersion", "toVersion"}
RULE_KEYS = {"fromVersion", "toVersion", "changes"}
CHANGE_KEYS = {"Assembly", "Type", "Member", "MemberKind", "ChangeKind", "Old", "New", "Message"}
ASPNETCORE_CHANGE_REQUIRED = {"changeType", "surface", "autoFixable"}
ASPNETCORE_STRING_KEYS = {
    "changeType", "surface", "typeName", "member", "newMember", "tagName", "attributeName",
    "enumType", "oldEnumType", "parentComponent", "replacement", "valueTypeName",
}
ASPNETCORE_CHANGE_KEYS = ASPNETCORE_STRING_KEYS | {"autoFixable", "valueMap"}


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def error(self, where: str, msg: str) -> None:
        self.errors.append(f"{where}: {msg}")

    def warn(self, where: str, msg: str) -> None:
        self.warnings.append(f"{where}: {msg}")

    def print(self) -> None:
        gha = os.environ.get("GITHUB_ACTIONS") == "true"
        for kind, items in (("warning", self.warnings), ("error", self.errors)):
            for item in items:
                if gha:
                    where, _, msg = item.partition(": ")
                    path = where.split(" ")[0]
                    location = f" file={path}" if "/" in path else ""
                    print(f"::{kind}{location}::{item if not location else msg}")
                else:
                    print(f"{kind.upper()}: {item}")
        print(f"{len(self.errors)} error(s), {len(self.warnings)} warning(s)")


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def is_version(value: object) -> bool:
    return isinstance(value, str) and bool(VERSION_RE.match(value))


def discover_products(root: Path) -> list[str]:
    return sorted(p.name for p in root.iterdir() if p.is_dir() and (p / MANIFEST_NAME).is_file())


def load_json(data: bytes, where: str, report: Report) -> object | None:
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as ex:
        report.error(where, f"invalid JSON: {ex}")
        return None


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

class Git:
    def __init__(self, root: Path):
        self.root = root

    def _run(self, *args: str) -> int:
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True).returncode

    def is_commit(self, sha: str) -> bool:
        return self._run("cat-file", "-e", f"{sha}^{{commit}}") == 0

    def is_ancestor(self, sha: str, head: str) -> bool:
        return self._run("merge-base", "--is-ancestor", sha, head) == 0

    def read_blobs(self, specs: list[str]) -> dict[str, bytes | None]:
        """Read many `<rev>:<path>` blobs with a single `git cat-file --batch`."""
        if not specs:
            return {}
        proc = subprocess.run(
            ["git", "cat-file", "--batch"], cwd=self.root, input="\n".join(specs).encode() + b"\n",
            capture_output=True, check=True)
        out, pos, result = proc.stdout, 0, {}
        for spec in specs:
            nl = out.index(b"\n", pos)
            header = out[pos:nl].decode()
            pos = nl + 1
            if header.endswith(" missing") or header.endswith(" ambiguous"):
                result[spec] = None
                continue
            _, obj_type, size = header.split(" ")
            size = int(size)
            result[spec] = out[pos:pos + size] if obj_type == "blob" else None
            pos += size + 1
        return result


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

def validate_aspnetcore_change(change: dict, where: str, index: int, report: Report) -> None:
    missing = ASPNETCORE_CHANGE_REQUIRED - change.keys()
    extra = change.keys() - ASPNETCORE_CHANGE_KEYS
    if missing:
        report.error(where, f"changes[{index}] missing keys: {sorted(missing)}")
    if extra:
        report.error(where, f"changes[{index}] unknown keys: {sorted(extra)}")
    bad = [k for k in ASPNETCORE_STRING_KEYS & change.keys() if not isinstance(change[k], str)]
    if bad:
        report.error(where, f"changes[{index}] non-string values: {sorted(bad)}")
    for key in ("changeType", "surface"):
        if key in change and isinstance(change[key], str) and not change[key]:
            report.error(where, f"changes[{index}] {key!r} must be non-empty")
    if "autoFixable" in change and not isinstance(change["autoFixable"], bool):
        report.error(where, f"changes[{index}] 'autoFixable' must be a boolean")
    if "valueMap" in change:
        value_map = change["valueMap"]
        if not isinstance(value_map, dict) or any(
                not isinstance(k, str) or not isinstance(v, str) for k, v in value_map.items()):
            report.error(where, f"changes[{index}] 'valueMap' must be an object with string keys and values")


def validate_rule_file(product: str, doc: object, where: str, expected_name: str | None, report: Report) -> None:
    if not isinstance(doc, dict):
        report.error(where, "rule file must be a JSON object")
        return
    missing, extra = RULE_KEYS - doc.keys(), doc.keys() - RULE_KEYS
    if missing:
        report.error(where, f"missing keys: {sorted(missing)}")
    if extra:
        report.error(where, f"unknown keys: {sorted(extra)}")
    frm, to = doc.get("fromVersion"), doc.get("toVersion")
    if not is_version(frm) or not is_version(to):
        report.error(where, f"invalid fromVersion/toVersion: {frm!r} / {to!r}")
    else:
        if version_key(frm) >= version_key(to):
            report.error(where, f"fromVersion {frm} must be lower than toVersion {to}")
        if expected_name is not None and expected_name != f"{frm}-to-{to}.json":
            report.error(where, f"file name does not match content versions {frm} -> {to}")
    changes = doc.get("changes")
    if not isinstance(changes, list):
        report.error(where, "'changes' must be an array")
        return
    for i, change in enumerate(changes):
        if not isinstance(change, dict):
            report.error(where, f"changes[{i}] must be an object")
            continue
        if product == "aspnetcore":
            validate_aspnetcore_change(change, where, i, report)
            continue
        missing, extra = CHANGE_KEYS - change.keys(), change.keys() - CHANGE_KEYS
        if missing:
            report.error(where, f"changes[{i}] missing keys: {sorted(missing)}")
        if extra:
            report.error(where, f"changes[{i}] unknown keys: {sorted(extra)}")
        bad = [k for k in CHANGE_KEYS & change.keys() if not isinstance(change[k], str)]
        if bad:
            report.error(where, f"changes[{i}] non-string values: {sorted(bad)}")
        elif not change.get("Assembly") or not change.get("ChangeKind"):
            report.error(where, f"changes[{i}] 'Assembly' and 'ChangeKind' must be non-empty")


def validate_manifest_shape(product: str, doc: object, report: Report) -> list[dict]:
    """Validate manifest structure; return the entries that are structurally usable."""
    where = f"{product}/{MANIFEST_NAME}"
    if not isinstance(doc, dict):
        report.error(where, "manifest must be a JSON object")
        return []
    if doc.keys() != MANIFEST_KEYS:
        report.error(where, f"expected keys {sorted(MANIFEST_KEYS)}, got {sorted(doc.keys())}")
    if doc.get("schemaVersion") != SCHEMA_VERSION:
        report.error(where, f"unsupported schemaVersion {doc.get('schemaVersion')!r}")
    rules = doc.get("rules")
    if not isinstance(rules, list):
        report.error(where, "'rules' must be an array")
        return []

    usable, seen_files, seen_pairs = [], set(), set()
    for i, entry in enumerate(rules):
        loc = f"{where} rules[{i}]"
        if not isinstance(entry, dict):
            report.error(loc, "entry must be an object")
            continue
        missing = ENTRY_REQUIRED - entry.keys()
        extra = entry.keys() - ENTRY_REQUIRED - ENTRY_OPTIONAL
        if missing:
            report.error(loc, f"missing keys: {sorted(missing)}")
            continue
        if extra:
            report.error(loc, f"unknown keys: {sorted(extra)}")
        frm, to, name = entry["fromVersion"], entry["toVersion"], entry["file"]
        ok = True
        if not is_version(frm) or not is_version(to):
            report.error(loc, f"invalid fromVersion/toVersion: {frm!r} / {to!r}")
            ok = False
        elif version_key(frm) >= version_key(to):
            report.error(loc, f"fromVersion {frm} must be lower than toVersion {to}")
        if not isinstance(name, str) or "/" in name or "\\" in name or name.startswith(".") \
                or not name.endswith(".json") or name == MANIFEST_NAME:
            report.error(loc, f"invalid file name {name!r}")
            ok = False
        elif ok and name != f"{frm}-to-{to}.json":
            report.error(loc, f"file {name!r} does not match versions; expected '{frm}-to-{to}.json'")
        if not isinstance(entry["commit"], str) or not COMMIT_RE.match(entry["commit"]):
            report.error(loc, f"commit must be a full 40-char lowercase SHA, got {entry['commit']!r}")
            ok = False
        if not isinstance(entry["sha256"], str) or not SHA256_RE.match(entry["sha256"]):
            report.error(loc, f"sha256 must be 64 lowercase hex chars, got {entry['sha256']!r}")
            ok = False
        if isinstance(name, str) and name in seen_files:
            report.error(loc, f"duplicate file {name!r}")
        if (frm, to) in seen_pairs:
            report.error(loc, f"duplicate transition {frm} -> {to}")
        if isinstance(name, str):
            seen_files.add(name)
        if isinstance(frm, str) and isinstance(to, str):
            seen_pairs.add((frm, to))
        if ok:
            usable.append(entry)
    return usable


def validate_dependencies(product: str, manifests: dict[str, object], report: Report) -> None:
    known_versions = {
        p: {v for r in m["rules"] if isinstance(r, dict)
            for v in (r.get("fromVersion"), r.get("toVersion")) if isinstance(v, str)}
        for p, m in manifests.items() if isinstance(m, dict) and isinstance(m.get("rules"), list)
    }
    doc = manifests[product]
    if not isinstance(doc, dict) or not isinstance(doc.get("rules"), list):
        return
    for i, entry in enumerate(doc["rules"]):
        if not isinstance(entry, dict) or "dependencies" not in entry:
            continue
        loc = f"{product}/{MANIFEST_NAME} rules[{i}].dependencies"
        deps = entry["dependencies"]
        if not isinstance(deps, list):
            report.error(loc, "must be an array")
            continue
        for j, dep in enumerate(deps):
            dloc = f"{loc}[{j}]"
            if not isinstance(dep, dict) or dep.keys() != DEPENDENCY_KEYS:
                report.error(dloc, f"must be an object with keys {sorted(DEPENDENCY_KEYS)}")
                continue
            dp, frm, to = dep["product"], dep["fromVersion"], dep["toVersion"]
            if dp == product:
                report.error(dloc, "product cannot depend on itself")
            if dp not in known_versions:
                report.error(dloc, f"unknown product {dp!r}")
                continue
            if not is_version(frm) or not is_version(to):
                report.error(dloc, f"invalid fromVersion/toVersion: {frm!r} / {to!r}")
                continue
            if version_key(frm) >= version_key(to):
                report.error(dloc, f"fromVersion {frm} must be lower than toVersion {to}")
            for v in (frm, to):
                if v not in known_versions[dp]:
                    report.error(dloc, f"version {v} is not a known {dp} version")


# ---------------------------------------------------------------------------
# Local mode
# ---------------------------------------------------------------------------

def check_local(root: Path, head: str = "HEAD") -> Report:
    report = Report()
    git = Git(root)
    products = discover_products(root)
    if not products:
        report.error(str(root), "no product directories with manifest.json found")
        return report

    manifests: dict[str, object] = {}
    entries: dict[str, list[dict]] = {}
    for product in products:
        doc = load_json((root / product / MANIFEST_NAME).read_bytes(), f"{product}/{MANIFEST_NAME}", report)
        if doc is None:
            continue
        manifests[product] = doc
        entries[product] = validate_manifest_shape(product, doc, report)

    for product in manifests:
        validate_dependencies(product, manifests, report)

    # Working-tree rule files: schema + registration in the manifest.
    for product in products:
        listed = {e["file"] for e in entries.get(product, [])}
        for path in sorted((root / product).iterdir()):
            if path.name == MANIFEST_NAME or not path.is_file():
                continue
            where = f"{product}/{path.name}"
            if path.suffix != ".json":
                report.error(where, "unexpected non-JSON file in product directory")
                continue
            doc = load_json(path.read_bytes(), where, report)
            if doc is not None:
                validate_rule_file(product, doc, where, path.name, report)
            if path.name not in listed:
                report.warn(where, f"rule file is not registered in {product}/{MANIFEST_NAME}")

    # Pinned revisions: commit reachable, blob present, digest matches.
    commits = {e["commit"] for es in entries.values() for e in es}
    unreachable = set()
    for sha in sorted(commits):
        if not git.is_commit(sha):
            unreachable.add(sha)
            report.error(sha, "commit does not exist in the repository (is full history fetched?)")
        elif not git.is_ancestor(sha, head):
            unreachable.add(sha)
            report.error(sha, f"commit is not reachable from {head}; referenced commits must stay in published history")

    specs = [f"{e['commit']}:{p}/{e['file']}" for p, es in entries.items() for e in es
             if e["commit"] not in unreachable]
    blobs = git.read_blobs(specs)
    for product, es in entries.items():
        for e in es:
            if e["commit"] in unreachable:
                continue
            where = f"{product}/{MANIFEST_NAME} ({e['file']})"
            blob = blobs.get(f"{e['commit']}:{product}/{e['file']}")
            if blob is None:
                report.error(where, f"{product}/{e['file']} does not exist at commit {e['commit']}")
                continue
            digest = hashlib.sha256(blob).hexdigest()
            if digest != e["sha256"]:
                report.error(where, f"sha256 mismatch at {e['commit'][:12]}: declared {e['sha256']}, actual {digest}")
            pinned_where = f"{where} @ {e['commit'][:12]}"
            pinned = load_json(blob, pinned_where, report)
            if pinned is not None:
                validate_rule_file(product, pinned, pinned_where, e["file"], report)
            current = root / product / e["file"]
            if not current.is_file():
                report.warn(where, "file is no longer present in the working tree; pinned revision still resolves")
            elif hashlib.sha256(current.read_bytes()).hexdigest() != e["sha256"]:
                report.warn(where, "file changed since the pinned revision; update the manifest entry's commit and sha256")
    return report


# ---------------------------------------------------------------------------
# Remote mode
# ---------------------------------------------------------------------------

Fetcher = Callable[[str], bytes]


def http_fetch(url: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "breaking-changes-manifests-ci"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_with_retry(fetch: Fetcher, url: str, attempts: int, delay: float, max_delay: float = 60.0,
                     accept: Callable[[bytes], bool] = lambda _: True,
                     sleep: Callable[[float], None] = time.sleep) -> tuple[bytes | None, str]:
    """Fetch with exponential backoff. Retries transient failures (including 404 while a new
    commit propagates) and responses rejected by `accept` (e.g. stale cached content)."""
    last = ""
    for attempt in range(1, attempts + 1):
        try:
            data = fetch(url)
            if accept(data):
                return data, ""
            last = "content does not match the expected digest/bytes"
        except urllib.error.HTTPError as ex:
            last = f"HTTP {ex.code}"
            if ex.code < 500 and ex.code not in (404, 408, 429):
                return None, last
        except OSError as ex:
            last = f"{type(ex).__name__}: {ex}"
        if attempt < attempts:
            sleep(min(delay * 2 ** (attempt - 1), max_delay))
    return None, f"{last} (after {attempts} attempt(s))"


def build_url(template: str, repository: str, ref: str, product: str, file: str) -> str:
    return template.format(repository=repository, ref=ref, product=product, file=file)


def check_remote(root: Path, repository: str, template: str, fetch: Fetcher = http_fetch,
                 attempts: int = 5, delay: float = 2.0, main_ref: str | None = None,
                 main_attempts: int = 10, main_delay: float = 15.0, workers: int = 8,
                 sleep: Callable[[float], None] = time.sleep) -> Report:
    report = Report()
    jobs = []
    for product in discover_products(root):
        local_manifest = (root / product / MANIFEST_NAME).read_bytes()
        doc = load_json(local_manifest, f"{product}/{MANIFEST_NAME}", report)
        if doc is None:
            continue
        for e in validate_manifest_shape(product, doc, report):
            jobs.append((product, e, build_url(template, repository, e["commit"], product, e["file"])))
        if main_ref:
            url = build_url(template, repository, main_ref, product, MANIFEST_NAME)
            # The mutable branch URL is cached by the CDN for a few minutes; wait for propagation.
            data, err = fetch_with_retry(fetch, url, main_attempts, main_delay, sleep=sleep,
                                         accept=lambda b, expected=local_manifest: b == expected)
            if data is None:
                report.error(f"{product}/{MANIFEST_NAME}", f"{url} does not serve the committed manifest: {err}")
            else:
                print(f"OK {url}")

    def verify(job):
        product, e, url = job
        data, err = fetch_with_retry(fetch, url, attempts, delay, sleep=sleep,
                                     accept=lambda b: hashlib.sha256(b).hexdigest() == e["sha256"])
        return product, e, url, data, err

    failed = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for product, e, url, data, err in pool.map(verify, jobs):
            if data is None:
                failed += 1
                report.error(f"{product}/{MANIFEST_NAME} ({e['file']})", f"{url} failed verification: {err}")
    print(f"Verified {len(jobs) - failed}/{len(jobs)} pinned rule URLs")
    return report


def detect_repository(root: Path) -> str:
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    proc = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True)
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", proc.stdout.strip())
    return m.group(1) if m else DEFAULT_REPOSITORY


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    sub = parser.add_subparsers(dest="mode", required=True)

    local = sub.add_parser("local", help="validate schema, semantics and Git pins")
    local.add_argument("--head", default="HEAD", help="revision pinned commits must be reachable from")

    remote = sub.add_parser("remote", help="verify pinned rule URLs and digests over HTTP")
    remote.add_argument("--repository", help="owner/repo (default: $GITHUB_REPOSITORY or the origin remote)")
    remote.add_argument("--url-template", default=os.environ.get("MANIFEST_URL_TEMPLATE") or DEFAULT_URL_TEMPLATE,
                        help="URL template with {repository}, {ref}, {product}, {file} "
                             "(default: $MANIFEST_URL_TEMPLATE or GitHub Raw)")
    remote.add_argument("--main-ref", help="also verify the manifest URLs at this ref serve the committed manifests")
    remote.add_argument("--attempts", type=int, default=5)
    remote.add_argument("--delay", type=float, default=2.0, help="initial retry delay in seconds")
    remote.add_argument("--main-attempts", type=int, default=10)
    remote.add_argument("--main-delay", type=float, default=15.0)

    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.mode == "local":
        report = check_local(root, args.head)
    else:
        report = check_remote(root, args.repository or detect_repository(root), args.url_template,
                              attempts=args.attempts, delay=args.delay, main_ref=args.main_ref,
                              main_attempts=args.main_attempts, main_delay=args.main_delay)
    report.print()
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
