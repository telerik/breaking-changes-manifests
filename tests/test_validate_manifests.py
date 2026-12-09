import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import validate_manifests as vm  # noqa: E402

RULE = {"fromVersion": "1.0.0", "toVersion": "2.0.0", "changes": [{
    "Assembly": "A.dll", "Type": "T", "Member": "", "MemberKind": "", "ChangeKind": "TypeRemoved",
    "Old": "", "New": "", "Message": "m"}]}

ASPNETCORE_RULE = {"fromVersion": "1.0.0", "toVersion": "2.0.0", "changes": [
    {"changeType": "MemberRenamed", "surface": "HtmlHelper", "typeName": "T", "member": "Old",
     "newMember": "New", "valueMap": {"old": "New"}, "autoFixable": True},
    {"changeType": "MemberRemoved", "surface": "TagHelper", "attributeName": "color",
     "valueTypeName": "T", "member": "Old", "replacement": "New", "autoFixable": False},
    {"changeType": "TypeRemoved", "surface": "HtmlHelper", "typeName": "T", "autoFixable": False},
]}


def dump(obj) -> bytes:
    return (json.dumps(obj, indent=2) + "\n").encode()


class RepoTestCase(unittest.TestCase):
    """Builds a repo following the two-commit flow: rule commit, then manifest commit."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "ci@example.com")
        self.git("config", "user.name", "ci")
        self.git("config", "core.autocrlf", "false")
        (self.root / "p").mkdir()
        self.rule_bytes = dump(RULE)
        self.write("p/1.0.0-to-2.0.0.json", self.rule_bytes)
        self.rule_commit = self.commit("rules")
        self.entry = {"fromVersion": "1.0.0", "toVersion": "2.0.0", "file": "1.0.0-to-2.0.0.json",
                      "commit": self.rule_commit, "sha256": hashlib.sha256(self.rule_bytes).hexdigest()}
        self.write_manifest([self.entry])
        self.commit("manifest")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, rel, data: bytes):
        (self.root / rel).write_bytes(data)

    def write_manifest(self, rules):
        self.write("p/manifest.json", dump({"schemaVersion": 1, "rules": rules}))

    def commit(self, msg) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def assertErrorContains(self, report, text):
        self.assertTrue(any(text in e for e in report.errors), f"{text!r} not in {report.errors}")


class LocalTests(RepoTestCase):
    def test_valid_repository_passes(self):
        report = vm.check_local(self.root)
        self.assertEqual(report.errors, [])
        self.assertEqual(report.warnings, [])

    def test_digest_mismatch_fails(self):
        self.write_manifest([{**self.entry, "sha256": "0" * 64}])
        self.assertErrorContains(vm.check_local(self.root), "sha256 mismatch")

    def test_commit_not_containing_file_fails(self):
        (self.root / "p/1.0.0-to-2.0.0.json").unlink()
        removed = self.commit("remove rule")
        self.write_manifest([{**self.entry, "commit": removed}])
        self.assertErrorContains(vm.check_local(self.root), "does not exist at commit")

    def test_unreachable_commit_fails(self):
        self.git("checkout", "-q", "-b", "side")
        self.write("p/other.txt", b"x")
        side = self.commit("side")
        self.git("checkout", "-q", "main")
        self.write_manifest([{**self.entry, "commit": side}])
        self.assertErrorContains(vm.check_local(self.root), "not reachable from HEAD")

    def test_file_name_must_match_versions(self):
        self.write_manifest([{**self.entry, "toVersion": "3.0.0"}])
        self.assertErrorContains(vm.check_local(self.root), "does not match versions")

    def test_invalid_dependencies_fail(self):
        self.write_manifest([{**self.entry, "dependencies": [
            {"product": "p", "fromVersion": "1.0.0", "toVersion": "9.0.0"},
            {"product": "missing", "fromVersion": "1.0.0", "toVersion": "2.0.0"}]}])
        report = vm.check_local(self.root)
        self.assertErrorContains(report, "cannot depend on itself")
        self.assertErrorContains(report, "9.0.0 is not a known p version")
        self.assertErrorContains(report, "unknown product 'missing'")

    def test_changed_and_unregistered_rule_files_warn(self):
        self.write("p/1.0.0-to-2.0.0.json", dump({**RULE, "changes": []}))
        self.write("p/2.0.0-to-3.0.0.json", dump({**RULE, "fromVersion": "2.0.0", "toVersion": "3.0.0"}))
        report = vm.check_local(self.root)
        self.assertEqual(report.errors, [])
        self.assertEqual(len(report.warnings), 2)

    def add_aspnetcore_rule(self, rule):
        (self.root / "aspnetcore").mkdir()
        data = dump(rule)
        name = "1.0.0-to-2.0.0.json"
        self.write(f"aspnetcore/{name}", data)
        commit = self.commit("aspnetcore rule")
        entry = {"fromVersion": "1.0.0", "toVersion": "2.0.0", "file": name,
                 "commit": commit, "sha256": hashlib.sha256(data).hexdigest()}
        self.write("aspnetcore/manifest.json", dump({"schemaVersion": 1, "rules": [entry]}))
        self.commit("aspnetcore manifest")

    def test_aspnetcore_working_tree_and_pinned_rules_use_product_schema(self):
        self.add_aspnetcore_rule(ASPNETCORE_RULE)
        self.assertEqual(vm.check_local(self.root).errors, [])

        invalid = {**ASPNETCORE_RULE, "changes": [{**ASPNETCORE_RULE["changes"][0], "autoFixable": "true"}]}
        self.write("aspnetcore/1.0.0-to-2.0.0.json", dump(invalid))
        report = vm.check_local(self.root)
        self.assertEqual(len(report.errors), 1)
        self.assertErrorContains(report, "'autoFixable' must be a boolean")

    def test_aspnetcore_pinned_rules_are_validated_independently(self):
        invalid = {**ASPNETCORE_RULE, "changes": [{**ASPNETCORE_RULE["changes"][0], "unexpected": "x"}]}
        self.add_aspnetcore_rule(invalid)
        self.write("aspnetcore/1.0.0-to-2.0.0.json", dump(ASPNETCORE_RULE))
        report = vm.check_local(self.root)
        self.assertEqual(len(report.errors), 1)
        self.assertErrorContains(report, "unknown keys: ['unexpected']")
        self.assertIn(" @ ", report.errors[0])


class RuleSchemaTests(unittest.TestCase):
    def validate(self, product, change):
        report = vm.Report()
        vm.validate_rule_file(product, {**RULE, "changes": [change]}, "rule.json", None, report)
        return report.errors

    def test_aspnetcore_invalid_fields_fail(self):
        base = ASPNETCORE_RULE["changes"][0]
        cases = [
            ({k: v for k, v in base.items() if k != "surface"}, "missing keys: ['surface']"),
            ({**base, "surfaec": "HtmlHelper"}, "unknown keys: ['surfaec']"),
            ({**base, "typeName": 1}, "non-string values: ['typeName']"),
            ({**base, "changeType": ""}, "'changeType' must be non-empty"),
            ({**base, "autoFixable": 1}, "'autoFixable' must be a boolean"),
            ({**base, "valueMap": []}, "'valueMap' must be an object with string keys and values"),
            ({**base, "valueMap": {"old": 1}}, "'valueMap' must be an object with string keys and values"),
        ]
        for change, expected in cases:
            with self.subTest(expected=expected, change=change):
                self.assertTrue(any(expected in error for error in self.validate("aspnetcore", change)))

    def test_other_products_keep_existing_change_schema(self):
        self.assertEqual(self.validate("wpf", RULE["changes"][0]), [])
        self.assertTrue(any("missing keys" in error
                            for error in self.validate("wpf", ASPNETCORE_RULE["changes"][0])))


class RemoteTests(RepoTestCase):
    TEMPLATE = "https://host/{repository}/{ref}/{product}/{file}"

    def remote(self, responses, **kwargs):
        calls = []

        def fetch(url):
            calls.append(url)
            value = responses[url].pop(0) if isinstance(responses[url], list) else responses[url]
            if isinstance(value, Exception):
                raise value
            return value

        report = vm.check_remote(self.root, "o/r", self.TEMPLATE, fetch=fetch, sleep=lambda _: None, **kwargs)
        return report, calls

    def rule_url(self):
        return f"https://host/o/r/{self.rule_commit}/p/1.0.0-to-2.0.0.json"

    def test_pinned_url_retries_transient_404_then_passes(self):
        not_found = urllib.error.HTTPError(self.rule_url(), 404, "nf", None, None)
        report, calls = self.remote({self.rule_url(): [not_found, self.rule_bytes]})
        self.assertEqual(report.errors, [])
        self.assertEqual(len(calls), 2)

    def test_pinned_url_digest_mismatch_fails(self):
        report, _ = self.remote({self.rule_url(): b"tampered"}, attempts=2)
        self.assertErrorContains(report, "failed verification")

    def test_main_manifest_waits_for_propagation(self):
        main_url = "https://host/o/r/main/p/manifest.json"
        manifest = (self.root / "p/manifest.json").read_bytes()
        report, _ = self.remote({self.rule_url(): self.rule_bytes, main_url: [b"stale", manifest]},
                                main_ref="main")
        self.assertEqual(report.errors, [])

        report, _ = self.remote({self.rule_url(): self.rule_bytes, main_url: b"stale"},
                                main_ref="main", main_attempts=2)
        self.assertErrorContains(report, "does not serve the committed manifest")


if __name__ == "__main__":
    unittest.main()
