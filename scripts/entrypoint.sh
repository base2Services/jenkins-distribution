#!/bin/bash
# Image entrypoint: tidy JENKINS_HOME/plugins before Jenkins loads them, then hand over to the stock
# jenkins.sh. The cleanup never blocks startup (see scripts/plugin-cleanup.py and README "Removed plugins").
/usr/local/bin/ciinabox-plugin-cleanup || echo "ciinabox-plugin-cleanup: failed with exit code $?, continuing"
exec /usr/local/bin/jenkins.sh "$@"
