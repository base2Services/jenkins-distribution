"""Tests for scripts/plugin-cleanup.py. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "plugin-cleanup.py")
FAKE_JENKINS_SUPPORT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake-jenkins-support")

REGISTRY = textwrap.dedent("""\
    removed:
      - {artifactId: old-ui, removedIn: x, reason: gone, risk: ui-only}
      - {artifactId: old-lib, removedIn: x, reason: gone, risk: ui-only}
      - {artifactId: old-step, removedIn: x, reason: gone, risk: job-config, jobConfigPatterns: ["com.example.oldstep."]}
      - {artifactId: renamed, removedIn: x, reason: renamed, risk: ui-only, requiresInstalled: [new-name]}
      - {artifactId: back-again, removedIn: x, reason: gone, risk: ui-only}
    """)


def manifest(deps="", version="1.0"):
    lines = ["Manifest-Version: 1.0", f"Plugin-Version: {version}"]
    if deps:
        # Wrap like a real manifest: 72 bytes per line, continuation lines start with a space.
        header = f"Plugin-Dependencies: {deps}"
        lines.append(header[:72])
        rest = header[72:]
        while rest:
            lines.append(" " + rest[:71])
            rest = rest[71:]
    return "\r\n".join(lines) + "\r\n"


class Home:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.home = os.path.join(self.root, "home")
        self.plugins = os.path.join(self.home, "plugins")
        self.ref = os.path.join(self.root, "ref")
        os.makedirs(self.plugins)
        os.makedirs(os.path.join(self.ref, "plugins"))
        self.registry = os.path.join(self.root, "removed-plugins.yaml")
        with open(self.registry, "w") as f:
            f.write(REGISTRY)

    def plugin(self, name, deps="", disabled=False, exploded=False, shipped=False, version="1.0", marker=None):
        """A plugin in JENKINS_HOME; marker writes <name>.jpi.version_from_image, as jenkins.sh does."""
        path = os.path.join(self.plugins, name + ".jpi")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", manifest(deps, version))
        if marker:
            with open(path + ".version_from_image", "w") as f:
                f.write(marker + "\n")
        if disabled:
            open(path + ".disabled", "w").close()
        if exploded:
            os.makedirs(os.path.join(self.plugins, name, "META-INF"))
            with open(os.path.join(self.plugins, name, "META-INF", "MANIFEST.MF"), "w") as f:
                f.write(manifest(deps))
        if shipped:
            self.image_plugin(name, deps=deps, version=version)

    def image_plugin(self, name, deps="", version="1.0", override=False):
        """A plugin the image ships (REF/plugins), which jenkins.sh copies into JENKINS_HOME after the cleanup."""
        path = os.path.join(self.ref, "plugins", name + ".jpi" + (".override" if override else ""))
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", manifest(deps, version))

    def job(self, name, xml):
        """name is the job's path under JENKINS_HOME/jobs, e.g. "folder/jobs/app" or "mb/branches/main"."""
        d = os.path.join(self.home, "jobs", name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "config.xml"), "w") as f:
            f.write(xml)

    def build(self, job, number, xml):
        d = os.path.join(self.home, "jobs", job, "builds", str(number))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "build.xml"), "w") as f:
            f.write(xml)

    def run(self, version="2.580.3-b1", **env):
        e = {k: v for k, v in os.environ.items() if not k.startswith("CIINABOX_") and k not in ("JAVA_OPTS", "JENKINS_JAVA_OPTS")}
        e = {k: v for k, v in e.items() if k not in ("PLUGINS_FORCE_UPGRADE", "TRY_UPGRADE_IF_NO_MARKER")}
        e.update(JENKINS_HOME=self.home, REF=self.ref, CIINABOX_REMOVED_PLUGINS_FILE=self.registry, CIINABOX_DISTRIBUTION_VERSION=version,
                 CIINABOX_JENKINS_SUPPORT=FAKE_JENKINS_SUPPORT)
        e.update(env)
        p = subprocess.run([sys.executable, SCRIPT], env=e, capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        return p.stdout

    def exists(self, name):
        return os.path.exists(os.path.join(self.plugins, name + ".jpi"))

    def disabled(self, name):
        return os.path.exists(os.path.join(self.plugins, name + ".jpi.disabled"))

    def state(self):
        with open(os.path.join(self.home, ".ciinabox", "plugin-cleanup.json")) as f:
            return json.load(f)


class PluginCleanupTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()
        self.addCleanup(self.h.tmp.cleanup)

    def test_disable_then_remove_on_a_later_version(self):
        self.h.plugin("old-ui", exploded=True)
        for marker in (".pinned", ".version_from_image"):
            open(os.path.join(self.h.plugins, "old-ui.jpi" + marker), "w").close()
        self.h.plugin("git")
        out = self.h.run("2.580.3-b1")
        self.assertIn("disable old-ui", out)
        self.assertTrue(self.h.disabled("old-ui"))
        self.assertEqual(self.h.state()["disabled"]["old-ui"]["version"], "2.580.3-b1")

        out = self.h.run("2.580.3-b1")  # same version: stays disabled
        self.assertIn("leave old-ui disabled", out)
        self.assertTrue(self.h.exists("old-ui"))

        out = self.h.run("2.580.3-b2")
        self.assertIn("remove old-ui", out)
        self.assertFalse(self.h.exists("old-ui"))
        self.assertFalse(self.h.disabled("old-ui"))
        self.assertFalse(os.path.exists(os.path.join(self.h.plugins, "old-ui")))
        self.assertEqual([f for f in os.listdir(self.h.plugins) if f.startswith("old-ui")], [])
        self.assertNotIn("old-ui", self.h.state()["disabled"])
        self.assertTrue(self.h.exists("git"))

    def test_snapshot_never_removes(self):
        self.h.plugin("old-ui")
        self.h.run("snapshot_master-1111111")
        out = self.h.run("snapshot_feature-x-2222222")
        self.assertIn("leave old-ui disabled", out)
        self.assertTrue(self.h.exists("old-ui"))

    def test_disabled_by_a_snapshot_is_removed_after_the_next_release(self):
        self.h.plugin("old-ui")
        self.h.run("snapshot_master-1111111")
        out = self.h.run("2.580.3-b1")  # first release to see it: counts as the disabling release
        self.assertIn("leave old-ui disabled: disabled in snapshot_master-1111111; removal on a release after 2.580.3-b1", out)
        self.assertTrue(self.h.exists("old-ui"))
        self.assertEqual(self.h.state()["disabled"]["old-ui"]["version"], "2.580.3-b1")
        self.h.run("snapshot_master-3333333")
        self.assertTrue(self.h.exists("old-ui"))
        out = self.h.run("2.580.3-b2")
        self.assertIn("remove old-ui", out)
        self.assertFalse(self.h.exists("old-ui"))

    def test_rollback_to_an_older_release_never_removes(self):
        self.h.plugin("old-ui")
        self.h.run("2.580.3-b2")
        out = self.h.run("2.580.3-b1")
        self.assertIn("leave old-ui disabled: 2.580.3-b1 is older than 2.580.3-b2", out)
        self.assertTrue(self.h.exists("old-ui"))
        self.assertEqual(self.h.state()["disabled"]["old-ui"]["version"], "2.580.3-b2")

    def test_releases_compare_numerically(self):
        for older, newer in (("2.580.9-b1", "2.580.10-b1"), ("2.580.3-b9", "2.580.3-b10"), ("2.249.1.2-b5", "2.580.3-b1")):
            h = Home()
            self.addCleanup(h.tmp.cleanup)
            h.plugin("old-ui")
            h.run(newer)
            h.run(older)
            self.assertTrue(h.exists("old-ui"), f"{older} after {newer} removed it")
            h.run(newer)
            self.assertTrue(h.exists("old-ui"), f"{newer} again removed it")
            h2 = Home()
            self.addCleanup(h2.tmp.cleanup)
            h2.plugin("old-ui")
            h2.run(older)
            h2.run(newer)
            self.assertFalse(h2.exists("old-ui"), f"{newer} after {older} didn't remove it")

    def test_unknown_version_never_removes(self):
        self.h.plugin("old-ui")
        self.h.run("")
        out = self.h.run("")
        self.assertIn("leave old-ui disabled", out)
        self.assertTrue(self.h.exists("old-ui"))

    def test_keep_setting_from_env_and_java_opts(self):
        self.h.plugin("old-ui")
        self.h.plugin("old-lib")
        out = self.h.run(CIINABOX_KEEP_PLUGINS="old-ui", JAVA_OPTS="-Xmx1g -Dciinabox.pluginCleanup.keep=old-lib")
        self.assertFalse(self.h.disabled("old-ui"))  # env wins over JAVA_OPTS for the same setting
        self.assertTrue(self.h.disabled("old-lib"))
        self.assertIn("keep old-ui: in the keep setting", out)

        h = Home()
        self.addCleanup(h.tmp.cleanup)
        h.plugin("old-lib")
        out = h.run(JAVA_OPTS="-Dfoo=bar -Dciinabox.pluginCleanup.keep=old-lib,other")
        self.assertFalse(h.disabled("old-lib"))
        self.assertIn("keep old-lib: in the keep setting", out)

    def test_job_config_usage_keeps_plugin(self):
        self.h.plugin("old-step")
        self.h.job("app", "<project><publishers><com.example.oldstep.Publisher/></publishers></project>")
        out = self.h.run()
        self.assertIn("keep old-step: still in use", out)
        self.assertIn("jobs/app/config.xml", out)
        self.assertFalse(self.h.disabled("old-step"))

    def test_job_config_without_usage_is_disabled(self):
        self.h.plugin("old-step")
        self.h.job("app", "<project><builders/></project>")
        self.h.build("app", 1, "<build/>")
        self.h.run()
        self.assertTrue(self.h.disabled("old-step"))

    def test_pipeline_step_in_a_recent_build_keeps_plugin(self):
        # A Jenkinsfile's step isn't in config.xml; the build records its action
        self.h.plugin("old-step")
        self.h.job("mb", "<org.jenkinsci.plugins.workflow.multibranch.WorkflowMultiBranchProject/>")
        self.h.job("mb/branches/main", "<flow-definition><definition class='SCMBinder'/></flow-definition>")
        for n in range(1, 4):
            self.h.build("mb/branches/main", n, "<flow-build><actions/></flow-build>")
        self.h.build("mb/branches/main", 4, "<flow-build><actions><com.example.oldstep.BuildAction/></actions></flow-build>")
        out = self.h.run()
        self.assertIn("keep old-step: still in use", out)
        self.assertIn("jobs/mb/branches/main/builds/4/build.xml", out)
        self.assertFalse(self.h.disabled("old-step"))

    def test_only_the_latest_builds_are_read(self):
        self.h.plugin("old-step")
        self.h.job("app", "<project/>")
        self.h.build("app", 1, "<build><com.example.oldstep.BuildAction/></build>")  # 6 builds ago
        for n in range(2, 7):
            self.h.build("app", n, "<build/>")
        os.symlink("6", os.path.join(self.h.home, "jobs", "app", "builds", "lastSuccessfulBuild"))
        self.h.run()
        self.assertTrue(self.h.disabled("old-step"))

    def test_jobs_named_builds_or_workspace_are_read(self):
        self.h.plugin("old-step")
        self.h.job("folder", "<com.cloudbees.hudson.plugins.folder.Folder/>")
        self.h.job("folder/jobs/builds", "<project><com.example.oldstep.Publisher/></project>")
        out = self.h.run()
        self.assertIn("jobs/folder/jobs/builds/config.xml", out)
        self.assertFalse(self.h.disabled("old-step"))

    def test_required_by_enabled_plugin_is_kept(self):
        self.h.plugin("old-lib")
        self.h.plugin("customer-thing", deps="old-lib:1.0,other-optional:2.0;resolution:=optional")
        out = self.h.run()
        self.assertIn("keep old-lib: required by customer-thing", out)
        self.assertFalse(self.h.disabled("old-lib"))

    def test_optional_dependency_does_not_keep(self):
        self.h.plugin("old-lib")
        self.h.plugin("customer-thing", deps="old-lib:1.0;resolution:=optional")
        self.h.run()
        self.assertTrue(self.h.disabled("old-lib"))

    def test_chain_of_candidates_is_disabled_together(self):
        self.h.plugin("old-lib")
        self.h.plugin("old-ui", deps="old-lib:1.0")
        self.h.run()
        self.assertTrue(self.h.disabled("old-lib"))
        self.assertTrue(self.h.disabled("old-ui"))

    def test_wrapped_manifest_dependencies(self):
        long_deps = ",".join(f"some-long-plugin-name-{i}:1.{i}" for i in range(6)) + ",old-lib:3.0"
        self.h.plugin("old-lib")
        self.h.plugin("customer-thing", deps=long_deps, exploded=True)
        out = self.h.run()
        self.assertIn("keep old-lib: required by customer-thing", out)

    # jenkins.sh copies the image's plugins over JENKINS_HOME's after the cleanup: a dependency only the old
    # copy has doesn't keep a plugin when that copy is about to be replaced.
    def upgraded(self, marker="1.0", container="1.0", image="2.0", override=False):
        self.h.plugin("old-lib")
        self.h.plugin("shipped-thing", deps="old-lib:1.0", version=container, marker=marker)
        self.h.image_plugin("shipped-thing", version=image, override=override)

    def test_dependency_of_an_old_copy_jenkins_sh_upgrades_does_not_keep(self):
        self.upgraded()
        out = self.h.run()
        self.assertNotIn("keep old-lib", out)
        self.assertTrue(self.h.disabled("old-lib"))

    def test_same_version_in_the_image_is_not_copied(self):
        self.h.plugin("old-lib")
        self.h.plugin("shipped-thing", deps="old-lib:1.0", version="1.0", marker="1.0")
        self.h.image_plugin("shipped-thing", deps="old-lib:1.0", version="1.0")
        self.assertIn("keep old-lib: required by shipped-thing", self.h.run())

    def test_installed_copy_newer_than_the_image_is_kept(self):
        self.upgraded(container="3.0", image="2.0")
        self.assertIn("keep old-lib: required by shipped-thing", self.h.run())

    def test_hand_upgraded_copy_is_kept_unless_force_upgrade(self):
        self.upgraded(marker="1.0", container="1.5", image="2.0")
        self.assertIn("keep old-lib: required by shipped-thing", self.h.run())
        self.h.run(PLUGINS_FORCE_UPGRADE="true")
        self.assertTrue(self.h.disabled("old-lib"))

    def test_no_marker_needs_try_upgrade(self):
        self.upgraded(marker=None)
        self.assertIn("keep old-lib: required by shipped-thing", self.h.run())
        self.h.run(TRY_UPGRADE_IF_NO_MARKER="true")
        self.assertTrue(self.h.disabled("old-lib"))

    def test_override_always_replaces(self):
        self.upgraded(container="3.0", image="2.0", override=True)
        self.h.run()
        self.assertTrue(self.h.disabled("old-lib"))

    def test_without_version_lt_both_manifests_count(self):
        self.upgraded()
        out = self.h.run(CIINABOX_JENKINS_SUPPORT="/nonexistent/jenkins-support")
        self.assertIn("keep old-lib: required by shipped-thing", out)

    def test_plugin_the_image_adds_keeps_its_dependencies(self):
        self.h.plugin("old-lib")
        self.h.image_plugin("new-thing", deps="old-lib:1.0")
        self.assertIn("keep old-lib: required by new-thing", self.h.run())

    def test_shipped_again_is_kept(self):
        self.h.plugin("back-again", shipped=True)
        out = self.h.run()
        self.assertIn("keep back-again: the current image ships it", out)
        self.assertFalse(self.h.disabled("back-again"))

    def test_requires_installed(self):
        self.h.plugin("renamed")
        out = self.h.run()
        self.assertIn("keep renamed: needs new-name installed and enabled first", out)
        self.h.plugin("new-name")
        self.h.run()
        self.assertTrue(self.h.disabled("renamed"))

    def test_reenabled_by_hand_is_left_alone(self):
        self.h.plugin("old-ui")
        self.h.run("2.580.3-b1")
        os.remove(os.path.join(self.h.plugins, "old-ui.jpi.disabled"))
        out = self.h.run("2.580.3-b2")
        self.assertIn("keep old-ui: re-enabled by hand", out)
        self.assertTrue(self.h.exists("old-ui"))
        self.assertFalse(self.h.disabled("old-ui"))

    def test_already_disabled_is_adopted(self):
        self.h.plugin("old-ui", disabled=True)
        out = self.h.run("2.580.3-b1")
        self.assertIn("adopt old-ui", out)
        self.h.run("2.580.3-b2")
        self.assertFalse(self.h.exists("old-ui"))

    def test_dry_run_changes_nothing(self):
        self.h.plugin("old-ui")
        out = self.h.run(CIINABOX_PLUGIN_CLEANUP="dry-run")
        self.assertIn("would disable old-ui", out)
        self.assertFalse(self.h.disabled("old-ui"))
        self.assertFalse(os.path.exists(os.path.join(self.h.home, ".ciinabox")))

    def test_off(self):
        self.h.plugin("old-ui")
        out = self.h.run(JAVA_OPTS="-Dciinabox.pluginCleanup=off")
        self.assertIn("off", out)
        self.assertFalse(self.h.disabled("old-ui"))

    def test_remove_setting_for_customer_installed_plugin(self):
        self.h.plugin("customer-thing")
        self.h.run("2.580.3-b1", CIINABOX_REMOVE_PLUGINS="customer-thing")
        self.assertTrue(self.h.disabled("customer-thing"))
        self.h.run("2.580.3-b2", CIINABOX_REMOVE_PLUGINS="customer-thing")
        self.assertFalse(self.h.exists("customer-thing"))

    def test_new_controller_without_plugins_dir(self):
        os.rmdir(self.h.plugins)
        out = self.h.run()
        self.assertIn("nothing to do", out)

    def test_errors_never_block_startup(self):
        self.h.plugin("old-ui")
        with open(self.h.registry, "w") as f:
            f.write("removed: [unclosed")
        out = self.h.run()
        self.assertIn("error, skipping cleanup", out)
        self.assertFalse(self.h.disabled("old-ui"))


if __name__ == "__main__":
    unittest.main()
