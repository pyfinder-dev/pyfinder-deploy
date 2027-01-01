# PyFinder deployment

PyFinder listens for EMSC earthquake alerts, gathers observations and runs
FinDer. A separate ShakeMap service produces the maps.

**First installation.** Start with [step 1](#1-check-what-you-need).
At step 4, choose [`make install`](#use-the-installer) or
[install one stage at a time](#install-one-stage-at-a-time).
Both methods leave ShakeMap running and PyFinder offline until you approve `make start`.
Use this guide for both services. The standalone ShakeMap commands share
the same Docker image and container names.

**Already installed?** For an unchanged deployment, see [everyday commands](#7-everyday-commands).
After an interruption, [choose where to resume](docs/installation-and-operations.md#retry-an-installation).
If you have older containers, [check their network and mounts](docs/installation-and-operations.md#network-upgrade)
before restarting or replacing them.

## 1. Check what you need

| Computer | Before you start |
| --- | --- |
| Mac | Start Docker Desktop. |
| Linux | Start Docker Engine. Your account needs Docker access. Both your account and the container user (`1000:1000`) need [access to the shared folders](docs/installation-and-operations.md#data-initialization-and-ownership). |

Both need Git, Bash, Make, Python 3.11 or newer with `venv`, internet access
and space for Docker images, data and results. Allow 860 MB for the two
global grids alone. ShakeMap has no login. Use a trusted host with
[Docker Engine 28 or newer](docs/installation-and-operations.md#choose-the-shakemap-url).

Before building, check that `docker info` and `docker buildx version` work.
Docker must support `linux/amd64` containers and be able to pull
[the FinDer base image](docs/installation-and-operations.md#access-to-the-finder-base-image).
If Buildx is missing, [install it first](docs/installation-and-operations.md#check-buildx).

## 2. Download the software

Open a terminal in a writable folder on the computer running Docker.
Choose a simple folder name without shell characters such as `&` or `$`.
If you already have the three folders, start in their parent folder and skip to step 3.

```sh
git clone https://github.com/pyfinder-dev/pyfinder.git
git clone https://github.com/pyfinder-dev/shakemap-docker.git
git clone https://github.com/pyfinder-dev/pyfinder-deploy.git
```

## 3. Prepare Python

If `.venv` already exists beside the three folders, go straight to activation.
Otherwise, check the version first.

```sh
python3 --version
```

If the version is below 3.11, install a newer Python before continuing.
Create the environment once.

```sh
python3 -m venv .venv
```

Activate the environment and open the deployment folder.

```sh
source .venv/bin/activate
python --version
cd pyfinder-deploy
```

Check that `python --version` reported 3.11 or newer. Run the remaining
commands from `pyfinder-deploy`. In a new terminal, return to that folder
and run `source ../.venv/bin/activate`.

## 4. Install both containers

Choose **one** method. Run the commands in a terminal from `pyfinder-deploy`.
Run one command at a time. If a step fails, [check where to resume](docs/installation-and-operations.md#retry-an-installation).

ShakeMap needs two large files, even for regional calculations. You can
[download them yourself](#stage-2-prepare-the-shakemap-data) or let the
installer download them. Setup also needs a separate California test package
(about 12 MB for ShakeMap 4.5.0). It reuses a valid copy or downloads a
missing one. You can [supply that package yourself](docs/data-preparation.md#installation-test-data).

### Use the installer

`make install` builds PyFinder and handles all three ShakeMap stages for you.
You will see them at `STEP 3 OF 5` in the terminal. Skip the manual commands
below, including `make data`.

**Choose one command** below and run it in an interactive terminal.

**Already have the grids?** Replace the paths below with your copies of
the [approved USGS files](docs/data-preparation.md#global-grids) for VS30
(610 MB) and topography (250 MB). The installer copies missing grids into
the shared runtime and verifies both checksums. It leaves your originals
in place.

```sh
make install \
  VS30_SOURCE="/path/to/global_vs30.grd" \
  TOPO_SOURCE="/path/to/topo_30sec.grd"
```

**Have just one file?** Supply its path. The installer downloads the
other grid only if it is missing. For example, with the larger VS30 file, use

```sh
make install VS30_SOURCE="/path/to/global_vs30.grd"
```

**Otherwise**, the default command checks and reuses grids already
[in place](docs/data-preparation.md#global-grids) and downloads missing files.

```sh
make install
```

Supplying both paths skips both grid downloads. Builds still need internet
access. An invalid grid stops setup. [Check which copy failed](docs/data-preparation.md#recover-from-an-invalid-grid)
before retrying.

**At the `INSTALL` prompt**, review the folders, host port and planned action
for each grid, including any [pending replacements](docs/data-preparation.md#replace-an-existing-grid).
Type `INSTALL` to continue. To change anything, press Enter. The installer
reports `[ERROR] Cancelled.` and keeps the folders and
[`deployment.env`](docs/installation-and-operations.md#settings-and-connectivity).
Edit that file if needed, then repeat your install command
with the grid paths. The installer does not save those paths.

If host port `9010` is busy, change `SHAKEMAP_PORT` in `deployment.env`
to a free port, for example `SHAKEMAP_PORT=19010`. Leave PyFinder's internal
URL unchanged.

By default, host tools use `http://127.0.0.1:9010`. PyFinder uses
`http://shakemap-docker:9010` on the [shared Docker network](docs/installation-and-operations.md#choose-the-shakemap-url).
The installer checks this connection with a temporary PyFinder container.

On a fresh guided installation, look for both messages.

```text
[OK] ShakeMap is running. The global test passed.
[OK] Deployment checks complete. PyFinder is still offline.
```

**On a retry**, if ShakeMap is ready and the PyFinder container is absent,
`make install` skips builds, grid imports and finalization. Instead of a new
global test result, expect `Using the existing ready ShakeMap service.`
followed by the PyFinder checks. Wait for `[OK] Deployment checks complete.`
If PyFinder already exists or a step fails, [check where to resume](docs/installation-and-operations.md#retry-an-installation).

**After a successful installation, go straight to [step 5](#5-start-live-processing).**

### Install one stage at a time

Use these instructions for a new installation if you want to run each
command yourself. Start in `pyfinder-deploy` with the [Python environment active](#3-prepare-python).

#### Prepare the folders and settings

Install the tools on your computer and create the folders and settings file.

```sh
python -m pip install -e ../shakemap-docker
make setup
```

Open `deployment.env`. The terminal shows two commands to find the
[full paths](docs/installation-and-operations.md#settings-and-connectivity)
for `PYFINDER_REPOSITORY` and `SHAKEMAP_REPOSITORY`. Paste each path after
the equals sign without quotes.
Set `PYFINDER_SHAKEMAP_URL=http://shakemap-docker:9010` and leave
`PYFINDER_SHAKEMAP_ENABLED=false`. If port 9010 is busy, change only
`SHAKEMAP_PORT`. Save the file.

#### Stage 1. Build PyFinder and ShakeMap

Build the two Docker images in order. You do not need the large data files yet.

```sh
make build COMPONENT=pyfinder
make build COMPONENT=shakemap
```

#### Stage 2. Prepare the ShakeMap data

**Download the files yourself.** If you already have either file, use your copy.

- [Download VS30 (610 MB)](https://apps.usgs.gov/shakemap_geodata/vs30/global_vs30.grd)
- [Download topography (250 MB)](https://apps.usgs.gov/shakemap_geodata/topo/topo_30sec.grd)

Put the files in these folders. Create any missing folders.

```text
pyfinder-deploy/
└── runtime/shakemap/data/global/
    ├── vs30/
    │   └── global_vs30.grd
    └── topo/
        └── topo_30sec.grd
```

If both files are in place and you built the images in Stage 1, go to
[Stage 3](#stage-3-test-and-start-shakemap). It checks both files.
If you are using the [installer](#use-the-installer), return to `make install`.

**Download automatically.** If one or both files are missing, run

```sh
make data
```

This checks existing files and downloads only the missing ones.
Look for `[OK] Both global grids passed validation.` If a file fails
the check, it stays in place. [Check the reported file](docs/data-preparation.md#recover-from-an-invalid-grid)
before trying again.

**Already have the files in another folder?** To copy them without moving
the originals, replace the paths below and run this instead of plain `make data`.

```sh
make data \
  VS30_SOURCE="/path/to/global_vs30.grd" \
  TOPO_SOURCE="/path/to/topo_30sec.grd"
```

You can supply just one path. The other file downloads only if missing.

#### Stage 3. Test and start ShakeMap

```sh
make finalize COMPONENT=shakemap
```

This applies any [pending replacements](docs/data-preparation.md#replace-an-existing-grid),
prepares the [California test package](docs/data-preparation.md#installation-test-data),
checks the grids inside Docker and
runs a global test. Look for `[OK] ShakeMap is running. The global test passed.`
On your computer the default address is `http://127.0.0.1:9010`.

#### Check PyFinder before starting it

Run each command separately. Continue only if the first two checks pass.

```sh
make verify-image
make verify-caller
make check
```

`make check` can report `BLOCKED` while PyFinder is offline.
[Check which findings are expected](docs/verification.md#before-activation)
before continuing.

## 5. Start live processing

**Before going live**, check the regions you need. The global test can pass
while regional profiles are missing or unusable. PyFinder still tries
matching profiles and recovery with the global profile can fail.
If a region you need appears under `Profiles needing review`, keep
PyFinder offline, run `make check` and [resolve the findings](docs/verification.md#interpret-make-check).
The check can report `BLOCKED` because PyFinder is still offline.
[Test a representative calculation](docs/verification.md#check-a-regional-calculation)
for each region you rely on while ShakeMap is running.

```sh
make start
```

On first startup the terminal repeats `STEP 4 OF 5` to check the PyFinder
image and connection. [Review the queue and warnings](docs/verification.md#before-activation).
Investigate jobs still marked `processing` before continuing. Startup marks
abandoned jobs as failed and resumes overdue work. If you
enabled email, pending messages may be sent. The default settings keep
email off and [replace previous results](docs/installation-and-operations.md#overwrite-and-email-settings)
when a calculation ID is reused.

```text
Start live processing? Scheduled work can resume.
```

**Type `START` to process live events.** A blank answer leaves PyFinder
offline and ShakeMap running.

## 6. Confirm both containers are running

At `STEP 5 OF 5`, look for these messages.

```text
[OK] EMSC listener connected.
[OK] PyFinder can reach the expected ShakeMap service.
[OK] Both containers are running. Images, mounts, network and settings match.
```

Check the container list.

```sh
make status
```

Look for `Up` next to both `pyfinder-docker` and `shakemap-docker`.
If startup fails after approval, **PyFinder may already be live**.
[Check the logs](docs/installation-and-operations.md#logs-and-troubleshooting)
before retrying. Startup does not test a complete earthquake calculation.

## 7. Everyday commands

Run these commands from [`pyfinder-deploy`](docs/installation-and-operations.md#host-prerequisites).

**Before a planned stop**, let active work finish. PyFinder can mark an
unfinished run as interrupted even if ShakeMap succeeds later. Shutdown
can also send pending email. See [how to stop safely](docs/installation-and-operations.md#stop-and-restart).

| Command | What it does |
| --- | --- |
| `make status` | Show which containers are running or stopped. |
| [`make check`](docs/verification.md#interpret-make-check) | Inspect settings and the service. Skipping an active queue can give a nonzero exit even when both containers are healthy. |
| `make verify` | Check both containers and the connection to ShakeMap from inside PyFinder when enabled. |
| `make stop` | Stop PyFinder, wait for ShakeMap jobs and stop ShakeMap. |
| `make start` | Restart a stopped ShakeMap container if needed and review work before resuming. |
| `make help` | List available commands. |

[`make clean`](docs/installation-and-operations.md#clean-up-docker-resources)
previews removal of stopped containers and matching images.
**[`make reset`](docs/installation-and-operations.md#deliberate-scheduler-reset)
deletes scheduler history and pending work without confirmation.**

See the [command and script reference](scripts/README.md),
[operations and recovery](docs/installation-and-operations.md),
[data preparation](docs/data-preparation.md) and [verification](docs/verification.md).

To [upgrade PyFinder](docs/installation-and-operations.md#upgrade-the-caller),
keep `deployment.env` and `runtime/` in place.
