import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import generate_manifest_entries as gen  # noqa: E402
import validate_manifests as vm  # noqa: E402
from test_validate_manifests import ASPNETCORE_RULE, RULE, RepoTestCase, dump  # noqa: E402

DEPS = [{"product": "q", "fromVersion": "1.0.0", "toVersion": "2.0.0"}]


class GenerateTests(RepoTestCase):
    def setUp(self):
        super().setUp()
        self.write_manifest([{**self.entry, "dependencies": DEPS}])
        self.commit("deps")
        self.git("checkout", "-q", "-b", "feature")
        self.warnings = []

    def generate(self, products=None):
        return gen.generate(self.root, "main", products, warn=self.warnings.append)

    def test_new_and_modified_rule_files(self):
        modified = dump({**RULE, "changes": []})
        self.write("p/1.0.0-to-2.0.0.json", modified)
        added = dump({**RULE, "fromVersion": "2.0.0", "toVersion": "3.0.0"})
        self.write("p/2.0.0-to-3.0.0.json", added)
        commit = self.commit("rules")

        self.assertEqual(self.generate(), {"p": [
            {"fromVersion": "2.0.0", "toVersion": "3.0.0", "file": "2.0.0-to-3.0.0.json",
             "commit": commit, "sha256": hashlib.sha256(added).hexdigest()},
            {"fromVersion": "1.0.0", "toVersion": "2.0.0", "file": "1.0.0-to-2.0.0.json",
             "commit": commit, "sha256": hashlib.sha256(modified).hexdigest(), "dependencies": DEPS},
        ]})
        self.assertEqual(self.warnings, [])

    def test_pins_last_commit_touching_each_file(self):
        self.write("p/2.0.0-to-3.0.0.json", dump({**RULE, "fromVersion": "2.0.0", "toVersion": "3.0.0"}))
        self.commit("first")
        final = dump({**RULE, "fromVersion": "2.0.0", "toVersion": "3.0.0", "changes": []})
        self.write("p/2.0.0-to-3.0.0.json", final)
        last = self.commit("second")
        self.write("p/manifest.json", dump({"schemaVersion": 1, "rules": []}))
        self.commit("unrelated")

        [entry] = self.generate()["p"]
        self.assertEqual((entry["commit"], entry["sha256"]), (last, hashlib.sha256(final).hexdigest()))

    def test_uncommitted_files_are_skipped_with_warning(self):
        self.write("p/2.0.0-to-3.0.0.json", dump({**RULE, "fromVersion": "2.0.0", "toVersion": "3.0.0"}))
        self.assertEqual(self.generate(), {})
        self.assertTrue(any("uncommitted" in w for w in self.warnings), self.warnings)

    def test_aspnetcore_rule_validation_uses_product_schema(self):
        (self.root / "aspnetcore").mkdir()
        self.write("aspnetcore/1.0.0-to-2.0.0.json", dump(ASPNETCORE_RULE))
        invalid = {**ASPNETCORE_RULE, "fromVersion": "2.0.0", "toVersion": "3.0.0",
                   "changes": [{**ASPNETCORE_RULE["changes"][0], "autoFixable": "true"}]}
        self.write("aspnetcore/2.0.0-to-3.0.0.json", dump(invalid))
        self.commit("aspnetcore rules")

        self.assertEqual(len(self.generate()["aspnetcore"]), 2)
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("'autoFixable' must be a boolean", self.warnings[0])

    def test_write_merges_into_manifest_and_validates(self):
        self.write("p/2.0.0-to-3.0.0.json", dump({**RULE, "fromVersion": "2.0.0", "toVersion": "3.0.0"}))
        self.commit("rules")
        self.assertEqual(gen.main(["--root", str(self.root), "--base", "main", "--write"]), 0)

        rules = json.loads((self.root / "p/manifest.json").read_text())["rules"]
        self.assertEqual([r["file"] for r in rules], ["2.0.0-to-3.0.0.json", "1.0.0-to-2.0.0.json"])
        self.assertEqual(rules[1]["dependencies"], DEPS)
        self.commit("manifest")
        report = vm.check_local(self.root)
        # DEPS points to a product that does not exist in this fixture; everything else must pass.
        self.assertEqual([e for e in report.errors if ".dependencies" not in e], [])
        self.assertEqual(report.warnings, [])


if __name__ == "__main__":
    unittest.main()
