# Jenkins Distribution for CI in a Box 2.0

This project provides a customized Jenkins distribution for CI in a Box 2.0, offering a pre-configured Jenkins environment with essential plugins and configurations.

The distribution is designed to streamline the setup process for continuous integration and delivery pipelines, particularly for AWS-based infrastructures. It includes a comprehensive set of plugins for source control management, build automation, cloud integration, and security features.

Key features of this Jenkins distribution include:
- Pre-installed plugins for AWS, Docker, and various SCM systems
- Configuration as Code (JCasC) for easy setup and maintenance
- Integration with ciinabox-specific components
- Customizable job configurations and build strategies
- Support for cloud-based agent provisioning

## Releases

A release is published as a **pre-release**, tested, then promoted.

1. **Publish as a pre-release** with release notes:
   `gh release create <tag> --target <master sha> --prerelease --title <tag> --notes-file notes.md --generate-notes`.
   `release-image.yml` builds and pushes `ghcr.io/base2services/jenkins-distribution:<tag>`. `:lts` doesn't move.
2. **Test it.** Run the gitops end-to-end suite on `:<tag>`. It lives in
   [ciinabox-gitops-dev-stack](https://github.com/ciinabox/ciinabox-gitops-dev-stack), and its `docs/release.md` covers the whole release.
   Add the results to the release notes.
3. **Promote it:** `gh release edit <tag> --prerelease=false --latest`. GitHub sends a `released` event. Because the release is now the Latest release, `promote-lts.yml` points `:lts` at the image `:<tag>` names, by digest, without rebuilding it. So `:lts` is the image that was tested.

`promote-lts.yml` can also be run by hand (`gh workflow run promote-lts.yml -f tag=<tag>`). That points `:lts` at any release's image, for example to roll it back.

A release published straight as a full release still works: `promote-lts.yml` waits for `release-image.yml` to push the image, then promotes it. A full release that isn't Latest, such as a fix to an older line, leaves `:lts` alone.

## Repository Structure

- `Dockerfile`: Defines the custom Jenkins image build
- `docker-compose.yaml`: Configures the local development environment
- `jcasc.yaml`: Jenkins Configuration as Code file
- `plugins.yaml`: List of plugins to be installed
- `removed-plugins.yaml`: Plugins the distribution no longer ships, cleaned up on existing controllers (see [Removed plugins](#removed-plugins))
- `scripts/`: Image entrypoint, plugin cleanup and the removed-plugins PR check
- `tests/`: Tests for the plugin cleanup
- `init.groovy.d/`: Contains initialization scripts
- `jcasc/`: Directory for JCasC related files
  - `defaults.yaml`: Default Jenkins configuration
  - `jcasc-apply.py`: Script to apply JCasC configurations
  - `plugin-merger.py`: Script to merge plugin configurations
- `README.md`: This file, containing project documentation

## Usage Instructions

### Installation

Prerequisites:
- Docker and Docker Compose installed (version 19.03.0+)
- Git

Steps:
1. Clone the repository:
   ```
   git clone <repository-url>
   cd <repository-directory>
   ```

2. Build and start the Jenkins container:
   ```
   docker-compose up --build
   ```

3. Access Jenkins at `http://localhost:8080`

### Configuration

The Jenkins instance is pre-configured using Jenkins Configuration as Code (JCasC). The main configuration file is `jcasc/defaults.yaml`. To customize the configuration:

1. Modify the `jcasc/defaults.yaml` file
2. Apply changes using the `jcasc-apply.py` script:
   ```
   python3 jcasc/jcasc-apply.py --jcasc-yaml jcasc/defaults.yaml
   ```

### Adding or Updating Plugins

To add or update plugins:

1. Edit the `plugins.yaml` file
2. Rebuild the Docker image:
   ```
   docker-compose build
   ```
3. Restart the Jenkins container:
   ```
   docker-compose up -d
   ```

### Removed plugins

Jenkins keeps every plugin it has ever installed in `JENKINS_HOME/plugins`, which is on EFS for ciinabox2. Dropping a plugin from `plugins.yaml` takes it out of the image, but existing controllers keep loading their old copy, and it's never updated again.

`removed-plugins.yaml` lists every plugin the distribution used to ship, with the release that dropped it, why, and how risky removal is. At startup, before Jenkins loads anything, `ciinabox-plugin-cleanup` (run by the image entrypoint) works through that list:

1. **Disable.** On the first start with a release that lists the plugin, it writes `<name>.jpi.disabled` and records the release in `JENKINS_HOME/.ciinabox/plugin-cleanup.json`. To undo this, delete the `.disabled` file and restart. The cleanup then leaves the plugin alone for good.
2. **Remove.** On a start with a *later* release, it deletes the plugin's `.jpi`/`.hpi`, its unpacked folder and its marker files, if the plugin is still disabled. Releases are compared in order (`2.580.3-b2` is later than `2.580.3-b1`, `2.601.1-b1` later than both), so going back to an older release never removes anything. Snapshot images (`snapshot_<branch>-<sha>`) and images without `CIINABOX_DISTRIBUTION_VERSION` only disable: a plugin a snapshot disabled is removed on the release after the first release that finds it disabled.

A plugin is kept, with the reason in the container log, when:
- the current image ships it again
- it's in the keep setting
- a plugin that stays enabled requires it. Dependencies come from the version Jenkins will load: when `jenkins.sh` is about to replace a plugin in `JENKINS_HOME` with the image's newer copy (by the same rules: the `.version_from_image` marker, `PLUGINS_FORCE_UPGRADE`, `TRY_UPGRADE_IF_NO_MARKER`, `.override`), the image copy's dependencies count, not the old copy's
- a plugin listed in `requiresInstalled` isn't installed yet
- for `risk: job-config` entries, a job's `config.xml`, a node's `config.xml`, a top-level `*.xml` in `JENKINS_HOME`, or the `build.xml` of one of a job's 5 latest builds contains one of its `jobConfigPatterns`. The build records catch Pipeline steps called from a `Jenkinsfile`, which never appear in `config.xml`: a build that ran `jacoco(...)` records a `hudson.plugins.jacoco.JacocoBuildAction`.

Every decision is logged with the prefix `ciinabox-plugin-cleanup:`. The cleanup never stops Jenkins starting: on any error it logs and carries on.

**Settings.** Each can be an environment variable, or a system property in `JAVA_OPTS`, which ciinabox2 sets from `jenkins.java_opts` in `ciinabox.yaml`. An environment variable wins over the property.

| Environment | `JAVA_OPTS` property | Values |
|---|---|---|
| `CIINABOX_PLUGIN_CLEANUP` | `-Dciinabox.pluginCleanup=` | `auto` (default), `dry-run` (log only), `off` |
| `CIINABOX_KEEP_PLUGINS` | `-Dciinabox.pluginCleanup.keep=` | Comma-separated plugins never to touch, e.g. a customer still using `jacoco` |
| `CIINABOX_REMOVE_PLUGINS` | `-Dciinabox.pluginCleanup.remove=` | Comma-separated extra plugins to retire the same way, for plugins a customer installed by hand and no longer needs |

For example, in `ciinabox.yaml`:

```yaml
jenkins:
  java_opts: -Dciinabox.pluginCleanup.keep=jacoco
```

**Dropping a plugin from the distribution.** Add it to `removed-plugins.yaml` in the same PR. The PR check (`scripts/check-removed-plugins.py`) fails if a plugin leaves `plugins.yaml` without an entry, or if a listed plugin is still in `plugins.yaml`. If a plugin comes back, take it off the list. Use `risk: job-config` with `jobConfigPatterns` (a class or package name as it appears in `config.xml` or a build's `build.xml`) for any plugin that jobs or nodes can reference. Use `ui-only` only when nothing in configuration refers to it.

The tests are in `tests/`: `python3 -m unittest discover -s tests` (needs `pyyaml`). `tests/upgrade-test.sh <image>` starts the image twice, as two releases, on a `JENKINS_HOME` seeded from 2.414.2-b1 (the last release with Blue Ocean), and checks that Jenkins starts without SEVERE errors, the leftovers are disabled and then removed, and `jacoco` is kept for a Pipeline job whose build used it. It needs Docker; the PR build runs it on the image it builds.

### Customizing Job Configurations

Job configurations can be customized using the Job DSL plugin. Add or modify job definitions in the `jcasc/ciinabox-jobs` directory.

### Troubleshooting

1. Jenkins fails to start:
   - Check Docker logs: `docker-compose logs jenkins`
   - Verify JCasC configuration in `jcasc/defaults.yaml`
   - Ensure all required environment variables are set in `docker-compose.yaml`

2. Plugin compatibility issues:
   - Review `plugins.yaml` for version conflicts
   - Check Jenkins system logs for plugin-related errors
   - Try updating problematic plugins to their latest versions

3. Configuration changes not applying:
   - Ensure you've run the `jcasc-apply.py` script after making changes
   - Verify the JCASC_RELOAD_TOKEN is correctly set in the environment
   - Check Jenkins logs for JCasC-related messages

4. AWS integration issues:
   - Verify AWS credentials are correctly configured in Jenkins
   - Check EC2 plugin configuration in `jcasc/defaults.yaml`
   - Ensure proper IAM permissions for the Jenkins instance

For more detailed debugging:
- Enable Jenkins debug logging by adding `-Djava.util.logging.config.file=/var/jenkins_home/log.properties` to JAVA_OPTS in `docker-compose.yaml`
- Inspect logs at `/var/jenkins_home/jenkins.log` inside the container

## Data Flow

The Jenkins distribution follows this general data flow for job execution:

1. User triggers a job or SCM webhook initiates a build
2. Jenkins master receives the build request
3. If using cloud agents, Jenkins provisions an EC2 instance via the EC2 plugin
4. Job configuration is loaded from JCasC or Job DSL definitions
5. Build steps are executed on the agent (or master for lightweight jobs)
6. Build artifacts are stored (locally or in S3, depending on configuration)
7. Build results are reported back to the Jenkins master
8. Notifications are sent based on build status (email, Slack, etc.)

```
[User/SCM] -> [Jenkins Master] -> [EC2 Plugin] -> [EC2 Agent]
                  |                                  |
                  v                                  v
           [Job Configuration] -----------------> [Build Execution]
                  |                                  |
                  v                                  v
           [Artifact Storage] <----------------- [Build Results]
                  |
                  v
         [Notifications/Reporting]
```

## Infrastructure

The infrastructure for this Jenkins distribution is primarily defined in the `Dockerfile` and `docker-compose.yaml` files. Key components include:

- Docker:
  - `Dockerfile`: Defines the custom Jenkins image based on `jenkins/jenkins:2.479.3-jdk17`
  - `docker-compose.yaml`: Configures the Jenkins service for local development

- Jenkins:
  - Exposed ports: 8080 (web interface), 50000 (agent communication)
  - Volume mounts:
    - `/var/run/docker.sock`: Allows Jenkins to interact with the Docker daemon
    - `./jcasc.yaml`: Mounts the JCasC configuration file

- Environment variables:
  - `CASC_JENKINS_CONFIG`: Specifies the location of the JCasC configuration
  - `TRY_UPGRADE_IF_NO_MARKER`: Enables automatic plugin upgrades
  - `PLUGINS_FORCE_UPGRADE`: Forces plugin upgrades
  - `JCASC_RELOAD_TOKEN`: Token for reloading JCasC configuration
  - `JAVA_OPTS`: Various Java options for Jenkins, including security settings

- AWS (configured in `jcasc/defaults.yaml`):
  - EC2 plugin configuration for provisioning cloud agents
  - IAM instance profile (not specified in provided files)
  - Security groups and subnets for EC2 instances

Note: Specific AWS resource identifiers (e.g., AMI IDs, security group IDs) are placeholders in the provided configuration and should be replaced with actual values for production use.