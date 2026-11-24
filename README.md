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

The repository contains a shared `manifest.json` at the root and product-specific ruleset files organized by product:

```text
/
├── manifest.json
├── winforms/
│   └── <version-change-ruleset>.json
├── wpf/
│   └── <version-change-ruleset>.json
├── maui/
│   └── <version-change-ruleset>.json
└── ...
```

The manifest catalogs the available rulesets, the product-version transitions they cover, and the corresponding ruleset files. Each version-change ruleset contains breaking-change information for a product migration transition.

Use the ruleset file referenced by the manifest rather than constructing file paths from product or version numbers. The repository layout and data format are intended for Telerik tooling and may evolve.

## Consumers

The manifests are primarily intended for Telerik tooling, including Telerik CLI's `migrate` command, to assist developers when upgrading Telerik UI products between versions.

Applications consuming these manifests should treat them as versioned data and should not rely on undocumented fields or repository structure.

## Contributing

This repository is maintained by Progress Software.

If you identify incorrect or missing breaking-change information, please open an issue in this repository.
