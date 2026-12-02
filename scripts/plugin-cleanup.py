#!/usr/bin/env python3
"""Disable, then remove, plugins the distribution no longer ships.

Runs from ciinabox-entrypoint before jenkins.sh, so Jenkins hasn't loaded any plugin yet.

Jenkins keeps every plugin it ever installed in JENKINS_HOME/plugins. When a plugin is dropped from
plugins.yaml, existing controllers keep loading their old copy. For each plugin in removed-plugins.yaml
(plus any listed in the `remove` setting) this script:

  1. disables it (writes <name>.jpi.disabled) and records the distribution version it did so in, then
  2. removes it, if it's still disabled, on a start with a later release (CIINABOX_DISTRIBUTION_VERSION
     such as 2.580.3-b2). Snapshot builds and unset versions only disable; going back to an older
     release doesn't remove. A plugin disabled by a snapshot is removed on the release after the first
     release that sees it disabled.

A plugin is kept, and the reason logged, when:
  - the current image ships it again (it's in the image's reference plugins),
  - it's in the `keep` setting,
  - a plugin that stays enabled requires it (non-optional dependency),
  - a plugin it needs to be replaced by (requiresInstalled) isn't installed,
  - it's risk `job-config` and a job, node or top-level config, or one of a job's latest build records
    (Pipeline steps called from a Jenkinsfile), refers to it (jobConfigPatterns),
  - someone re-enabled it by hand after this script disabled it.

Settings, from the environment or from JAVA_OPTS system properties (ciinabox.yaml can set
jenkins.java_opts, but not arbitrary environment variables). The environment wins.

  CIINABOX_PLUGIN_CLEANUP  / -Dciinabox.pluginCleanup=         auto (default) | dry-run | off
  CIINABOX_KEEP_PLUGINS    / -Dciinabox.pluginCleanup.keep=    comma-separated plugins never to touch
  CIINABOX_REMOVE_PLUGINS  / -Dciinabox.pluginCleanup.remove=  comma-separated extra plugins to retire,
                                                               for plugins a customer installed by hand

Never stops Jenkins starting: any error is logged and the script exits 0.
"""
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import zipfile

LOG_PREFIX = "ciinabox-plugin-cleanup:"
JENKINS_SUPPORT = os.environ.get("CIINABOX_JENKINS_SUPPORT", "/usr/local/bin/jenkins-support")
REGISTRY = os.environ.get("CIINABOX_REMOVED_PLUGINS_FILE", "/usr/share/ciinabox/removed-plugins.yaml")
STATE_NAME = os.path.join(".ciinabox", "plugin-cleanup.json")
PLUGIN_SUFFIXES = (".jpi", ".hpi")


def log(msg):
    print(f"{LOG_PREFIX} {msg}", flush=True)


def setting(env_name, prop_name, default=""):
    if os.environ.get(env_name):
        return os.environ[env_name].strip()
    opts = f"{os.environ.get('JAVA_OPTS', '')} {os.environ.get('JENKINS_JAVA_OPTS', '')}"
    try:
        tokens = shlex.split(opts)
    except ValueError:
        tokens = opts.split()
    for tok in tokens:
        if tok.startswith(f"-D{prop_name}="):
            return tok.split("=", 1)[1].strip()
    return default


RELEASE = re.compile(r"^(\d+(?:\.\d+)+)-b(\d+)$")


def release(version):
    """(core, build) for a distribution release such as 2.580.3-b1, comparable in release order; None for
    anything else (snapshot_<branch>-<sha>, an unset version), which never triggers a removal."""
    m = RELEASE.match(version or "")
    if not m:
        return None
    return tuple(int(p) for p in m.group(1).split(".")), int(m.group(2))


def csv(value):
    return {v.strip() for v in value.split(",") if v.strip()}


def load_registry(path):
    import yaml  # pyyaml ships in the image (requirements.txt)

    with open(path) as f:
        data = yaml.safe_load(f) or {}
    return {e["artifactId"]: e for e in data.get("removed", [])}


def plugin_file(plugins_dir, name):
    for suffix in PLUGIN_SUFFIXES:
        p = os.path.join(plugins_dir, name + suffix)
        if os.path.exists(p):
            return p
    return None


def installed_plugins(plugins_dir):
    names = {}
    for entry in os.listdir(plugins_dir):
        for suffix in PLUGIN_SUFFIXES:
            if entry.endswith(suffix):
                names[entry[: -len(suffix)]] = os.path.join(plugins_dir, entry)
    return names


def is_disabled(path):
    return os.path.exists(path + ".disabled")


def read_manifest(plugins_dir, name, path):
    """Return the plugin's MANIFEST.MF text, from the unpacked folder or the archive."""
    exploded = os.path.join(plugins_dir, name, "META-INF", "MANIFEST.MF")
    try:
        if os.path.exists(exploded):
            with open(exploded, encoding="utf-8", errors="replace") as f:
                return f.read()
        with zipfile.ZipFile(path) as z:
            return z.read("META-INF/MANIFEST.MF").decode("utf-8", errors="replace")
    except Exception as e:  # unreadable plugin: treat as having no dependencies
        log(f"warning: can't read the manifest of {name}: {e}")
        return ""


def reference_plugins(ref_plugins):
    """{name: path} of the image's plugins; <name>.jpi.override wins over <name>.jpi, as in jenkins.sh."""
    found = {}
    if os.path.isdir(ref_plugins):
        for entry in sorted(os.listdir(ref_plugins)):
            for suffix in PLUGIN_SUFFIXES:
                for override in ("", ".override"):
                    if entry.endswith(suffix + override):
                        name = entry[: -len(suffix + override)]
                        if override or name not in found:
                            found[name] = os.path.join(ref_plugins, entry)
    return found


def manifest_value(manifest, key):
    unfolded = re.sub(r"\r?\n ", "", manifest)
    for line in unfolded.splitlines():
        if line.startswith(key + ":"):
            return line.split(":", 1)[1].strip()
    return ""


def versions_lt(pairs):
    """{(a, b): a < b} by the image's own versionLT (jenkins-support), which jenkins.sh uses to decide
    whether to upgrade a plugin. None if it can't be run."""
    pairs = sorted(set(pairs))
    if not pairs:
        return {}
    if not os.path.isfile(JENKINS_SUPPORT):
        return None
    script = '. "$1"; while read -r a b; do if versionLT "$a" "$b"; then echo 1; else echo 0; fi; done'
    try:
        out = subprocess.run(["bash", "-c", script, "versions_lt", JENKINS_SUPPORT], input="".join(f"{a} {b}\n" for a, b in pairs),
                             capture_output=True, text=True, check=True, timeout=120).stdout.split()
    except (OSError, subprocess.SubprocessError) as e:
        log(f"warning: can't compare plugin versions with {JENKINS_SUPPORT}: {e}")
        return None
    if len(out) != len(pairs):
        log(f"warning: {JENKINS_SUPPORT} versionLT gave {len(out)} answers for {len(pairs)} comparisons")
        return None
    return {pair: answer == "1" for pair, answer in zip(pairs, out)}


def jenkins_sh_replaces(home_path, container, image, is_override, lt):
    """Whether jenkins.sh's copy_reference_file will replace JENKINS_HOME's copy with the image's: the same
    rules, from the .version_from_image marker, PLUGINS_FORCE_UPGRADE and TRY_UPGRADE_IF_NO_MARKER.
    None when it can't tell (no versions, or versionLT unavailable)."""
    if is_override:
        return True
    if not container or not image:
        return None

    def less(a, b):
        return lt.get((a, b)) if lt is not None and a and b else None

    marker_path = home_path + ".version_from_image"
    if os.path.exists(marker_path):
        with open(marker_path) as f:
            marker = f.read().strip()
        hand_upgraded = less(marker, container)
        if hand_upgraded is None:
            return None
        if hand_upgraded:  # upgraded by hand since the image installed it
            older = less(container, image)
            return None if older is None else older and bool(os.environ.get("PLUGINS_FORCE_UPGRADE"))
    elif not os.environ.get("TRY_UPGRADE_IF_NO_MARKER"):
        return False
    if image == container:
        return False
    newer_installed = less(image, container)
    return None if newer_installed is None else not newer_installed


def loaded_dependencies(plugins_dir, installed, ref):
    """{name: required plugins} for each plugin Jenkins will load after jenkins.sh copies the image's
    plugins in: from the image's manifest where jenkins.sh will replace or install the plugin, from
    JENKINS_HOME's where it won't, and from both where that can't be told."""
    home_manifests = {n: read_manifest(plugins_dir, n, p) for n, p in installed.items()}
    ref_manifests = {n: read_manifest(os.path.dirname(p), n, p) for n, p in ref.items()}
    versions = {}
    pairs = []
    for name in set(installed) & set(ref):
        home_path = os.path.join(plugins_dir, name + ".jpi")
        container = manifest_value(home_manifests[name], "Plugin-Version")
        image = manifest_value(ref_manifests[name], "Plugin-Version")
        marker = ""
        if os.path.exists(home_path + ".version_from_image"):
            with open(home_path + ".version_from_image") as f:
                marker = f.read().strip()
        versions[name] = (home_path, container, image)
        if container and image:
            pairs += [(marker, container), (container, image), (image, container)] if marker else [(container, image), (image, container)]
    lt = versions_lt(pairs) if pairs else {}

    deps = {}
    for name in set(installed) | set(ref):
        if name not in installed:
            deps[name] = required_dependencies(ref_manifests[name])
            continue
        home_deps = required_dependencies(home_manifests[name])
        if name not in ref:
            deps[name] = home_deps
            continue
        home_path, container, image = versions[name]
        # jenkins.sh only manages <name>.jpi; a hand-installed <name>.hpi stays as it is
        replaced = jenkins_sh_replaces(home_path, container, image, ref[name].endswith(".override"), lt) if installed[name] == home_path else False
        ref_deps = required_dependencies(ref_manifests[name])
        deps[name] = ref_deps if replaced else home_deps if replaced is False else home_deps | ref_deps
    return deps


def required_dependencies(manifest):
    # Manifest lines wrap at 72 bytes; a continuation line starts with one space.
    unfolded = re.sub(r"\r?\n ", "", manifest)
    for line in unfolded.splitlines():
        if line.startswith("Plugin-Dependencies:"):
            deps = set()
            for item in line.split(":", 1)[1].split(","):
                item = item.strip()
                if not item or "resolution:=optional" in item:
                    continue
                deps.add(item.split(":", 1)[0].strip())
            return deps
    return set()


# Pipeline jobs call a plugin's steps from a Jenkinsfile, which isn't in config.xml, but the build records
# the step's action (e.g. JacocoBuildAction) in build.xml. Read that many of each job's latest builds.
RECENT_BUILDS = 5


def recent_build_records(builds_dir, count):
    try:
        numbers = sorted((int(e.name) for e in os.scandir(builds_dir) if e.name.isdigit() and e.is_dir(follow_symlinks=False)), reverse=True)
    except OSError:
        return
    for n in numbers[:count]:
        record = os.path.join(builds_dir, str(n), "build.xml")
        if os.path.isfile(record):
            yield record


def usage_files(home, recent_builds=RECENT_BUILDS):
    """Files that show what's in use: top-level *.xml, every job, folder and node config.xml, and the
    build.xml of each job's latest builds. Walked once; build records beyond those are never read."""
    files = [os.path.join(home, e) for e in sorted(os.listdir(home)) if e.endswith(".xml")]
    for top in ("jobs", "nodes"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(home, top)):
            if "config.xml" not in filenames:
                continue  # a jobs/ or branches/ container: its subfolders are jobs, whatever their names
            files.append(os.path.join(dirpath, "config.xml"))
            # In a job's own folder, builds/ holds build records and workspace*/ is never configuration
            if "builds" in dirnames:
                files.extend(recent_build_records(os.path.join(dirpath, "builds"), recent_builds))
            dirnames[:] = [d for d in dirnames if d != "builds" and not d.startswith("workspace")]
    return files


def find_usage(files, patterns):
    """Return {pattern: (count, first file)} for patterns found in the usage files."""
    hits = {}
    if not patterns:
        return hits
    encoded = [(p, p.encode()) for p in patterns]
    for path in files:
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            continue
        for p, b in encoded:
            if b in data:
                count, first = hits.get(p, (0, path))
                hits[p] = (count + 1, first)
    return hits


def remove_plugin(plugins_dir, name, path):
    for p in (path, path + ".disabled", path + ".pinned", path + ".version_from_image", os.path.join(plugins_dir, name + ".bak")):
        if os.path.lexists(p):
            os.remove(p)
    exploded = os.path.join(plugins_dir, name)
    if os.path.isdir(exploded):
        shutil.rmtree(exploded)


def run():
    mode = setting("CIINABOX_PLUGIN_CLEANUP", "ciinabox.pluginCleanup", "auto").lower()
    if mode == "off":
        log("off (CIINABOX_PLUGIN_CLEANUP / -Dciinabox.pluginCleanup)")
        return
    if mode not in ("auto", "dry-run"):
        log(f"unknown mode '{mode}', using dry-run")
        mode = "dry-run"
    dry = mode == "dry-run"
    keep = csv(setting("CIINABOX_KEEP_PLUGINS", "ciinabox.pluginCleanup.keep"))
    extra = csv(setting("CIINABOX_REMOVE_PLUGINS", "ciinabox.pluginCleanup.remove"))

    home = os.environ.get("JENKINS_HOME", "/var/jenkins_home")
    plugins_dir = os.path.join(home, "plugins")
    ref_plugins = os.path.join(os.environ.get("REF", "/usr/share/jenkins/ref"), "plugins")
    version = os.environ.get("CIINABOX_DISTRIBUTION_VERSION", "")
    if not os.path.isdir(plugins_dir):
        log(f"no {plugins_dir} yet (new controller), nothing to do")
        return

    registry = load_registry(REGISTRY)
    for name in extra:
        registry.setdefault(name, {"artifactId": name, "reason": "listed in the remove setting", "risk": "job-config", "jobConfigPatterns": []})

    state_path = os.path.join(home, STATE_NAME)
    state = {}
    if os.path.exists(state_path):
        with open(state_path) as f:
            state = json.load(f)
    disabled_by_us = state.setdefault("disabled", {})

    installed = installed_plugins(plugins_dir)
    ref = reference_plugins(ref_plugins)
    shipped = set(ref)
    log(f"mode={mode} version={version or 'unknown'} installed={len(installed)} listed={len(registry)} keep={sorted(keep) or '-'}")

    # Candidates: listed, installed, and not kept for a simple reason.
    candidates = {}
    files = None  # usage_files(), read once and only if a job-config entry is installed
    for name, entry in sorted(registry.items()):
        path = installed.get(name)
        if not path:
            disabled_by_us.pop(name, None)
            continue
        if name in shipped:
            log(f"keep {name}: the current image ships it")
            continue
        if name in keep:
            log(f"keep {name}: in the keep setting")
            continue
        missing = [r for r in entry.get("requiresInstalled", []) if r not in installed or is_disabled(installed[r])]
        if missing:
            log(f"keep {name}: needs {', '.join(missing)} installed and enabled first")
            continue
        if name in disabled_by_us and not is_disabled(path):
            log(f"keep {name}: re-enabled by hand after being disabled on {disabled_by_us[name]['at']}; add it to the keep setting to silence this")
            continue
        if entry.get("risk") == "job-config":
            if files is None:
                files = usage_files(home)
            hits = find_usage(files, entry.get("jobConfigPatterns", []))
            if hits:
                desc = "; ".join(f"'{p}' in {c} file(s), e.g. {os.path.relpath(f, home)}" for p, (c, f) in hits.items())
                log(f"keep {name}: still in use ({desc})")
                continue
        candidates[name] = path

    # A candidate stays if an installed plugin that stays enabled requires it. Repeat until stable,
    # because keeping one candidate can keep the plugins it requires.
    # Read the manifests of the versions Jenkins will load: jenkins.sh copies newer image plugins over
    # JENKINS_HOME's after this script, and an older copy can require plugins its new version doesn't.
    deps = loaded_dependencies(plugins_dir, installed, ref)
    changed = True
    while changed:
        changed = False
        for name in list(candidates):
            users = sorted(n for n, d in deps.items() if name in d and n not in candidates and not (n in installed and is_disabled(installed[n])))
            if users:
                log(f"keep {name}: required by {', '.join(users)}")
                del candidates[name]
                changed = True

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    current = release(version)
    for name, path in sorted(candidates.items()):
        rec = disabled_by_us.get(name)
        if rec and is_disabled(path):
            since = rec.get("version") or ""
            if current and release(since) and current > release(since):
                log(f"{'would remove' if dry else 'remove'} {name}: disabled in {since} on {rec['at']} ({registry[name].get('reason', '')})")
                if not dry:
                    remove_plugin(plugins_dir, name, path)
                    disabled_by_us.pop(name, None)
            elif current and not release(since):
                # Disabled by a snapshot or an unversioned image: this is the first release to see it
                log(f"leave {name} disabled: disabled in {since or 'an unknown version'}; removal on a release after {version}")
                if not dry:
                    rec["version"] = version
            elif current and current < release(since):
                log(f"leave {name} disabled: {version} is older than {since}, the release that disabled it")
            else:
                log(f"leave {name} disabled: removal on a release after {since or 'the next one'}")
            continue
        if is_disabled(path):
            log(f"{'would adopt' if dry else 'adopt'} {name}: already disabled; removal on a later release")
        else:
            log(f"{'would disable' if dry else 'disable'} {name}: {registry[name].get('reason', '')}")
            if not dry:
                open(path + ".disabled", "w").close()
        if not dry:
            disabled_by_us[name] = {"version": version, "at": now}

    if not dry:
        state["lastRun"] = {"at": now, "version": version, "mode": mode}
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        tmp = state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f, indent=2, sort_keys=True)
        os.replace(tmp, state_path)
    log("done")


def main():
    try:
        run()
    except Exception as e:  # never block Jenkins from starting
        log(f"error, skipping cleanup: {e!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
