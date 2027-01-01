# Installation and operations

For a new installation, follow the [README](../README.md) in order. Return here
when you need to change settings, resolve an error or maintain a running system.

- [Connect PyFinder to ShakeMap](#settings-and-connectivity) or [configure email](#overwrite-and-email-settings)
- [Prepare data](#data-initialization-and-ownership) or [fix permission errors](#fix-permission-errors)
- [Customize regional coverage](#regional-configuration) or [install a ShakeMap model](#install-additional-shakemap-models)
- [Upgrade both mounts](#upgrade-both-container-mounts), [upgrade PyFinder](#upgrade-the-caller), [find logs](#logs-and-troubleshooting) or [restart](#stop-and-restart)
- [Reset the scheduler](#deliberate-scheduler-reset) or [run playback](#real-playback)

## Host prerequisites

Use Docker with a running daemon and Buildx, Bash, Make, Git and Python 3.11 or newer.
Builds and downloads need network access. Resolve certificate or checksum errors
before continuing. The host runs the management tools and the `shake-in-docker`
client. Docker runs PyFinder, ParamWS, FinDer and ShakeMap.

Keep the three repositories and Python environment in one writable workspace.
This is the layout after installation. The deployment tools create
`deployment.env` and the folders under `runtime/` for you.

```text
workspace/
├── .venv/
├── pyfinder/
├── shakemap-docker/
└── pyfinder-deploy/
    ├── deployment.env
    └── runtime/
        ├── pyfinder/
        └── shakemap/
```

**In a new terminal**, replace the example path below with your deployment
checkout. All commands in this guide run from `pyfinder-deploy`.

```sh
cd -P "/absolute/path/to/your/workspace/pyfinder-deploy"
source ../.venv/bin/activate
```

If you're unsure which environment is active, `command -v python` should point
inside the workspace's `.venv/bin` and `python --version` should report 3.11 or
newer. If tools are missing, follow the
[host setup instructions](../README.md#1-prepare-your-workspace-and-host-tools).
[Developer tests](verification.md#optional-developer-host-tests) have extra requirements.

| Component | Image | Container |
| --- | --- | --- |
| PyFinder | `pyfinder:dev` | `pyfinder-docker` |
| ShakeMap | `shakemap-docker:latest` | `shakemap-docker` |

FinDer comes from the required `ghcr.io/sceylan/finder-base:gmt5` base image.
[Sign in and check image access](../README.md#access-to-the-finder-base-image)
on the machine where you build PyFinder.
The legacy `pyfinder-docker` repository is separate and unnecessary here.

## Settings and connectivity

During installation, `make setup` creates missing PyFinder folders and copies
[the settings template](../deployment.env.example) to `deployment.env` if absent.
It preserves existing files and ownership. If you've already completed
[step 2](../README.md#2-set-paths-and-the-shakemap-address), skip this section
unless your paths or network settings have changed.

Set the two repository paths and the ShakeMap URL. The deployment tools
automatically use this checkout's `runtime/` and share its
`shakemap/data/inputs/` folder with PyFinder. Choosing another settings file
doesn't change the data location. Setup never moves data.

- Use one literal `KEY=value` per line. Spaces inside paths are fine.
- Omit quotes, `export`, inline comments and shell shortcuts such as `~` and
  `$HOME`. Keep all required settings and avoid duplicate or unknown keys.
- Older installations may include `PYFINDER_SHAKEMAP_CONFIGURATION`. It causes a
  warning and has no effect. You can remove it at your convenience.

### Choose the ShakeMap URL

ShakeMap listens on port `9010` inside its container. `SHAKEMAP_PORT` sets the
port exposed on the host. Set `PYFINDER_SHAKEMAP_URL` to the host address
**as seen from PyFinder** with that exposed port. Use an HTTP or HTTPS URL
without credentials, a query or a fragment.

**Docker Desktop.** With the default port of `9010`, fill in just the URL.

```text
PYFINDER_SHAKEMAP_URL=http://host.docker.internal:9010
```

**Linux Docker Engine with the default IPv4 bridge and a root-managed daemon.**
Find the host's bridge address.

```sh
docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'
```

Copy the returned address into the URL. This example assumes the command
printed `172.17.0.1` and the host uses the default port.

```text
PYFINDER_SHAKEMAP_URL=http://172.17.0.1:9010
```

**Other networks.** For rootless Docker, custom networking
or an unexpected bridge result, confirm the reachable address and port with the
Docker administrator. Check the port binding and firewall. The launcher uses
Docker's default bridge and adds no hostname mapping on Linux. Do not assume
`shakemap-docker` resolves by name.

**Docker on a remote machine.** Use a shell on that machine for the workspace
and deployment commands. Docker mounts the host's local folders, and the
deployment checks contact the published port at `127.0.0.1`. Changing
`PYFINDER_SHAKEMAP_URL` alone only changes how PyFinder reaches ShakeMap.

If you set `SHAKEMAP_PORT=19010`, also use `:19010` in the URL. A host command
such as `shake-in-docker --url http://127.0.0.1:19010 health` can use the local
Docker host's loopback address. Inside PyFinder, that address points back to
PyFinder itself.

### Settings you can leave as supplied

| Setting | Default and when to change it |
| --- | --- |
| `SHAKEMAP_MAX_CONCURRENT` | Allows 10 simultaneous calculations. To change the limit, use a positive integer. |
| `PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS` | Allows 30 seconds per request. To change the timeout, use a positive number of seconds. |

The template starts with `PYFINDER_SHAKEMAP_ENABLED=false`. Leave it disabled
through the [installation checks](../README.md#4-check-pyfinder-before-starting-live-processing).
Enable it only at [live startup](../README.md#5-start-and-operate-pyfinder).

### Overwrite and email settings

**Decide what to keep before reusing calculation IDs.** With
`PYFINDER_SHAKEMAP_OVERWRITE=true` (the default), ShakeMap discards the previous
service records and products for a reused ID. Set it to `false` to archive both
before recalculation. Neither mode merges individual files.

**Email is off by default.** Leave `PYFINDER_ALERT_CONFIG=` empty. Removing the line
allows PyFinder to look for an existing private configuration automatically.

**To enable email**, create a private file such as `runtime/pyfinder/alerts.json`
before setting its path. Keep the file readable only by the intended runtime
account. Both containers share the same storage and run as user ID 1000.
Use a real file without symbolic links. Keep credentials out of
`deployment.env`, shell commands and Git.

Replace these example values with your mail server's settings and your recipients.
The sender address also serves as the login.

```json
{
  "smtp_server": "smtp.example.org",
  "smtp_port": 587,
  "security": "starttls",
  "from": "alerts@example.org",
  "password": "replace-in-the-private-file",
  "to": ["operator@example.org"]
}
```

Set the **container path** in `deployment.env`.

```text
PYFINDER_ALERT_CONFIG=/runtime/pyfinder/alerts.json
```

- Use `tls` for a server that requires TLS from the start of the connection.
  The optional `timeout` defaults to 30 seconds and must be positive and at most 300.
- The example sends reports for `SUCCESS` and `FAILED` outcomes. For separate
  audiences, replace the `"to"` entry with an `"alert_lists"` array. Each entry
  needs a unique `name`, a list of `recipients`, a list of `outcomes` and a list
  of `required_attachments`. Outcomes also support `INTERRUPTED` and `UNKNOWN`.
  Use an empty attachment list if all files are optional. To require the
  FinDer rupture or intensity map, use `finder_rupture_list_0` or `intensity.jpg`
  without the email filename prefix. A missing required file blocks delivery.
- Check recipients and the server before starting. Invalid configuration can
  prevent startup. Deployment checks send no test mail. Confirm a real report
  reached its intended recipient before relying on delivery.

PyFinder builds the subject from the EMSC announcement saved for each update,
for example `pyFinder 20260816_0000360 5.5 FLORES REGION, INDONESIA`.
It ignores any fixed `subject` in an older configuration.

Each message separates the FinDer solution, authoritative earthquake parameters
and service summary. The summary shows one row per data provider and a separate
row for the local ShakeMap calculation. Counts are taken before merging.
The Note shows free space on the host volume containing `runtime/` when
PyFinder prepares the email. If the reading fails, PyFinder shows **N/A**
and continues with delivery.
The calculation report is attached along with available FinDer inputs and
outputs and the ShakeMap intensity map.

**Upgrading an existing mailing list?** Remove any requirements for
`event.xml`, `event_dat.xml`, `rupture.json`, `product-manifest.json`,
`service.log`, `shake.log`, `provenance.json` or `observation.json`.
These files stay on the server. Requiring any of them blocks delivery.

**Inspect continuous delivery** with PyFinder running. This command sends no mail.

```sh
docker exec pyfinder-docker python3.12 -m pyfinder.services.alert_delivery \
  --database /runtime/pyfinder/state/scheduled_queries.sqlite3 list
```

Pending deliveries may resume on restart. A changed audience can block pending
mail. For a confirmed `FAILED` delivery, fix the cause first. To request another
attempt, replace `list` in the command with `retry-failed <execution-id> <audience>`
using the two values from the report. The running PyFinder process sends
requeued mail. Investigate `UNKNOWN` or `PARTIAL` outcomes with the mail operator
to avoid duplicate delivery. The retry command refuses these outcomes.

## Data, initialization and ownership

For a new installation, [download or import the two global grids](data-preparation.md#global-grids).
The helper checks the files and creates their destination folders.
Finalization prepares the installation test data, copies missing regional
profile folders and checks the grids inside ShakeMap.

Docker mounts `pyfinder-deploy/runtime/` at `/runtime` inside both containers.
Keep the host directory at the same absolute path. ShakeMap uses that path
in saved records and in the results returned to host tools.
The account with user and group IDs `1000:1000` needs access to these paths.

| Location under `runtime/` | Use |
| --- | --- |
| `pyfinder/` | PyFinder writes its queue in `state/` and its logs and results in `logs/`, `runs/` and `playbacks/`. |
| `shakemap/data/inputs/` | PyFinder prepares inputs here for ShakeMap. |
| `shakemap/products/`, `shakemap/logs/`, `shakemap/.service/` | ShakeMap writes results, logs and job records here. |
| `shakemap/data/global/`, `shakemap/data/regional/`, `shakemap/data/test/` | ShakeMap mounts these datasets read-only. PyFinder's shared mount does not enforce that restriction. |

**Before repeating finalization**, let accepted work finish. Each run archives
the preceding test result. Finalization may replace the ShakeMap container. It activates any
[staged grids](data-preparation.md#replace-an-existing-grid), prepares directories
and checks container access before running a global test.

```sh
make finalize COMPONENT=shakemap
```

Success leaves ShakeMap running. A failure can leave it stopped or unavailable.
Correct the reported problem and repeat the failed step. For an already
finalized installation with unchanged settings, use the [restart procedure](#stop-and-restart).

### Fix permission errors

First check the exact path and operation in the error. A full disk, a read-only
mount or an unsafe symbolic link needs a different remedy. Avoid changing
permissions or ownership across the whole runtime.

**Cannot read scientific files.** The helper adds read permission for **all
local users** on the selected files and allows access through the parent
directories. A folder target includes its contents. Use the narrowest affected
path under `global/`, `regional/` or `test/`. For restricted data, arrange access
with the host administrator instead.

For example, if only the global VS30 file is unreadable, run this command
from the deployment checkout.

```sh
../shakemap-docker/scripts/fix-shakemap-permissions.sh \
  --runtime-root "$(pwd -P)/runtime" --target global/vs30/global_vs30.grd
```

Use the reported path relative to `shakemap/data/`, then repeat the failed
data check. This helper cannot fix an inaccessible external source file or
grant write access for a download.

**ShakeMap cannot write.** Finalization first tries a limited repair for a
confirmed permission error. If that fails because the operator lacks authority,
review the printed repair command. It affects only `products/`, `logs/`,
`.service/` and `data/inputs/` under `runtime/shakemap/`.

1. Run `make status` to see which containers are running.
   - **First installation.** PyFinder may be absent and ShakeMap may already
     be stopped after its access check. In that case skip the shutdown commands
     and the live queue check.
   - **Running services.** Stop new submissions and let accepted jobs finish.
     Follow the [shutdown procedure](#stop-and-restart) for running containers
     only. Query the queue only while the ShakeMap service is available.
2. Confirm that no other processes are writing to these folders and that the
   host operator will retain access after ownership transfers to user ID 1000.
   If the service state or outstanding work is uncertain, resolve that first.
3. Run the printed `repair-shakemap-writable-paths.sh` command with its exact
   absolute paths. The command below shows the helper and runtime in this
   layout. Use `sudo` only if the reported failure confirms insufficient
   privileges and the helper directs you to do so.

   ```sh
   ../shakemap-docker/scripts/repair-shakemap-writable-paths.sh \
     --runtime-root "$(pwd -P)/runtime"
   ```

4. Run `make finalize COMPONENT=shakemap` as your normal user. Success leaves
   ShakeMap running. On a first installation, continue with
   [step 4](../README.md#4-check-pyfinder-before-starting-live-processing).
   For an unchanged existing PyFinder installation, resume at the
   [queue check before restarting PyFinder](#stop-and-restart).

**PyFinder cannot write.** Check access for user and group `1000:1000` on the
specific PyFinder folder or shared input path. Arrange access with the host
administrator and repeat the failed check. ShakeMap's repair helper does not
manage `runtime/pyfinder/`.

## Regional configuration

**Optional. Skip this section for a standard installation.** The PyFinder
repository already contains both sets of boundary files in Well-Known Text
(WKT) format. The image build includes them automatically.

| What you want to do | Where to start |
| --- | --- |
| Use the included boundaries | Leave the PyFinder files unchanged. |
| Add a FinDer calculation profile | [Configure FinDer profiles](#configure-finder-profiles) |
| Change which ShakeMap profile PyFinder requests for an area | [Change the coverage mapping](#choose-shakemap-coverage-and-native-files) |
| Supply data or models for a ShakeMap profile | [Check the ShakeMap files](data-preparation.md#regional-file-checklist) |

FinDer and ShakeMap can use different boundaries. Changing one does not require
changing the other. If you change the PyFinder source files described below,
build the image after your edits. For an existing installation, follow the
[PyFinder upgrade procedure](#upgrade-the-caller).

### Configure FinDer profiles

The supplied configuration covers Italy and the Swiss Alpine and Foreland
regions, with a global profile for other locations. To add a FinDer region,
open `../pyfinder/pyfinder/finderconfigs/profiles.py`. Keep `GLOBAL_PROFILE`.

1. Define a complete configuration in the same package, following `italy.py`
   or `switzerland.py`. Match the keys in `globalconfig.py`. Missing values
   are not inherited. Keep `DATA_FOLDER`, which PyFinder replaces with the
   calculation's working directory. Check that templates, IDs and file paths
   are available inside the container.
2. Reuse an appropriate boundary in `../pyfinder/pyfinder/extern/finder_regional_wkt/`.
   Only add a new file there if the area needs a different boundary. Use WKT
   `POLYGON` or `MULTIPOLYGON` with WGS84 coordinates in longitude, latitude order.
3. Import the configuration in `profiles.py`. Add a `FinderConfigProfile` to
   `REGIONAL_PROFILES` with its name, configuration and `wkt_filename`.
   The first matching area wins, including its boundary. An uncovered location
   uses global. An unusable registered boundary also triggers global and a warning.

After rebuilding, run a representative [playback](#real-playback). Find
`Selected FinDer configuration:` in its log and check `finder_file.config`
against your intended settings.

### Choose ShakeMap coverage and native files

PyFinder matches the location of the selected FinDer solution, written to
`event.xml`, against the included ShakeMap boundaries. This location can
differ from the original alert. Areas can cross borders or share a profile.

To add or change a mapping, edit `regional-configurations` under `shakemap` in
`../pyfinder/pyfinder/pyfinderconfig.py`. Keep at least one entry. The example
shows one entry in the mapping. Preserve the existing entries you still need.

```text
"regional-configurations": {
    "my_service_area": {
        "wkt": "my_coverage.wkt",
        "configuration": "my_shakemap",
    },
},
```

- Replace `my_service_area` with a label for your area.
- Use the filename of an existing boundary in
  `../pyfinder/pyfinder/extern/shakemap_regional_wkt/` or add a new `.wkt` file
  there for a new area. Use the same geometry and coordinate rules as above.
- Replace `my_shakemap` with the [ShakeMap profile directory name](data-preparation.md#choose-the-files).

Multiple matches for the same profile select it once, including on borders.
Outside all areas, PyFinder uses global. Conflicting matches or an unusable
registered boundary produce a warning and select global.

**Changing only ShakeMap's runtime files needs no PyFinder rebuild.**
[Check the regional calculation](verification.md#check-a-regional-calculation)
before relying on the result. PyFinder attempts the selected profile even if
its files are incomplete. After a confirmed regional configuration failure
eligible for recovery, PyFinder may make one global request with the same ID
and overwrite setting. It records both attempts. Uncertain acceptance, read
errors and unrelated calculation failures do not trigger this recovery.

### Install additional ShakeMap models

Skip this section if your chosen models already load. Each `modules.conf`
entry pairs a model class with its Python module. If a check reports a missing
import, first verify the spelling and installed version.

For a new model, have the image maintainer add a compatible implementation to
the build stage in `../shakemap-docker/Dockerfile` that installs packages into
`/opt/shakemap-env`. The final stage copies that environment. A host install or
a Python file alongside `model.conf` will not install the model in ShakeMap.
There is no universal installer for custom models.

Build with `make build COMPONENT=shakemap`, then follow the
[finalization instructions](#data-initialization-and-ownership). Repeat the
profile check and a representative calculation before using the model live.

## Upgrade both container mounts

Use this procedure once if an existing installation mounts the runtime in a
container user's home. A restart preserves the old mounts. Keep the existing
host checkout and directory in place. Never replace paths in saved jobs,
databases, historical profiles, manifests or logs.

1. **Drain work on the old versions.** Pause new submissions and incoming
   alerts. Wait for active calculations, evidence capture and deliveries to
   finish. Check the scheduler, outstanding submissions, input ownership and
   ShakeMap queue. Resolve interrupted or uncertain work before proceeding.
   Keep future schedules. An empty ShakeMap queue alone is insufficient.
2. **Stop and preserve both containers.** Use the old release's
   [stop procedure](#stop-and-restart). Confirm both containers have stopped
   and inspect their images, mounts and writable layers.

   ```sh
   docker inspect --format '{{.Name}} {{.State.Status}} {{.Image}} {{json .Mounts}}' pyfinder-docker shakemap-docker
   docker diff pyfinder-docker
   docker diff shakemap-docker
   ```

   Verify that both use this checkout's real `runtime/` and that ShakeMap
   also mounts the three read-only data folders. Preserve the previous images,
   revisions, container-only files, `deployment.env` and a consistent backup of
   the whole runtime, including hidden files, SQLite sidecars and permissions.
   Check that you can restore the backup at the same absolute path.
3. **Review before replacement.** Do not combine this change with staged
   grid replacements, ownership repairs or unreviewed dependency and provider
   upgrades. Check UID 1000 access first. Finalization can activate staged
   grids and repair writable directories. Stop if either would change existing
   data. For any operator profile you actually use, check that its active
   references use the new container paths. Earlier automatic input and valid
   alert-file settings are translated in memory. Use `/runtime/pyfinder/`
   when next editing the alert path.
4. **Replace only the verified, stopped containers.** After checking the
   backups, remove the two stopped containers with
   `docker rm pyfinder-docker shakemap-docker`. This discards their writable
   layers. Keep the host directory and images. Use compatible revisions of
   all three repositories, temporarily disable integration as for installation,
   [build both images](../README.md#build-both-images), validate the existing
   grids and [finalize ShakeMap](../README.md#start-shakemap-and-run-the-global-test).
5. **Verify before resuming.** Follow the [caller checks](../README.md#4-check-pyfinder-before-starting-live-processing).
   Verify retained events, archives, input and product checksums and the new
   test sequence. Inspect the mounts for `/runtime` and confirm that ShakeMap's
   `shared_service_root` still names the original host `runtime/shakemap`.
   Resume only after checking pending work and the operators' chosen routes.

If checks fail, keep intake closed. Preserve failure evidence, restore the
original images, settings and consistent snapshot at its original location
and recreate the previous deployment. Reconcile any newly accepted work
before restoring a snapshot so it cannot be lost.

## Upgrade the caller

The caller is the PyFinder container. Use this procedure when changing its
image, packaged coverage or container settings. A restart alone reuses the
existing image and settings.

> **Upgrading an existing installation?** Git tracks `deployment.env.example`.
> Your local `deployment.env` stays unchanged after `git pull` and `make setup`.
> Setup identifies obsolete settings by name and line number. If
> `SHAKEMAP_RUNTIME_ROOT` or `PYFINDER_SHAKEMAP_INPUT_DIRECTORY` still uses
> the default path, you can remove that line. If setup reports a different
> path, confirm that your data is in `pyfinder-deploy/runtime/` before removing
> the line. Setup never moves data.

### 1. Save files before removing PyFinder

Let current work finish, then stop PyFinder and inspect its local changes.

```sh
make stop COMPONENT=pyfinder
docker diff pyfinder-docker
```

**Pause here.** Review the listed files. Copy anything you need from the stopped
container to a safe host location. Replace both paths below with an actual
container file and an unused destination in an existing private folder.

```sh
docker cp pyfinder-docker:/path/to/file /absolute/path/to/backup/file
```

Verify the saved files. Preserve `deployment.env` and the entire mounted
`runtime/`, including the queue, credentials, data and results. The copy
example covers a container file only.

**Removal discards remaining container-only files.** Once you have checked
the backups, remove just the stopped PyFinder container.

```sh
docker rm pyfinder-docker
```

### 2. Choose a build

Use compatible revisions of PyFinder and the deployment tools. Review the
regional mapping, connection, timeout, overwrite and email settings. Set
`PYFINDER_SHAKEMAP_ENABLED=false` in `deployment.env` for the checks.

**Ordinary rebuild** uses Docker's cache.

```sh
make build COMPONENT=pyfinder
```

**To refresh ParamWS instead**, confirm the required change is published on
its official `master` branch. A cached build can retain an earlier dependency.
Use this alternative with the sibling checkout layout.

```sh
docker build --no-cache --platform linux/amd64 --tag pyfinder:dev ../pyfinder
```

### 3. Verify and resume

Follow [the checks before live processing](../README.md#4-check-pyfinder-before-starting-live-processing)
while the PyFinder container is absent. Compare `paramws_commit` in the
`PYFINDER_IMAGE_RESULT` output of `make verify-image` with the revision you
intend to deploy. Test the required behavior separately for a dependency change.

After reviewing the queue and email, follow the [live startup steps](../README.md#5-start-and-operate-pyfinder).
Previously prepared calculations keep their profile, inputs and overwrite
policy. An upgrade requires no scheduler reset.

## Logs and troubleshooting

Use `make status` for container state and `make check` for problems and suggested
actions. Both are read-only. See [verification](verification.md) for how to
interpret each check, including expected issues before live startup.

| Where to look | What you'll find |
| --- | --- |
| `runtime/shakemap/logs/operations.log` | Finalization and startup stages, outcomes and errors |
| `runtime/shakemap/logs/service.log` | ShakeMap startup, requests and runtime messages |
| `runtime/shakemap/.service/events/<id>/logs/` | Current calculation's `service.log` and `shake.log` |
| `runtime/shakemap/.service/archive/<id>-<UTC>/service/logs/` | Earlier logs when a result was archived |
| `runtime/pyfinder/logs/` and the paths PyFinder prints | Monitoring, providers and individual runs |
| Report folder chosen for `make verify-caller` | `stdout.log`, `stderr.log` and `summary.json` |

To check the stations sent to FinDer, open `pyfinder_amplitudes_to_Finder.txt`
beside the input `data_0` in `runtime/pyfinder/runs/<calculation-id>/` or
`runtime/pyfinder/playbacks/<calculation-id>/`. Check the header before
reading the codes. New companions use `NET.STA.CHA.LOC`. Earlier PyFinder
companions with a header starting `# SNCL` put location before channel.
Five-column input follows the order of the companion from the same attempt.
FinDer's processed `temp_data/<FinDer ID>/data_0` uses channel before location.
A rerun can replace these inputs. For an earlier attempt, use its captured
attachment if available. Keep historical files and queued attachments intact.

For a quick check, run `docker logs --tail 100 pyfinder-docker` or
`docker logs --tail 100 shakemap-docker`. For a failed installation, read
`tail -n 100 runtime/shakemap/logs/operations.log` and the terminal output.
Build output and very early errors may appear only in the terminal.

Top-level logs continue across restarts. They do not rotate or get archived
with calculations automatically. Preserve the history you need and manage old
logs while the services are stopped.

| Problem | Next step |
| --- | --- |
| `No such image: shakemap-docker:latest` during finalization | Run `make build COMPONENT=shakemap` on the same Docker host. After it succeeds, retry `make finalize COMPONENT=shakemap`. Keep the grids you already prepared. Older versions may label this error as a mount inspection failure. |
| Missing image | Build the named component and repeat its checks. |
| A PyFinder container already exists during verification | Follow the [upgrade procedure](#upgrade-the-caller) even if the container is stopped. |
| Image, settings or mounts have changed | Confirm the checkout and settings. Replace PyFinder using the upgrade procedure or [finalize ShakeMap](#data-initialization-and-ownership) as appropriate. |
| `denied: denied` fetching `ghcr.io/sceylan/finder-base` | [Check the GitHub account, token and package access](../README.md#access-to-the-finder-base-image). |
| Docker warns about the legacy builder | [Check Buildx](#check-buildx). |
| Access denied on a runtime file or folder | [Check the affected path and permissions](#fix-permission-errors). |
| Missing or invalid global file | Inspect this checkout's runtime and follow [data preparation](data-preparation.md#global-grids). Preserve existing files until you know why validation failed. |
| Regional file or module missing | Check the reported path inside the container and the profile's [file list](data-preparation.md#regional-file-checklist). Review [additional models](#install-additional-shakemap-models) for import errors. |

### Check Buildx

The [legacy builder warning](https://docs.docker.com/engine/deprecated/#legacy-builder-fallback)
means Docker fell back to its older builder. A registry denial is a separate
problem. PyFinder's Dockerfile uses BuildKit features such as `COPY --chmod`.

Run `docker buildx version` on the build machine. If the command fails, install
or repair the Buildx plugin for your Docker installation. For example, the
[official Docker packages for Ubuntu](https://docs.docker.com/engine/install/ubuntu/#install-using-the-apt-repository)
provide `docker-buildx-plugin`. Once the command prints a version, return to
[the build step](../README.md#build-both-images).

## Stop and restart

**To stop**, let current work finish. Stop PyFinder first so it stops submitting
jobs. Check for remaining ShakeMap work before stopping ShakeMap. Use the
published port if yours differs from `9010`.

```sh
make stop COMPONENT=pyfinder
shake-in-docker --url http://127.0.0.1:9010 queue
```

Repeat the queue check until `capacity.queued` and `capacity.running` both
reach zero, then stop the service.

```sh
make stop COMPONENT=shakemap
```

Stopping keeps the containers and runtime data. The installation does not
provide an automatic restart supervisor.

**To resume** a finalized installation with unchanged settings, start
ShakeMap first. Leave PyFinder stopped while checking for overdue work.

```sh
make start COMPONENT=shakemap
make check
```

The stopped PyFinder container is expected to show `BLOCKED` and the command
can return an error. Read the queue finding separately. If the queue cannot
be inspected, identify any active writer or unresolved database state first.
Resolve unexpected problems and decide whether overdue work should run.

**Starting PyFinder resumes pending work and can send configured email.**
Once ready, start it and verify both containers.

```sh
make start COMPONENT=pyfinder
make verify
```

## Deliberate scheduler reset

**This permanently deletes all scheduled rows without asking for confirmation.**
It clears pending work, work in progress and completed history in `event_tracker`
in `runtime/pyfinder/state/scheduled_queries.sqlite3`. Skip this step for
normal restarts and upgrades.

First stop PyFinder and any other process writing to this database.

```sh
make stop COMPONENT=pyfinder
```

Review the queue with `make check` and back up any history you need. Only if
you intend to clear every scheduled row in this checkout, run the following
command on its own.

```sh
make reset
```

The command refuses an unknown Docker state, a redirected file, a busy writer
or an unfamiliar schema. An absent database stays absent. It leaves other
tables, playback state, data, products and logs intact. It cannot cancel
accepted ShakeMap jobs or pending mail. If ShakeMap is still running, resume
at the queue check in the [restart procedure](#stop-and-restart).

## Real playback

Playback uses current observations for selected events. It requires a running,
compatible PyFinder container and an available ShakeMap service. Continuous
monitoring stays active and can process new alerts at the same time.

To see the built-in event IDs without calculating anything, run
`../pyfinder/scripts/pyfinder playback --list`.

**This example runs a real calculation.** Replace the event ID as needed.
It disables email for this playback only and archives any earlier ShakeMap
result for the same ID. It does not back up PyFinder workspaces.

```sh
PYFINDER_ALERT_CONFIG='' PYFINDER_SHAKEMAP_OVERWRITE=false \
  ../pyfinder/scripts/pyfinder playback --event-ids 20230206_0000008
```

- Supply multiple IDs separated by spaces to run more events. Omitting
  `--event-ids` runs the built-in list.
- The default is one immediate calculation per event. Add `--full-schedule`
  for follow-ups. Adding `--fast` makes those follow-ups due two minutes apart.
  Completion times depend on the queue and calculation duration.
- Use the printed workspace, log and database paths to review the run. Playback
  has a separate database under `runtime/pyfinder/state/playbacks/`. A nonzero
  exit needs investigation. Check an uncertain submission before trying again.
  Each invocation starts new work.

For all options, use `../pyfinder/scripts/pyfinder playback --help`.
