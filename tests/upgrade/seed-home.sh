#!/bin/bash
# Runs inside the OLD distribution image with the test volume at JENKINS_HOME: install its reference
# plugins the way its jenkins.sh would on a controller's first start (with .version_from_image markers),
# and add jobs that still use plugins the distribution has dropped.
set -euo pipefail
. /usr/local/bin/jenkins-support
export COPY_REFERENCE_FILE_LOG="$JENKINS_HOME/copy_reference_file.log"
find /usr/share/jenkins/ref/plugins -type f -name '*.jpi' \
  -exec bash -c '. /usr/local/bin/jenkins-support; for arg; do copy_reference_file "$arg"; done' _ {} +

mkdir -p "$JENKINS_HOME/jobs/uses-jacoco" "$JENKINS_HOME/jobs/plain"
cat > "$JENKINS_HOME/jobs/uses-jacoco/config.xml" <<'XML'
<?xml version='1.1' encoding='UTF-8'?>
<project><builders/><publishers><hudson.plugins.jacoco.JacocoPublisher plugin="jacoco@3.3.4"/></publishers></project>
XML
cat > "$JENKINS_HOME/jobs/plain/config.xml" <<'XML'
<?xml version='1.1' encoding='UTF-8'?>
<project><builders/><publishers/></project>
XML
echo "seeded $(ls "$JENKINS_HOME"/plugins/*.jpi | wc -l) plugins"
