#!/usr/bin/env python3
"""PR check: keep removed-plugins.yaml in step with plugins.yaml.

  - Every plugin in the base branch's plugins.yaml that this change drops must be listed in
    removed-plugins.yaml, so existing controllers get it cleaned up.
  - Nothing listed in removed-plugins.yaml may still be in plugins.yaml (a plugin that comes back must
    be taken off the list, or the cleanup would fight the image).
  - Each entry has the required fields, and job-config entries have at least one pattern.

Usage: check-removed-plugins.py [base-ref]   (default origin/master)
"""
import re
import subprocess
import sys

import yaml

ARTIFACT = re.compile(r'artifactId:\s*"?([\w.-]+)"?')


def names(text):
    return set(ARTIFACT.findall(text))


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "origin/master"
    errors = []
    current = names(open("plugins.yaml").read())
    registry = yaml.safe_load(open("removed-plugins.yaml")) or {}
    entries = registry.get("removed", [])
    listed = {}
    for e in entries:
        name = e.get("artifactId")
        if not name:
            errors.append(f"entry without artifactId: {e}")
            continue
        if name in listed:
            errors.append(f"{name}: listed twice")
        listed[name] = e
        for field in ("removedIn", "reason", "risk"):
            if not e.get(field):
                errors.append(f"{name}: missing {field}")
        if e.get("risk") not in ("ui-only", "job-config"):
            errors.append(f"{name}: risk must be ui-only or job-config")
        if e.get("risk") == "job-config" and not e.get("jobConfigPatterns"):
            errors.append(f"{name}: job-config entries need jobConfigPatterns")

    for name in sorted(set(listed) & current):
        errors.append(f"{name}: in plugins.yaml and in removed-plugins.yaml; take it off the removed list")

    try:
        base_text = subprocess.run(["git", "show", f"{base}:plugins.yaml"], check=True, capture_output=True, text=True).stdout
    except subprocess.CalledProcessError as e:
        print(f"can't read plugins.yaml at {base}: {e.stderr.strip()}", file=sys.stderr)
        return 2
    for name in sorted(names(base_text) - current - set(listed)):
        errors.append(f"{name}: dropped from plugins.yaml but not added to removed-plugins.yaml")

    if errors:
        print("removed-plugins.yaml check failed:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"removed-plugins.yaml OK ({len(listed)} entries, {len(current)} plugins shipped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
