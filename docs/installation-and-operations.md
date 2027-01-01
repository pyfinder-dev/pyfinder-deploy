# Installation and operations

For a new installation, follow the [Mac and Linux guide](../README.md).
For maintenance, run one command at a time from `pyfinder-deploy`.
All copies of the project on the same Docker host share the same container
names and image tags. Pause other changes to those resources and files while you work.

| Task | Where to start |
| --- | --- |
| Prepare the host | [Prerequisites](#host-prerequisites) and [FinDer image access](#access-to-the-finder-base-image) |
| Change defaults | [Paths and network](#settings-and-connectivity), [email and result history](#overwrite-and-email-settings) |
| Resume after an error | [Retry installation](#retry-an-installation), [logs](#logs-and-troubleshooting) or [permissions](#fix-permission-errors) |
| Manage services | [Start](#start-live-processing), [stop and restart](#stop-and-restart) or [clean up Docker resources](#clean-up-docker-resources) |
| Update a deployment | [Network upgrade](#network-upgrade), [PyFinder](#upgrade-the-caller), [ShakeMap](#upgrade-shakemap) or [older mounts](#upgrade-both-container-mounts) |
| Prepare data or test a calculation | [Data](data-preparation.md), [coverage](#regional-configuration), [verification](verification.md) or [playback](#real-playback) |
| Run individual steps | [Component commands and options](../scripts/README.md) |

## Host prerequisites

Run the commands on the computer running Docker. Check the
[requirements for your system](../README.md#1-check-what-you-need).
Even on an Arm computer, Docker must be able to build and run the
`linux/amd64` PyFinder image. Resolve certificate or checksum errors
before continuing.

The management tools and the `shake-in-docker` client run on your computer.
PyFinder, ParamWS, FinDer and ShakeMap run in Docker.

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
newer. Follow the [Python setup steps](../README.md#3-prepare-python)
if the environment is missing.

`make install` installs the host tools on a new deployment. For manual setup
or to restore missing tools on an existing host, use the active workspace
environment and run `python -m pip install -e ../shakemap-docker`.

[Developer tests](verification.md#optional-developer-host-tests) have extra requirements.

| Component | Image | Container |
| --- | --- | --- |
| PyFinder | `pyfinder:dev` | `pyfinder-docker` |
| ShakeMap | `shakemap-docker:latest` | `shakemap-docker` |

The legacy `pyfinder-docker` repository is separate and unnecessary here.

### Access to the FinDer base image

PyFinder builds from `ghcr.io/sceylan/finder-base:gmt5`. GitHub can grant
access to the source repository and image separately. If Docker can already
pull this image, skip the sign-in steps.

For a first sign-in or a registry denial, use the account that runs `make install`
on the build machine.

1. Confirm your GitHub account can read the `sceylan/finder-base` package.
   If needed, ask the package owner for access.
2. Use a [GitHub personal access token (classic)](https://github.com/settings/tokens/new?scopes=read:packages)
   with `read:packages`. [Authorize it for single sign-on](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-with-a-personal-access-token-classic)
   if your organization requires it.
3. Substitute your GitHub username below. Paste the token only at Docker's
   password prompt. Keep it out of commands and `deployment.env`.

```sh
docker login ghcr.io --username YOUR_GITHUB_USERNAME
docker pull --platform linux/amd64 ghcr.io/sceylan/finder-base:gmt5
```

If login succeeds but the pull is denied, recheck token permissions and ask the
owner to confirm package access and availability of the `gmt5` tag.

## Retry an installation

Read the first error, then run `make status` and `make check`. A missing or
stopped PyFinder container can make the standalone check report `BLOCKED`
before startup. [Review the other findings](verification.md#before-activation)
before continuing. Keep your settings and data in place.

When retrying grid preparation, repeat any [local grid paths](data-preparation.md#use-files-you-already-have)
you supplied with `VS30_SOURCE` or `TOPO_SOURCE`. The installer doesn't
save them. If you used `EVIDENCE` and a report was created, choose
a [new path](verification.md#find-the-report).

| What you find | How to proceed |
| --- | --- |
| Neither container exists | Fix the reported build, [settings](#settings-and-connectivity), [data](data-preparation.md) or [permission](#fix-permission-errors) issue and rerun `make install`. It can reuse cached builds and valid grids. |
| ShakeMap is ready and PyFinder is absent | Correct the error and repeat `make install`. Expect `Using the existing ready ShakeMap service.` and the PyFinder checks. It skips builds, host tool installation, grid imports and finalization. If the PyFinder image needs rebuilding, run `make build COMPONENT=pyfinder` first. |
| ShakeMap is stopped and PyFinder is stopped or absent | If finalization succeeded and the settings are unchanged, use `make start`. If finalization failed, see below. |
| PyFinder exists but ShakeMap is missing, or PyFinder is running alone | For a previously finalized service with the same image, runtime and settings, run `make start COMPONENT=shakemap`. This can recreate a missing container. Once ready, run `make start`. If readiness cannot be confirmed, review finalization below. |
| PyFinder exists and ShakeMap is ready | `make install` refuses to replace PyFinder. Use [restart](#stop-and-restart) for unchanged settings or [upgrade PyFinder](#upgrade-the-caller) for a replacement. |
| An image or mount is unfamiliar | Check the Docker context, image IDs and mount sources against this checkout. Resolve the conflict with the owner. An older installation may need [mount migration](#upgrade-both-container-mounts). |

**Failed finalization.** Read [the operations log](#logs-and-troubleshooting).
A stopped test container may remain. Check its ownership, preserve any files
you need and resolve unfinished work. Correct the failure before
[repeating finalization](#data-initialization-and-ownership). When ShakeMap
is ready and PyFinder absent, run `make install` to finish verification.

## Start live processing

Run `make start` in a terminal. What happens depends on PyFinder's state.

| PyFinder container | What `make start` does |
| --- | --- |
| Missing | Checks the image and connection again in temporary containers. |
| Stopped | Checks the saved settings and network. After approval, PyFinder checks ShakeMap before it opens the queue. |
| Running | Checks the connection from the running PyFinder container. Leaves the listener running and skips the new listener check. |

Before launching PyFinder, the command restarts a stopped, finalized
ShakeMap service if needed. It checks readiness and reviews the queue.

1. Review overdue work, email policy and warnings. If a required regional
   profile needs review, leave PyFinder offline and [check that region](verification.md#check-a-regional-calculation).
   Global recovery can fail. Investigate any remaining
   `processing` rows before restarting. PyFinder marks abandoned rows as
   failed at startup. If the queue cannot be read, check for a writer or
   interrupted database activity. Preserve SQLite sidecar files.
2. Type **`START`** to process live events and resume pending work. The
   command rechecks the deployment and queue and sets
   `PYFINDER_SHAKEMAP_ENABLED=true` if needed. A blank response cancels
   PyFinder startup. ShakeMap may already be running.
3. [Confirm the EMSC connection and both containers](../README.md#6-confirm-both-containers-are-running).
   [Verification](verification.md) explains which checks run calculations.

**If startup fails after approval, check `make status` first.** The setting
may already be enabled. If PyFinder exited, run `docker logs pyfinder-docker`.
An unsuccessful ShakeMap check at process startup prevents the listener and
scheduler from starting. If a later check fails, PyFinder may already be live.
Run `make verify` and check the [current listener log](verification.md#after-startup).
Use `make stop` if processing should cease.

## Stop and restart

**Before planned maintenance**, stop external clients and scheduled scripts
from submitting work. Let playback and other in-container commands finish.
PyFinder has no separate pause command. Its EMSC listener can receive alerts
and its scheduler can start due jobs until shutdown begins. Check the
[PyFinder logs](#logs-and-troubleshooting) for unfinished calculations,
result collection and deliveries. Check ShakeMap's queue while the service
is running, using your configured host port.

```sh
shake-in-docker --url http://127.0.0.1:9010 queue
```

When `capacity.queued` and `capacity.running` are both zero and PyFinder
has finished its work, run `make stop`. It stops PyFinder first. If
PyFinder has yet to record a final ShakeMap result, it can mark the local
run failed with an `INTERRUPTED` outcome. A later ShakeMap success does
not reopen that run. Shutdown can also send pending email if configured.

The command then waits up to five minutes for ShakeMap's queue to empty.
If jobs remain or the queue cannot be checked, ShakeMap stays running.
Check `make status` and the service logs, resolve the problem and retry
`make stop`. Both containers, settings and mounted data stay in place.
To resume, [run `make start`](#start-live-processing).

**Individual stops** with `COMPONENT=pyfinder` or `COMPONENT=shakemap`
select by Docker name and skip the checkout and queue checks. Verify the
Docker host, container and mounts first. The individual PyFinder stop also
uses Docker's normal timeout and skips the playback check.

### Check for unfinished work before replacement

After PyFinder stops, run `make check` and read the **PyFinder queue** result.
Stopped containers can make the overall check report `BLOCKED`. The check
skips a running scheduler and only counts jobs once it can read the database.
Investigate any `processing` rows or unknown queue state. Keep future schedules
and review overdue work before restarting.

An empty ShakeMap queue alone cannot confirm PyFinder saved every result.
Before removing containers or changing the URL, review the
[shutdown logs](#logs-and-troubleshooting) for interruptions. In a consistent
backup, check `runtime/shakemap/data/inputs/.pyfinder-locks/`. Empty files
are normal. A nonempty file names the execution and database that still own
the calculation. Leave these files intact.

For saved work, use a SQLite viewer in read-only mode. Open the backup of
`runtime/pyfinder/state/scheduled_queries.sqlite3` and any affected playback
databases under `runtime/pyfinder/state/playbacks/`. Check these tables
where present.

| Table | Investigate |
| --- | --- |
| `shakemap_scheduled_attempts` | Unfinished attempts (`finalized=0`). |
| `shakemap_submissions` | `submission_state` is `SUBMITTING` or `UNCERTAIN`. For `ACCEPTED`, investigate any `last_error` or missing final result (`details.status` in `observation_json` must be `SUCCESS` or `FAILED`). |
| `shakemap_evidence_holds` | Any rows. PyFinder could not finish saving a result. |
| `alert_deliveries` | [Mail](#overwrite-and-email-settings) marked `PENDING`, `SENDING`, `UNKNOWN` or `PARTIAL`. |

Until outstanding work is resolved, **keep the old containers and settings**.
Prepared requests and accepted jobs are tied to their original URL. Match attempts
to service logs by calculation ID and recorded sequence. Never guess whether
an uncertain request was accepted or resubmit it to find out.

## Clean up Docker resources

Use `make clean` only when retiring or rebuilding an installation.
For an ordinary shutdown, use `make stop`. Cleanup preserves
`deployment.env`, the checkout and all mounted `runtime/` files, including
the scheduler, products and application logs. **Removing a container loses
its Docker logs and any files stored only inside it.**

1. [Stop the deployment](#stop-and-restart). Pause all other deployment,
   Docker and runtime changes until cleanup finishes. Check `make status`.
2. Run `make clean` to preview the exact names and IDs. A blank response
   cancels removal. Inspect `docker diff` and `docker logs` for each
   container. [Save the files](#1-save-files-before-removing-pyfinder)
   and logs you need before continuing.
3. Check every **REMOVE** and **KEEP** entry. Only stopped containers
   verified against this checkout and their exclusively used, matching
   images are eligible. Shared tags, rebuilt tags pointing to a different
   image and tags without a matching container stay in place.
4. To proceed, run `make clean` in an interactive terminal, review the new
   preview and type the full phrase shown. If standard input or standard
   error is outside a terminal, the command only previews the removals.

If cleanup reports outstanding work, investigate the scheduler, playback,
mail and ShakeMap records. Leave locks, journals and saved records intact.
[Resetting the scheduler](#deliberate-scheduler-reset) deletes history and
cannot resolve pending submissions. Docker removals happen one at a time.
If interrupted, inspect what remains and review a new preview before retrying.

After both containers are removed, you can update the three checkouts in
place. Check for local edits before pulling. **Keep the deployment checkout
and its absolute path.** Deleting it for a fresh clone would also delete
`deployment.env` and `runtime/`, which Git cannot restore.

Before reinstalling, check the saved URL in `deployment.env`. Replace an
old host gateway with `PYFINDER_SHAKEMAP_URL=http://shakemap-docker:9010`
and set `PYFINDER_SHAKEMAP_ENABLED=false` until startup review.
Run `make install` and then `make start` to reuse your settings and data.
Use `make install NO_CACHE=1` if you also want to skip cached build layers.
Review staged grid changes and pending work before confirming.

## Settings and connectivity

On first use, `make install` creates `deployment.env` from the
[template](../deployment.env.example), fills in the sibling checkout paths and
sets the ShakeMap URL to `http://shakemap-docker:9010` on both Mac and Linux.
It creates missing PyFinder directories before asking for approval.

If the settings are correct, type **`INSTALL`**. To change them, leave the
answer blank. The command exits with `[ERROR] Cancelled.` and keeps the
new settings and folders. Edit `deployment.env`, save it and repeat your
install command with the same [grid options](data-preparation.md#use-files-you-already-have).

If the file already exists, edit it directly. To begin with a blank template,
run `make setup` and fill in the following fields. Save the file before
running `make install` or [building the images yourself](../README.md#stage-1-build-pyfinder-and-shakemap).

| Field | Value |
| --- | --- |
| `PYFINDER_REPOSITORY` | Output of `(cd ../pyfinder && pwd -P)` |
| `SHAKEMAP_REPOSITORY` | Output of `(cd ../shakemap-docker && pwd -P)` |
| `PYFINDER_SHAKEMAP_URL` | `http://shakemap-docker:9010` |

Make uses this checkout's `deployment.env` and `runtime/`. For a different
settings file, use the [component scripts](../scripts/README.md#alternate-settings) with the
same `--config` through verification and startup. Switching to `make start`
would use `deployment.env`. All settings files share one runtime.

- Use one literal `KEY=value` per line. Spaces inside paths are fine.
- Omit quotes, `export`, inline comments and shell shortcuts such as `~` and
  `$HOME`. Keep all required settings and avoid duplicate or unknown keys.
- Older installations may include `PYFINDER_SHAKEMAP_CONFIGURATION`. It causes a
  warning and has no effect. You can remove it at your convenience.

### Choose the ShakeMap URL

| Where you run the client | Default address | With `SHAKEMAP_PORT=19010` |
| --- | --- | --- |
| PyFinder container | `http://shakemap-docker:9010` | `http://shakemap-docker:9010` |
| Docker host | `http://127.0.0.1:9010` | `http://127.0.0.1:19010` |

ShakeMap creates the `pyfinder-shakemap` [Docker bridge](https://docs.docker.com/engine/network/drivers/bridge/)
when it publishes the service. PyFinder uses the container name on that
bridge and retains outbound access to EMSC and observation providers.
Keep unrelated containers off the bridge. If its name is already in use,
inspect `docker network inspect pyfinder-shakemap` and resolve the conflict
with its owner. If PyFinder is already attached, ShakeMap checks that it
belongs to this runtime before publishing.

Keep the default PyFinder URL unless you need another address for the
same service. Before processing work, PyFinder checks the shared host
directory and compares a custom URL's image ID and concurrency limit
with the service on the bridge. Changing the host port requires no
change to the PyFinder URL.

The API has no login. Use a trusted Docker host and run host tools on that
machine. Only the host's IPv4 loopback address is published. Docker
administrators can still attach containers or arrange forwarding.
Use Docker Engine 28 or newer for loopback isolation and review any custom
direct routing. See [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/).

### Network upgrade

For an existing pair of containers, check `PYFINDER_SHAKEMAP_URL` and
`SHAKEMAP_PORT` in `deployment.env`. Inspect the saved Docker settings
even if the containers are stopped.

```sh
docker container inspect --format '{{.Name}} {{.HostConfig.NetworkMode}} {{json .Mounts}}' pyfinder-docker shakemap-docker
docker container inspect --format '{{json .HostConfig.PortBindings}}' shakemap-docker
```

Both containers should mount this checkout's `runtime/` at `/runtime`. With
integration enabled they share `pyfinder-shakemap` and PyFinder normally
uses `http://shakemap-docker:9010`. ShakeMap should publish
`9010/tcp` only on `127.0.0.1` at the configured host port. If a mount
belongs to another checkout, stop here and identify its owner.

For a host gateway URL (such as `host.docker.internal`), the default bridge,
an all-interface binding (empty `HostIp`, `0.0.0.0` or `::`) or a
home-directory mount, schedule a maintenance window for the
[combined upgrade](#upgrade-both-container-mounts). A restart preserves these
settings. For an unchanged current installation, follow
[stop and restart](#stop-and-restart).

### Settings you can leave as supplied

| Setting | Default and when to change it |
| --- | --- |
| `SHAKEMAP_MAX_CONCURRENT` | Allows 10 simultaneous calculations. To change the limit, use a positive integer. |
| `PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS` | Defaults to 30 seconds per request. Use a positive number. PyFinder startup, `make verify-caller` and `make verify` cap this timeout at 10 seconds per readiness request. |

Leave `PYFINDER_SHAKEMAP_ENABLED=false` in a new installation.
[Guided startup](#start-live-processing) enables integration after confirmation.

### Overwrite and email settings

**Prefer a fresh ID for a new calculation.** Reusing an ID discards earlier
service records and products by default. Set `PYFINDER_SHAKEMAP_OVERWRITE=false`
to archive both before recalculation.

**Save any inputs you need separately.** In `runtime/shakemap/data/inputs/<id>/`,
uploads replace files with matching names. A manual submission can pick up
older files left there, including a previous rupture. Inspect the directory
before reuse. PyFinder removes an old `rupture.json` if its new input set
omits that file.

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
for example `pyFinder 20260816_0000360 M5.5 FLORES REGION, INDONESIA`.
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

`make install` shows the planned action and size for each global grid before
approval. [Supply local copies](data-preparation.md#use-files-you-already-have)
or allow the installer to download missing grids. It installs the host tools
if needed, builds both images and checks the selected files.
Finalization prepares the [California verification package](data-preparation.md#installation-test-data), copies missing regional profiles,
checks the grids inside ShakeMap and runs a global calculation. Successful
finalization leaves the service running on the published port.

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

On Linux, check access for both the host operator and the container user,
especially if their IDs differ. Setup creates missing directories with the
host account and leaves existing ownership in place. The image check uses
temporary storage. The [connection check](verification.md#check-the-shakemap-connection)
creates and removes temporary files in `shakemap/data/inputs/`, `pyfinder/`
and its `state/`, `logs/`, `runs/` and `playbacks/` directories.
Check access to existing databases and nested logs separately.
[Fix any access errors](#fix-permission-errors) before starting PyFinder.

**Before repeating finalization**, [check the verification package](data-preparation.md#installation-test-data)
if you need to avoid a download during downtime. For a running deployment,
[let work finish and run `make stop`](#stop-and-restart). Keep PyFinder
stopped until finalization and the checks for your regions succeed.
If the ShakeMap container exists, check `docker diff shakemap-docker`
and save any needed files that exist only in that container. Finalization may
remove and replace the container. It archives the previous test result, activates any
[staged grids](data-preparation.md#replace-an-existing-grid), prepares directories
and checks container access before running a global test.

```sh
make finalize COMPONENT=shakemap
```

Success leaves ShakeMap running. A failure can leave it stopped or unavailable.
Correct the reported problem and repeat the failed step. After success,
[check affected profiles](verification.md#check-a-regional-calculation)
and [resume PyFinder](#start-live-processing) when ready. For a routine
[restart](#stop-and-restart) with unchanged images, data and settings,
skip finalization.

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
   ShakeMap running. If PyFinder is absent, run `make install` to finish
   the checks. Otherwise follow the [restart procedure](#stop-and-restart).

**PyFinder cannot write.** Check access for user and group `1000:1000` on the
specific PyFinder folder or shared input path. Arrange access with the host
administrator and repeat the failed check. ShakeMap's repair helper does not
manage `runtime/pyfinder/`.

## Regional configuration

The PyFinder image includes separate location rules for FinDer and ShakeMap.
A successful global test does not validate every profile. Check the
[required files](data-preparation.md#regional-file-checklist) and run a
[representative calculation](verification.md#check-a-regional-calculation)
for the profiles you intend to use. Warnings do not disable matching routes.

### Configure FinDer profiles

Edit `../pyfinder/pyfinder/finderconfigs/profiles.py`. Keep `GLOBAL_PROFILE`
and register a complete configuration in `REGIONAL_PROFILES` with its WKT
filename. Follow an existing configuration, retaining `DATA_FOLDER`.
Missing keys are not inherited. Boundaries live in
`../pyfinder/pyfinder/extern/finder_regional_wkt/`. Use WGS84 `POLYGON` or
`MULTIPOLYGON` coordinates in longitude, latitude order. First match wins,
including on the boundary. Check the selected configuration in a
[playback](#real-playback) log and its `finder_file.config`.

### Choose ShakeMap coverage and native files

The location of the selected FinDer solution in `event.xml` determines the
requested ShakeMap profile. Edit `shakemap` → `regional-configurations` in
`../pyfinder/pyfinder/pyfinderconfig.py`. Each entry pairs a `wkt` filename in
`../pyfinder/pyfinder/extern/shakemap_regional_wkt/` with a `configuration`
matching a [profile directory](data-preparation.md#choose-the-files).
Keep at least one entry. Outside the mapped areas PyFinder requests global.
See [PyFinder's routing rules](https://github.com/pyfinder-dev/pyfinder#regional-shakemap-selection)
for overlapping boundaries and recovery after a failed request.

Build PyFinder after changing its source or boundaries. For an existing
installation follow the [upgrade procedure](#upgrade-the-caller). Changing
only ShakeMap runtime files requires no PyFinder rebuild.

### Install additional ShakeMap models

Skip this section if your chosen models already load. Each `modules.conf`
entry pairs a model class with its Python module. If a check reports a missing
import, first verify the spelling and installed version.

For a new model, have the image maintainer add a compatible implementation to
the build stage in `../shakemap-docker/Dockerfile` that installs packages into
`/opt/shakemap-env`. The final stage copies that environment. A host install or
a Python file alongside `model.conf` will not install the model in ShakeMap.
There is no universal installer for custom models.

For an existing service, follow [Upgrade ShakeMap](#upgrade-shakemap).
Stop the service before rebuilding so the Docker tag still identifies
the running image during shutdown. For a new deployment use `make install`.
Test the profile and a representative calculation before using the model live.

## Upgrade both container mounts

Use this procedure if the containers use the old network settings or mount
the runtime in a container user's home. A restart preserves both. Keep the existing
host checkout and directory in place. Never replace paths in saved jobs,
databases, historical profiles, manifests or logs.

1. **Drain work on the old versions.** Follow the [planned stop precautions](#stop-and-restart).
   Check the ShakeMap queue while it is still running. Wait for calculations,
   result collection and deliveries to finish.
2. **Stop and preserve both containers.** If both mount `/runtime` and the
   images and settings still match, [`make stop`](#stop-and-restart) accepts
   the old port binding for draining. For home-directory mounts, use the old
   release's shutdown instructions. Stop PyFinder first, then ShakeMap once
   its queue is empty. Confirm both have stopped and inspect their images,
   mounts and writable layers.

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
3. **[Check for unfinished work](#check-for-unfinished-work-before-replacement)**
   after shutdown, while the original URL and both containers are still in place.
   Do not combine this change with staged grid replacements, ownership
   repairs or unreviewed dependency and provider upgrades. Check UID 1000
   access first. Finalization can activate staged grids and repair writable
   directories. Stop if either would change existing
   data. For any operator profile you actually use, check that its active
   references use the new container paths. Earlier automatic input and valid
   alert-file settings are translated in memory. Use `/runtime/pyfinder/`
   when next editing the alert path.
4. **Replace only the verified, stopped containers.** After checking the
   backups, remove the two stopped containers with
   `docker rm pyfinder-docker shakemap-docker`. This discards their writable
   layers. Keep the host directory, host port and images. Use compatible
   revisions of all three repositories. Set these two lines in `deployment.env`.

   ```text
   PYFINDER_SHAKEMAP_URL=http://shakemap-docker:9010
   PYFINDER_SHAKEMAP_ENABLED=false
   ```

   [Build both images](../README.md#stage-1-build-pyfinder-and-shakemap),
   [validate the existing grids](data-preparation.md#validate-the-grids) and
   run `make finalize COMPONENT=shakemap`.
5. **Verify before resuming.** Run `docker port shakemap-docker 9010/tcp`.
   Expect only `127.0.0.1` with your host port. Run `make install` with
   ShakeMap ready and PyFinder absent.
   This repeats the PyFinder checks without rebuilding either image.
   Verify retained events, archives, input and product checksums and the new
   test sequence. Inspect the mounts for `/runtime` and confirm that ShakeMap's
   `shared_service_root` still names the original host `runtime/shakemap`.
   Review retained work and the chosen routes before running `make start`.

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
> Setup identifies obsolete paths by name and line number. If
> `SHAKEMAP_RUNTIME_ROOT` or `PYFINDER_SHAKEMAP_INPUT_DIRECTORY` still uses
> the default path, you can remove that line. If setup reports a different
> path, confirm that your data is in `pyfinder-deploy/runtime/` before removing
> the line. Setup never moves data.

### 1. Save files before removing PyFinder

Follow the [planned stop precautions](#stop-and-restart), including waiting
for playback, calculations and deliveries to finish. Verify the Docker host
and the PyFinder runtime mount before this individual stop. Leave a healthy
ShakeMap running.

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

Verify the saved files and capture any needed Docker logs. Preserve
`deployment.env` and all of `runtime/`, including the queue, credentials,
data and results. The copy example covers a container file only.
[Check for unfinished work](#check-for-unfinished-work-before-replacement)
before proceeding.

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

**To refresh ParamWS**, confirm the change is published on
the official `master` branch. A cached build can retain an earlier dependency.
Use this alternative with the sibling checkout layout.

```sh
make build COMPONENT=pyfinder NO_CACHE=1
```

### 3. Verify and resume

With ShakeMap ready and PyFinder absent, run `make install`. It checks the
new PyFinder image and connection without rebuilding either component.
Compare the reported ParamWS commit from [the image check](verification.md#check-the-pyfinder-image)
with the revision you intend to deploy. Test the required behavior separately
for a dependency change. Review the queue and email before [starting PyFinder](#start-live-processing).

Previously prepared calculations keep their profile, inputs and overwrite
policy. An upgrade requires no scheduler reset.

## Upgrade ShakeMap

1. [Stop both services](#stop-and-restart), preserve the settings, runtime,
   image revisions, Docker logs and container-only files as for a
   [mount upgrade](#upgrade-both-container-mounts), then
   [check for unfinished work](#check-for-unfinished-work-before-replacement).
2. Select compatible sources. Refresh the host tools with
   `python -m pip install -e ../shakemap-docker` and run
   `make build COMPONENT=shakemap`.
3. [Validate the grids](data-preparation.md#validate-the-grids), review staged
   replacements and [finalize ShakeMap](#data-initialization-and-ownership).
   Check that the service is ready and test any changed profiles.
4. Use `make start` if PyFinder is unchanged. If its settings also changed,
   including the ShakeMap URL, [replace PyFinder](#upgrade-the-caller)
   before resuming.

## Logs and troubleshooting

Use `make status` for container state. With both services running, use
`make verify` and [check the listener log](verification.md#after-startup).
`make check` reports an active scheduling database as `unverified`.
Repeating the command while PyFinder is running cannot give a reliable
queue count. [Review the queue](verification.md#interpret-make-check)
when PyFinder is stopped.

| Where to look | What you'll find |
| --- | --- |
| `runtime/shakemap/logs/operations.log` | Finalization and startup stages, outcomes and errors |
| `runtime/shakemap/logs/service.log` | ShakeMap startup, requests and runtime messages |
| `runtime/shakemap/.service/events/<id>/logs/` | Current calculation's `service.log` and `shake.log` |
| `runtime/shakemap/.service/archive/<id>-<UTC>/service/logs/` | Earlier logs when a result was archived |
| `runtime/pyfinder/logs/continuous/seismiclistener.log` | [EMSC connections](verification.md#after-startup), disconnects and retries |
| `runtime/pyfinder/logs/continuous/monitoring.log` and `followupscheduler.log` | Continuous startup, scheduler activity and errors |
| `runtime/pyfinder/logs/` and the paths PyFinder prints | Providers and individual runs |
| Report folder printed by the PyFinder connection check | `stdout.log`, `stderr.log` and `summary.json` |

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

ShakeMap's top-level logs continue across restarts without automatic rotation
or archiving with calculations. PyFinder's continuous logs rotate. Preserve
the history you need and manage old logs while the services are stopped.

| Problem | Next step |
| --- | --- |
| Missing image | Check the Docker host and existing containers first. For a new installation without containers, retry `make install`. For a replacement, follow the [PyFinder](#upgrade-the-caller) or [ShakeMap](#upgrade-shakemap) procedure. |
| A PyFinder container already exists during verification | Follow the [upgrade procedure](#upgrade-the-caller) even if the container is stopped. |
| Old public binding or default bridge | Follow the [network upgrade](#network-upgrade) for both containers. |
| Image, settings or mounts have changed | Confirm the checkout and settings. Replace PyFinder using the upgrade procedure or [finalize ShakeMap](#data-initialization-and-ownership) as appropriate. |
| Linked FinDer files or grid directories | Inspect the reported path and its target before retrying. Preserve both. Use separate regular files for each event and real directories for the grid data. |
| `denied: denied` fetching `ghcr.io/sceylan/finder-base` | [Check the GitHub account, token and package access](#access-to-the-finder-base-image). |
| Buildx check fails or Docker warns about the legacy builder | [Check Buildx](#check-buildx). |
| Access denied on a runtime file or folder | [Check the affected path and permissions](#fix-permission-errors). |
| Missing or invalid global file | Inspect this checkout's runtime and follow [data preparation](data-preparation.md#global-grids). Preserve existing files until you know why validation failed. |
| Regional file or module missing | Check the reported path inside the container and the profile's [file list](data-preparation.md#regional-file-checklist). Review [additional models](#install-additional-shakemap-models) for import errors. |

### Check Buildx

Run `docker buildx version` on the build machine. `make install` checks this
before creating settings or building images. If the command fails, install
or repair the Buildx plugin for your Docker installation. For example, the
[official Docker packages for Ubuntu](https://docs.docker.com/engine/install/ubuntu/#install-using-the-apt-repository)
provide `docker-buildx-plugin`. Once the command prints a version, return to
[the interrupted installation](#retry-an-installation).

## Deliberate scheduler reset

**This permanently deletes all scheduled rows without asking for confirmation.**
It clears pending work, work in progress and completed history in `event_tracker`
in `runtime/pyfinder/state/scheduled_queries.sqlite3`. Skip this step for
normal restarts and upgrades.

First [stop the deployment](#stop-and-restart) and any other process writing
to this database.

Review the queue with `make check` and back up any history you need. Only if
you intend to clear every scheduled row in this checkout, run the following
command on its own.

```sh
make reset
```

The command refuses an unknown Docker state, a redirected file, a busy writer
or an unfamiliar schema. An absent database stays absent. It leaves other
tables, playback state, data, products and logs intact. It cannot cancel
accepted ShakeMap jobs or pending mail.
Use the [restart procedure](#stop-and-restart) when ready.

## Real playback

Playback uses current observations for selected events. It requires the
running PyFinder container on the ShakeMap bridge. It checks the connection
before scheduling any calculations. Continuous
monitoring stays active and can process new alerts at the same time.

To see the built-in event IDs without calculating anything, run
`../pyfinder/scripts/pyfinder playback --list`.

**This example runs a real calculation.** Replace the event ID as needed.
It disables email for this playback only and archives any earlier ShakeMap
result for the same ID. [Preserve shared inputs](#overwrite-and-email-settings)
and PyFinder workspaces separately if you need them.

```sh
PYFINDER_ALERT_CONFIG='' PYFINDER_SHAKEMAP_OVERWRITE=false \
  ../pyfinder/scripts/pyfinder playback --event-ids 20230206_0000008
```

- Supply multiple IDs separated by spaces to run more events. Omitting
  `--event-ids` runs the built-in list.
- The default is one immediate calculation per event. Add `--full-schedule`
  for follow-ups. Adding `--fast` makes those follow-ups due two minutes apart.
  Completion times depend on the queue and calculation duration.
- Playback prints its database path inside the container. On the host, find
  the same timestamped folder under `runtime/pyfinder/state/playbacks/`
  for the database and `runtime/pyfinder/logs/playbacks/` for `playback.log`.
  FinDer files are grouped by event and delay under `runtime/pyfinder/playbacks/`.
- If playback stops unexpectedly, check the saved state and any submitted
  ShakeMap jobs before retrying. Each invocation starts new work.

For all options, use `../pyfinder/scripts/pyfinder playback --help`.
