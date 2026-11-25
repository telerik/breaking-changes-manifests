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

## Consumers

The manifests are primarily intended for Telerik tooling, including Telerik CLI's `migrate` command, to assist developers when upgrading Telerik UI products between versions.

Applications consuming these manifests should treat them as versioned data and should not rely on undocumented fields or repository structure.

## Contributing

This repository is maintained by Progress Software.

If you identify incorrect or missing breaking-change information, please open an issue in this repository.
