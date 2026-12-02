FROM jenkins/jenkins:2.580.3-jdk25

LABEL "org.opencontainers.image.source"="https://github.com/base2Services/jenkins-distribution"

USER root

COPY requirements.txt $REF/requirements.txt

RUN apt-get update && \
    apt-get install -y python3-full python3-pip && \
    rm -rf /var/lib/apt/lists/* && \
    pip3 install -r $REF/requirements.txt --break-system-packages

USER jenkins

COPY plugins.yaml $REF/plugins.yaml

RUN jenkins-plugin-cli --plugin-file $REF/plugins.yaml --verbose

COPY init.groovy.d/ $REF/init.groovy.d/

COPY --chown=jenkins:jenkins jcasc/defaults.yaml /cfg/jenkins.yaml
COPY jcasc/defaults.yaml $REF/defaults.yaml
COPY jcasc/default-job-overrides.yaml $REF/default-job-overrides.yaml
COPY jcasc/ciinabox-jobs $REF/ciinabox-jobs

COPY jcasc/jcasc-apply.py /usr/local/bin/jcasc-apply
COPY jcasc/plugin-merger.py /usr/local/bin/plugin-merger

# Disable, then remove, plugins the distribution no longer ships (README "Removed plugins")
COPY removed-plugins.yaml /usr/share/ciinabox/removed-plugins.yaml
COPY scripts/plugin-cleanup.py /usr/local/bin/ciinabox-plugin-cleanup
COPY scripts/entrypoint.sh /usr/local/bin/ciinabox-entrypoint
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/ciinabox-entrypoint"]

# so we can run this in code build
VOLUME /var/lib/docker

# Shown in the Jenkins footer by ciinabox-gitops-plugin (0.13.1+). release-image.yml passes the release
# tag; push builds pass snapshot_<branch>-<sha>. Last, so changing it doesn't rebuild the layers above.
ARG CIINABOX_DISTRIBUTION_VERSION=""
ENV CIINABOX_DISTRIBUTION_VERSION=${CIINABOX_DISTRIBUTION_VERSION}
