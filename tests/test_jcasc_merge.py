"""Tests for the JCasC merge in jcasc/jcasc-apply.py. Run: python3 -m unittest discover -s tests
(needs the packages in requirements.txt)."""
import importlib.machinery
import importlib.util
import os
import shutil
import tempfile
import unittest

import yaml

HERE = os.path.dirname(__file__)
JCASC = os.path.join(HERE, "..", "jcasc")

loader = importlib.machinery.SourceFileLoader("jcasc_apply", os.path.join(JCASC, "jcasc-apply.py"))
spec = importlib.util.spec_from_loader("jcasc_apply", loader)
jcasc_apply = importlib.util.module_from_spec(spec)
loader.exec_module(jcasc_apply)


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copy(os.path.join(JCASC, "defaults.yaml"), os.path.join(self.tmp, "defaults.yaml"))

    def merge(self, customer):
        path = os.path.join(self.tmp, "customer.yaml")
        with open(path, "w") as f:
            yaml.safe_dump(customer, f)
        with open(jcasc_apply.merger(self.tmp, path)) as f:
            return yaml.safe_load(f)

    def test_defaults_use_current_attribute_names(self):
        with open(os.path.join(JCASC, "defaults.yaml")) as f:
            text = f.read()
        defaults = yaml.safe_load(text)
        self.assertNotIn("gitSCM", defaults["unclassified"])
        self.assertIn("scmGit", defaults["unclassified"])
        self.assertNotIn("manageHooks", text)
        matrix = defaults["jenkins"]["authorizationStrategy"]["globalMatrix"]
        self.assertNotIn("permissions", matrix)
        self.assertEqual(matrix["entries"], [{"user": {"name": "ciinabox", "permissions": ["Overall/Administer"]}}])

    def test_customer_gitscm_is_renamed(self):
        merged = self.merge({"unclassified": {"gitSCM": {"createAccountBasedOnEmail": True, "globalConfigName": "ci"}}})
        self.assertNotIn("gitSCM", merged["unclassified"])
        self.assertEqual(merged["unclassified"]["scmGit"], {"createAccountBasedOnEmail": True, "globalConfigName": "ci"})

    def test_customer_scmgit_wins_over_obsolete_name(self):
        merged = self.merge({"unclassified": {"gitSCM": {"globalConfigName": "old"}, "scmGit": {"globalConfigName": "new"}}})
        self.assertNotIn("gitSCM", merged["unclassified"])
        self.assertEqual(merged["unclassified"]["scmGit"]["globalConfigName"], "new")

    def test_without_customer_git_config_the_default_applies(self):
        merged = self.merge({"jenkins": {"systemMessage": "hi"}})
        self.assertEqual(merged["unclassified"]["scmGit"], {"createAccountBasedOnEmail": False})
        self.assertNotIn("gitSCM", merged["unclassified"])

    def test_customer_authorization_replaces_the_default(self):
        entries = [{"user": {"name": "someone", "permissions": ["Overall/Administer"]}}]
        merged = self.merge({"jenkins": {"authorizationStrategy": {"projectMatrix": {"entries": entries}}}})
        self.assertEqual(merged["jenkins"]["authorizationStrategy"], {"projectMatrix": {"entries": entries}})


if __name__ == "__main__":
    unittest.main()
