# Telerik Breaking Changes Manifests

This repository contains breaking-changes manifests for Telerik UI products.

The manifests provide machine-readable information about breaking changes between product versions and are used by Telerik tooling to assist with product upgrades and migration scenarios.

## Why This Repository Exists

Breaking-change information evolves independently from the tools that consume it.

Hosting the manifests separately allows Telerik to:

- Publish new or updated breaking-change information without releasing a new version of the consuming tool.
- Maintain product-specific rulesets in a central location.
- Allow tooling to retrieve the latest available rulesets when performing migration analysis.

## Repository Structure

Each product has a catalog and version-transition ruleset files:

```text
/
├── dpl/
│   ├── manifest.json
│   └── <fromVersion>-to-<toVersion>.json
├── winforms/
│   ├── manifest.json
│   └── <version-change-ruleset>.json
├── wpf/
│   ├── manifest.json
│   └── <version-change-ruleset>.json
├── maui/
│   ├── manifest.json
│   └── <version-change-ruleset>.json
```

Each manifest describes its product's available transitions. Resolve each entry's `file` relative to the product directory. The file names omit the product directory prefix; a repository-root-relative URL must include that prefix.

## Catalog format

Each `manifest.json` is a JSON object with a `schemaVersion` and a `rules`
array. For example:

```json
{
  "schemaVersion": 1,
  "rules": [
    {
      "fromVersion": "15.0.0",
      "toVersion": "16.0.0",
      "file": "15.0.0-to-16.0.0.json",
      "commit": "b041c75dd10bc85dd609c16d1df43cb90c241a83",
      "sha256": "0839dd0471b57256b384cd8f8c7bdb1cc98a122341108709d84b85b594ce0f22",
      "dependencies": [
        {
          "product": "dpl",
          "fromVersion": "2026.3.810",
          "toVersion": "2026.4.1109"
        }
      ]
    }
  ]
}
```

The manifest catalogs the available rulesets, the product-version transitions they cover, and the corresponding ruleset files. Each version-change ruleset contains breaking-change information for a product migration transition.

## Publishing

Commit rule files first, then calculate their SHA-256 digests and update the affected manifest entries with the full commit SHA and digest. Commit the manifest separately so it references an existing Git commit. Git history pins each file revision; unchanged entries can retain their existing commit SHAs.

[`scripts/generate_manifest_entries.py`](scripts/generate_manifest_entries.py) automates the digest step. It finds rule files added or modified on the current branch (compared with the merge base of `origin/main`, or `--base <ref>`), pins each to the last commit on `HEAD` that touched it, and computes the SHA-256 of the file's bytes at that commit. Existing `dependencies` are kept; add or edit them by hand for new entries. Uncommitted rule files are skipped with a warning.

```text
python scripts/generate_manifest_entries.py                  # print changed entries in manifest.json format
python scripts/generate_manifest_entries.py --product wpf    # limit to one product
python scripts/generate_manifest_entries.py --write          # merge entries into each product's manifest.json
```

With several products, the printed output is an object keyed by product name.

## Validation (CI)

[`.github/workflows/validate-manifests.yml`](.github/workflows/validate-manifests.yml) runs on pull requests, pushes to `main`, daily, and on demand. It uses [`scripts/validate_manifests.py`](scripts/validate_manifests.py) (Python 3.10+, standard library only):

```text
python scripts/validate_manifests.py local                    # schema, semantics, paths, versions, Git pins
python scripts/validate_manifests.py remote                   # pinned rule URLs resolve and match sha256
python scripts/validate_manifests.py remote --main-ref main   # also: main manifest URLs serve the committed manifests
python -m unittest discover -s tests                          # validator tests
```

- `local` fails if a manifest or rule file is malformed, if `file` does not equal `<fromVersion>-to-<toVersion>.json`, if a dependency references an unknown product or version, or if a pinned `commit` is missing, unreachable from `HEAD`, lacks the file, or has bytes that do not match `sha256`. It warns (does not fail) when a rule file is not yet registered or has changed since its pinned revision, which is expected between the rule commit and the manifest commit.
- Rule files share the same version-transition structure, but ASP.NET Core change records use their own field names and types. Local validation applies the product's change-record schema to both working-tree and pinned rule files.
- `remote` fetches `https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{product}/{file}` for every entry, retrying transient errors and propagation delays. On `main` it also waits for `.../main/{product}/manifest.json` to serve the committed manifest.
- The URL template is configurable with `--url-template` or the `MANIFEST_URL_TEMPLATE` environment variable / repository variable, using the `{repository}`, `{ref}`, `{product}`, and `{file}` placeholders.
- Pinned commits must stay reachable: do not force-push or rewrite `main`, and merge PRs with merge commits so rule commits referenced by the manifest keep their SHAs.

## Consumers

The manifests are primarily intended for Telerik tooling, including Telerik CLI's `migrate` command, to assist developers when upgrading Telerik UI products between versions.

Applications consuming these manifests should treat them as versioned data and should not rely on undocumented fields or repository structure.

## Contributing

This repository is maintained by Progress Software.

If you identify incorrect or missing breaking-change information, please open an issue in this repository.
