# Installation and operations

For a new installation, follow the [README](../README.md) in order. Return here
when you need to change settings, resolve an error or maintain a running system.

- [Connect PyFinder to ShakeMap](#settings-and-connectivity) or [configure email](#overwrite-and-email-settings)
- [Prepare data](#data-initialization-and-ownership) or [fix permission errors](#fix-permission-errors)
- [Configure a region](#regional-configuration) or [install a ShakeMap model](#install-additional-shakemap-models)
- [Upgrade PyFinder](#upgrade-the-caller), [find logs](#logs-and-troubleshooting) or [restart](#stop-and-restart)
- [Reset the scheduler](#deliberate-scheduler-reset) or [run playback](#real-playback)

## Host prerequisites

Use Docker with a running daemon, Bash, Make, Git and Python 3.11 or newer.
Builds and downloads need network access. Resolve certificate or checksum errors
before continuing. The host runs the management tools and the `shake-in-docker`
client. Docker runs PyFinder, ParamWS, FinDer and ShakeMap.

Choose a writable workspace anywhere on the host. Keep the three repositories
together and the Python environment in their common parent.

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
command -v python
python --version
```

Confirm that Python comes from the workspace's `.venv/bin` and is at least 3.11.
Reuse the environment across sessions. If the tools are missing, follow the
[host setup instructions](../README.md#1-prepare-your-workspace-and-host-tools).
[Developer tests](verification.md#optional-developer-host-tests) have extra requirements.

| Component | Image | Container |
| --- | --- | --- |
| PyFinder | `pyfinder:dev` | `pyfinder-docker` |
| ShakeMap | `shakemap-docker:latest` | `shakemap-docker` |

FinDer comes from the required `ghcr.io/sceylan/finder-base:gmt5` base image.
The legacy `pyfinder-docker` repository is separate and unnecessary here.

## Settings and connectivity

Run `make setup` to create missing PyFinder folders and copy
[the settings template](../deployment.env.example) to `deployment.env` if absent.
Setup preserves existing files and ownership. To find the three host paths,
run these commands and copy the results in order into the settings below.

```sh
(cd ../pyfinder && pwd -P)
(cd ../shakemap-docker && pwd -P)
(cd runtime && pwd -P)
```

| Output | Setting in `deployment.env` |
| --- | --- |
| First | `PYFINDER_REPOSITORY` |
| Second | `SHAKEMAP_REPOSITORY` |
| Third | `SHAKEMAP_RUNTIME_ROOT` |

**The shared folder is fixed.** Both containers use this checkout's
`pyfinder-deploy/runtime`. The third setting confirms its full physical path.
A different directory or a symbolic link fails validation. Alternate settings
files do not change this rule. Setup never moves data.

- Use one literal `KEY=value` per line. Spaces inside paths are fine.
- Omit quotes, `export`, inline comments and shell shortcuts such as `~` and
  `$HOME`. Keep all required settings and avoid duplicate or unknown keys.
- Remove the obsolete `PYFINDER_SHAKEMAP_CONFIGURATION` if present. It causes a
  warning and has no effect. [Regional configuration](#regional-configuration)
  controls the profile for each event.

### Choose the ShakeMap URL

ShakeMap listens on port `9010` inside its container. `SHAKEMAP_PORT` sets the
port exposed on the host. Set `PYFINDER_SHAKEMAP_URL` to the host address
**as seen from PyFinder** with that exposed port. Use an HTTP or HTTPS URL
without credentials, a query or a fragment.

**Docker Desktop.** For the default port, save these values in `deployment.env`.

```text
SHAKEMAP_PORT=9010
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
SHAKEMAP_PORT=9010
PYFINDER_SHAKEMAP_URL=http://172.17.0.1:9010
```

**Other networks.** For rootless Docker, a remote daemon, custom networking
or an unexpected bridge result, confirm the reachable address and port with the
Docker administrator. Check the port binding and firewall. The launcher uses
Docker's default bridge and adds no hostname mapping on Linux. Do not assume
`shakemap-docker` resolves by name.

If you publish port `19010`, change both settings accordingly. A host command
such as `shake-in-docker --url http://127.0.0.1:19010 health` can use the local
Docker host's loopback address. Inside PyFinder, that address points back to
PyFinder itself.

| Other setting | What to do |
| --- | --- |
| `SHAKEMAP_MAX_CONCURRENT` | Set the maximum simultaneous calculations to a positive integer. The default is 10. |
| `PYFINDER_SHAKEMAP_INPUT_DIRECTORY` | Keep `/home/sysop/runtime/shakemap/data/inputs` inside the containers. |
| `PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS` | Set a positive request timeout in seconds. The default is 30. |
| `PYFINDER_SHAKEMAP_ENABLED` | Keep `false` during installation checks. Set `true` only when ready for live processing. |

After building both images and finalizing ShakeMap, run the
[connection check from PyFinder](verification.md#check-the-shakemap-connection).
A successful request from the host alone leaves container access untested.

### Overwrite and email settings

**Decide what to keep before reusing calculation IDs.** With
`PYFINDER_SHAKEMAP_OVERWRITE=true` (the default), ShakeMap discards the previous
service records and products for a reused ID. Set it to `false` to archive both
before recalculation. Neither mode merges individual files.

**To disable email**, leave `PYFINDER_ALERT_CONFIG=` empty. Removing the line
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
  "to": ["operator@example.org"],
  "subject": "PyFinder event alert"
}
```

Set the **container path** in `deployment.env`.

```text
PYFINDER_ALERT_CONFIG=/home/sysop/runtime/pyfinder/alerts.json
```

- Use `tls` for a server that requires TLS from the start of the connection.
  The optional `timeout` defaults to 30 seconds and must be positive and at most 300.
- The example sends reports for `SUCCESS` and `FAILED` outcomes. For separate
  audiences, replace the `"to"` entry with an `"alert_lists"` array. Each entry
  needs a unique `name`, a list of `recipients`, a list of `outcomes` and a list
  of `required_attachments`. Outcomes also support `INTERRUPTED` and `UNKNOWN`.
  Use an empty attachment list if all files are optional. A missing required
  file blocks delivery.
- Check recipients and the server before starting. Invalid configuration can
  prevent startup. Deployment checks send no test mail. Confirm a real report
  reached its intended recipient before relying on delivery.

**Inspect continuous delivery** with PyFinder running. This command sends no mail.

```sh
docker exec pyfinder-docker python3.12 -m pyfinder.services.alert_delivery \
  --database /home/sysop/runtime/pyfinder/state/scheduled_queries.sqlite3 list
```

Pending deliveries may resume on restart. A changed audience can block pending
mail. For a confirmed `FAILED` delivery, fix the cause first. To request another
attempt, replace `list` in the command with `retry-failed <execution-id> <audience>`
using the two values from the report. The running PyFinder process sends
requeued mail. Investigate `UNKNOWN` or `PARTIAL` outcomes with the mail operator
to avoid duplicate delivery. The retry command refuses these outcomes.

## Data, initialization and ownership

Follow the [data preparation guide](data-preparation.md) to import downloaded
files, fetch missing grids, check replacements and prepare regional datasets.
The required global files are `global_vs30.grd` and `topo_30sec.grd`.

Both containers see the entire host `runtime/` folder at `/home/sysop/runtime`.
The account with user and group IDs `1000:1000` needs access to these paths.

| Location under `runtime/` | Use |
| --- | --- |
| `pyfinder/` | PyFinder writes its queue in `state/` and its logs and results in `logs/`, `runs/` and `playbacks/`. |
| `shakemap/data/inputs/` | PyFinder prepares inputs here for ShakeMap. |
| `shakemap/products/`, `shakemap/logs/`, `shakemap/.service/` | ShakeMap writes results, logs and job records here. |
| `shakemap/data/global/`, `shakemap/data/regional/`, `shakemap/data/test/` | ShakeMap mounts these datasets read-only. PyFinder's shared mount does not enforce that restriction. |

**Before finalizing**, let accepted work finish and preserve any previous
`shakemap-docker-verification` results you need. Finalization may replace the
ShakeMap container and overwrites that test ID. It activates any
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

**Cannot read scientific files.** Use the reported command to grant read
access to an existing file or folder under `global/`, `regional/` or `test/`.
For example, if the problem concerns only the global VS30 folder, run this
from the deployment checkout.

```sh
../shakemap-docker/scripts/fix-shakemap-permissions.sh \
  --runtime-root "$(pwd -P)/runtime" --target global/vs30
```

Replace `global/vs30` with the reported path relative to `shakemap/data/`.
The helper adds read and directory traversal access. It cannot fix an
inaccessible external source file or grant write access for a download.
Repeat the failed data check.

**ShakeMap cannot write.** Finalization first tries a limited repair for a
confirmed permission error. If that fails because the operator lacks authority,
review the printed repair command. It affects only `products/`, `logs/`,
`.service/` and `data/inputs/` under `runtime/shakemap/`.

1. Let accepted work finish, [stop both containers](#stop-and-restart) and
   stop other writers. Check that the host operator will retain access to
   private files after ownership transfers to user ID 1000.
2. Run the printed `repair-shakemap-writable-paths.sh` command with its exact
   absolute paths. The command below shows the helper and runtime in this
   layout. Use `sudo` only if the reported failure confirms insufficient
   privileges and the helper directs you to do so.

   ```sh
   ../shakemap-docker/scripts/repair-shakemap-writable-paths.sh \
     --runtime-root "$(pwd -P)/runtime"
   ```

3. Run `make finalize COMPONENT=shakemap` as your normal user. Check the result
   before restarting PyFinder.

**PyFinder cannot write.** Check access for user and group `1000:1000` on the
specific PyFinder folder or shared input path. Arrange access with the host
administrator and repeat the failed check. ShakeMap's repair helper does not
manage `runtime/pyfinder/`.

## Regional configuration

Choose the settings that fit your scientific workflow. FinDer calculates the
earthquake solution. PyFinder uses the location in that solution to select a
ShakeMap profile independently. The [data preparation guide](data-preparation.md)
lists the files each supplied ShakeMap profile needs and where to put them.

### Configure FinDer profiles

Before building PyFinder, open `../pyfinder/pyfinder/finderconfigs/profiles.py`.

1. Keep `GLOBAL_PROFILE`. Review the entries in `REGIONAL_PROFILES`. Each
   `FinderConfigProfile` has a name, a complete configuration and a boundary
   filename. The supplied settings come from `globalconfig.py`, `italy.py` and
   `switzerland.py` in the same folder.
2. Retain or remove regional entries as appropriate. To add one, define a
   complete settings dictionary in that package, import it in `profiles.py` and
   follow an existing entry. Match the keys in the global dictionary. Missing
   values are not filled from global settings. Keep `DATA_FOLDER`, which
   PyFinder replaces with the calculation's working directory.
3. Place each registered file in `../pyfinder/pyfinder/extern/finder_regional_wkt/`.
   Use Well-Known Text (WKT) `POLYGON` or `MULTIPOLYGON` geometry with WGS84
   coordinates in longitude, latitude order. FinDer uses the first matching
   area in the list, including its boundary. An uncovered location uses global.
   An unusable registered boundary also triggers global and a diagnostic.
4. Check that the templates, IDs and paths exist inside the FinDer image or
   shared runtime. Host paths outside the mount are unavailable there.

The PyFinder image includes these files. For an existing deployment, follow
[Upgrade the caller](#upgrade-the-caller) after editing them. The image check
can verify file presence. To check which settings an event uses, run a
representative [playback](#real-playback), find `Selected FinDer configuration:`
in its log and review `finder_file.config` against your intended settings.

### Choose ShakeMap coverage and native files

Use the [coverage example](../README.md#3-choose-the-configurations-for-your-regions)
to map one or more area labels to boundary files and ShakeMap profile names.
PyFinder checks the coordinates it writes to `event.xml`. Areas can span
borders, share a profile or differ from FinDer's regions.

- Use `../pyfinder/pyfinder/extern/shakemap_regional_wkt/` for these WKT files.
  Follow the geometry and coordinate rules above. Rebuild and replace PyFinder
  after changing them or their mapping.
- Multiple matches for the same profile select it once, including on borders.
  No match uses global. Conflicting profiles or an unusable registered boundary
  produce a warning and select global.
- Install the actual ShakeMap configuration, grids and model selection polygons
  under `runtime/shakemap/data/` as described in [data preparation](data-preparation.md).
  These runtime edits need no PyFinder rebuild. Test each profile using the
  [regional test](../README.md#5-install-and-test-your-shakemap-profiles)
  before relying on its results.

PyFinder attempts the selected profile even when its files are incomplete.
ShakeMap runs only the requested profile. After a confirmed regional
configuration failure eligible for recovery, PyFinder may submit one separate
global request with the same ID and overwrite setting. It records both attempts.
Uncertain acceptance, read errors and unrelated calculation failures do not
trigger this recovery.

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

## Upgrade the caller

The caller is the PyFinder container. Use this procedure when changing its
image, packaged coverage or container settings. A restart alone reuses the
existing image and settings.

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

Follow [the checks before live processing](../README.md#6-check-pyfinder-before-starting-live-processing)
while the PyFinder container is absent. Compare `paramws_commit` in the
`PYFINDER_IMAGE_RESULT` output of `make verify-image` with the revision you
intend to deploy. Test the required behavior separately for a dependency change.

After reviewing the queue and email, follow the [live startup steps](../README.md#7-start-and-operate-pyfinder).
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

For a quick check, run `docker logs --tail 100 pyfinder-docker` or
`docker logs --tail 100 shakemap-docker`. For a failed installation, read
`tail -n 100 runtime/shakemap/logs/operations.log` and the terminal output.
Build output and very early errors may appear only in the terminal.

Top-level logs continue across restarts. They do not rotate or get archived
with calculations automatically. Preserve the history you need and manage old
logs while the services are stopped.

| Problem | Next step |
| --- | --- |
| Missing image | Build the named component and repeat its checks. |
| A PyFinder container already exists during verification | Follow the [upgrade procedure](#upgrade-the-caller) even if the container is stopped. |
| Image, settings or mounts have changed | Confirm the checkout and settings. Replace PyFinder using the upgrade procedure or [finalize ShakeMap](#data-initialization-and-ownership) as appropriate. |
| Access denied | [Check the affected path and permissions](#fix-permission-errors). |
| Missing or invalid global file | Inspect this checkout's runtime and follow [data preparation](data-preparation.md#global-grids). Preserve existing files until you know why validation failed. |
| Regional file or module missing | Check the reported path inside the container and the profile's [file list](data-preparation.md#regional-file-checklist). Review [additional models](#install-additional-shakemap-models) for import errors. |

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
