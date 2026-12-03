#!/bin/bash
# Upgrade test for the plugin cleanup: a real Jenkins start of IMAGE on a JENKINS_HOME left by an old
# release that still shipped Blue Ocean (README "Removed plugins").
#
#   1. Seed a volume with OLD_IMAGE's plugins, as its jenkins.sh would, plus a Pipeline job whose build
#      used jacoco (only the build record shows it).
#   2. Start IMAGE as release 2.999.1-b1: Jenkins comes up with no SEVERE log lines, the Blue Ocean leftovers
#      are disabled (workflow-cps-global-lib too, though the old gitops plugin in JENKINS_HOME required it:
#      jenkins.sh replaces that copy), jacoco is kept (a Pipeline build used it).
#   3. Restart as the next release, 2.999.1-b2: the disabled plugins are removed, jacoco is still there, no SEVERE lines.
#
# Usage: tests/upgrade-test.sh IMAGE [OLD_IMAGE]   (needs Docker; OLD_IMAGE is amd64 only, emulated elsewhere)
set -euo pipefail

IMAGE=${1:?usage: $0 IMAGE [OLD_IMAGE]}
OLD_IMAGE=${2:-ghcr.io/base2services/jenkins-distribution:2.414.2-b1}
TIMEOUT=${UPGRADE_TEST_TIMEOUT:-600}
HERE=$(cd "$(dirname "$0")" && pwd)
RUN=pluginup-$$
VOLUME=$RUN-home

cleanup() {
  docker rm -f "$RUN-1" "$RUN-2" >/dev/null 2>&1 || true
  docker volume rm -f "$VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() { echo "FAIL: $*" >&2; exit 1; }

# Start IMAGE as release $2 in container $1 and wait until Jenkins is fully up.
start() {
  local name=$1 version=$2
  docker run -d --name "$name" -v "$VOLUME:/var/jenkins_home" \
    -e CASC_JENKINS_CONFIG=/cfg/jenkins.yaml \
    -e TRY_UPGRADE_IF_NO_MARKER=true \
    -e JAVA_OPTS=-Djenkins.install.runSetupWizard=false \
    -e CIINABOX_DISTRIBUTION_VERSION="$version" \
    "$IMAGE" >/dev/null
  local waited=0
  until docker logs "$name" 2>&1 | grep -c "Jenkins is fully up and running" >/dev/null; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$name")" != true ]; then
      docker logs "$name" 2>&1 | tail -50
      fail "$name exited before Jenkins was up"
    fi
    [ "$waited" -ge "$TIMEOUT" ] && { docker logs "$name" 2>&1 | tail -50; fail "$name not up after ${TIMEOUT}s"; }
    sleep 5; waited=$((waited + 5))
  done
  echo "$name: Jenkins up after ${waited}s"
  docker logs "$name" 2>&1 | grep "ciinabox-plugin-cleanup:" || true
}

# Read the whole log first: grep -q stops early, and pipefail would count docker's SIGPIPE as a miss.
logs_have() { local log; log=$(docker logs "$1" 2>&1); grep -qF -- "$2" <<<"$log" || fail "$1: log has no '$2'"; }
# The defaults must not use JCasC attributes that plugins have deprecated
no_deprecated_jcasc() {
  local log; log=$(docker logs "$1" 2>&1)
  local pattern="is an obsolete attribute name|manageHooks is deprecated|legacy format \\(without explicit TYPE prefix\\)|Loading deprecated attribute 'permissions'"
  if grep -qE "$pattern" <<<"$log"; then grep -E "$pattern" <<<"$log" | head -10; fail "$1: deprecated JCasC in the defaults"; fi
}
no_severe() {
  local n; n=$(docker logs "$1" 2>&1 | grep -cE "[[:space:]]SEVERE[[:space:]]" || true)
  [ "$n" -eq 0 ] || { docker logs "$1" 2>&1 | grep -E -A5 "[[:space:]]SEVERE[[:space:]]" | head -60; fail "$1: $n SEVERE log lines"; }
}
plugin_files() { docker exec "$1" ls /var/jenkins_home/plugins; }
has_file() { local f; f=$(plugin_files "$1"); grep -qx -- "$2" <<<"$f" || fail "$1: no plugins/$2"; }
lacks_file() { local f; f=$(plugin_files "$1"); ! grep -qx -- "$2" <<<"$f" || fail "$1: plugins/$2 is still there"; }

echo "== seed JENKINS_HOME from $OLD_IMAGE"
docker volume create "$VOLUME" >/dev/null
docker run --rm --platform linux/amd64 -v "$VOLUME:/var/jenkins_home" -v "$HERE/upgrade:/seed:ro" \
  --entrypoint bash "$OLD_IMAGE" /seed/seed-home.sh

echo "== first start with the cleanup (release 2.999.1-b1)"
start "$RUN-1" 2.999.1-b1
no_severe "$RUN-1"
no_deprecated_jcasc "$RUN-1"
logs_have "$RUN-1" "ciinabox-plugin-cleanup: mode=auto version=2.999.1-b1"
logs_have "$RUN-1" "ciinabox-plugin-cleanup: disable blueocean:"
logs_have "$RUN-1" "ciinabox-plugin-cleanup: disable greenballs:"
# Only the old ciinabox-gitops-plugin in JENKINS_HOME requires it; jenkins.sh replaces that copy
logs_have "$RUN-1" "ciinabox-plugin-cleanup: disable workflow-cps-global-lib:"
logs_have "$RUN-1" "ciinabox-plugin-cleanup: keep jacoco: still in use"
logs_have "$RUN-1" "jobs/pipeline-jacoco/builds/1/build.xml"
has_file "$RUN-1" blueocean.jpi.disabled
has_file "$RUN-1" greenballs.jpi.disabled
lacks_file "$RUN-1" jacoco.jpi.disabled
docker stop "$RUN-1" >/dev/null

echo "== start with a later release (2.999.1-b2)"
start "$RUN-2" 2.999.1-b2
no_severe "$RUN-2"
logs_have "$RUN-2" "ciinabox-plugin-cleanup: remove blueocean: disabled in 2.999.1-b1"
logs_have "$RUN-2" "ciinabox-plugin-cleanup: remove greenballs: disabled in 2.999.1-b1"
logs_have "$RUN-2" "ciinabox-plugin-cleanup: remove workflow-cps-global-lib: disabled in 2.999.1-b1"
lacks_file "$RUN-2" blueocean.jpi
lacks_file "$RUN-2" blueocean.jpi.disabled
lacks_file "$RUN-2" greenballs.jpi
has_file "$RUN-2" jacoco.jpi
lacks_file "$RUN-2" jacoco.jpi.disabled

echo "PASS: upgrade from $OLD_IMAGE to $IMAGE"
