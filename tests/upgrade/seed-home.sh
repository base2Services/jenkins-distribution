#!/bin/bash
# Runs inside the OLD distribution image with the test volume at JENKINS_HOME: install its reference
# plugins the way its jenkins.sh would on a controller's first start (with .version_from_image markers),
# and add a Pipeline job whose builds use jacoco, which the distribution has dropped.
set -euo pipefail
. /usr/local/bin/jenkins-support
export COPY_REFERENCE_FILE_LOG="$JENKINS_HOME/copy_reference_file.log"
find /usr/share/jenkins/ref/plugins -type f -name '*.jpi' \
  -exec bash -c '. /usr/local/bin/jenkins-support; for arg; do copy_reference_file "$arg"; done' _ {} +

# A Pipeline job whose Jenkinsfile calls jacoco: nothing in config.xml says so, only its build record
mkdir -p "$JENKINS_HOME/jobs/pipeline-jacoco/builds/1" "$JENKINS_HOME/jobs/plain"
cat > "$JENKINS_HOME/jobs/pipeline-jacoco/config.xml" <<'XML'
<?xml version='1.1' encoding='UTF-8'?>
<flow-definition plugin="workflow-job">
  <definition class="org.jenkinsci.plugins.workflow.cps.CpsFlowDefinition" plugin="workflow-cps">
    <script>node { jacoco() }</script>
    <sandbox>true</sandbox>
  </definition>
</flow-definition>
XML
cat > "$JENKINS_HOME/jobs/pipeline-jacoco/builds/1/build.xml" <<'XML'
<?xml version='1.1' encoding='UTF-8'?>
<flow-build plugin="workflow-job">
  <actions><hudson.plugins.jacoco.JacocoBuildAction plugin="jacoco"/></actions>
  <number>1</number>
  <result>SUCCESS</result>
</flow-build>
XML
echo 1 > "$JENKINS_HOME/jobs/pipeline-jacoco/nextBuildNumber"
cat > "$JENKINS_HOME/jobs/plain/config.xml" <<'XML'
<?xml version='1.1' encoding='UTF-8'?>
<project><builders/><publishers/></project>
XML
echo "seeded $(ls "$JENKINS_HOME"/plugins/*.jpi | wc -l) plugins"
