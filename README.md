# PyFinder deployment

**PyFinder** listens for earthquake alerts, collects observations and runs
FinDer. It sends the selected solution to **ShakeMap**, which calculates maps
and saves the results. Each runs in its own Docker container.

- **First installation** — follow steps 1–7. Live processing starts only in step 7.
- **Already installed** — [stop or restart](#stop-and-restart) or
  [upgrade PyFinder](#upgrade-the-caller).
- **Preparing files** — see [data preparation](docs/data-preparation.md) for
  downloads, existing files and regional requirements.

## 1. Prepare your workspace and host tools

You need Docker running, Bash, Make, Git and Python 3.11 or newer. The host
runs the management commands. The containers supply PyFinder, ParamWS, FinDer
and ShakeMap. Building PyFinder requires access to `ghcr.io/sceylan/finder-base:gmt5`.

**Choose a workspace with room for the data and results.** Keep all three
repositories together. Both containers share `pyfinder-deploy/runtime`.
You can choose the workspace location, but the deployment requires this exact
subdirectory. An alternate runtime path or a symbolic link won't work.

### Get the three repositories

If you already have the repositories, open their common parent directory and
skip the clones. For a new installation, change the example location if needed
and run these commands.

```sh
PYFINDER_WORKSPACE="$HOME/pyfinder-workspace"
mkdir -p "$PYFINDER_WORKSPACE"
cd -P "$PYFINDER_WORKSPACE"
git clone https://github.com/pyfinder-dev/pyfinder.git
git clone https://github.com/pyfinder-dev/shakemap-docker.git
git clone https://github.com/pyfinder-dev/pyfinder-deploy.git
```

### Prepare Python

The PyFinder connection check expects `.venv` alongside the three repositories.
**If it already exists, skip to activation.** Otherwise check your Python version.

```sh
python3 --version
```

Continue only with Python 3.11 or newer. If `python3` is older, use the
command for a newer installed version below.

```sh
python3 -m venv .venv
```

Activate the environment from the common parent directory.

```sh
source .venv/bin/activate
command -v python
python --version
```

Check that the path points inside `.venv` and the version is at least 3.11.
Then install the ShakeMap management tools, including `shake-in-docker`.

```sh
cd pyfinder-deploy
python -m pip install -e ../shakemap-docker
```

After installation succeeds, create the missing runtime directories and
`deployment.env`. Setup preserves existing files.

```sh
make setup
```

> **In a new terminal** return to `pyfinder-deploy` and run
> `source ../.venv/bin/activate`. Run the rest of this guide from that directory.

## 2. Set paths and the ShakeMap address

Open `deployment.env` and fill in the four blank settings. For each path,
run the command in the table and paste its output after the `=` sign.
Use literal values without quotes or variables such as `$HOME`.

| Setting | How to get its value |
| --- | --- |
| `PYFINDER_REPOSITORY` | `(cd ../pyfinder && pwd -P)` |
| `SHAKEMAP_REPOSITORY` | `(cd ../shakemap-docker && pwd -P)` |
| `SHAKEMAP_RUNTIME_ROOT` | `(cd runtime && pwd -P)` confirms the required shared directory |
| `PYFINDER_SHAKEMAP_URL` | Choose the address below using your `SHAKEMAP_PORT` (default `9010`) |

### Choose the address PyFinder can reach

- **Docker Desktop** — with the default port, enter
  `PYFINDER_SHAKEMAP_URL=http://host.docker.internal:9010`.
- **Docker Engine on Linux with the standard IPv4 bridge** — for a regular
  root-managed daemon, find the host gateway with this command.

  ```sh
  docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'
  ```

  If it prints `172.17.0.1`, enter `PYFINDER_SHAKEMAP_URL=http://172.17.0.1:9010`.
  Use your actual address and port.
- **Rootless, custom or remote Docker** — follow the
  [networking guide](docs/installation-and-operations.md#choose-the-shakemap-url).

Inside PyFinder, `localhost` points back to PyFinder itself. The commands in
step 5 can use `localhost` because you run them on the Docker host.

### Before you save

- Keep `PYFINDER_SHAKEMAP_ENABLED=false` until step 7.
- Leave `PYFINDER_ALERT_CONFIG=` empty to disable email. Review the
  [email and overwrite settings](docs/installation-and-operations.md#overwrite-and-email-settings)
  before enabling live work. By default, reusing a calculation ID replaces
  the earlier results.
- Leave the input directory at its container path. Both containers access
  `runtime/` as `/home/sysop/runtime` and run as user and group `1000:1000`.

## 3. Choose the configurations for your regions

You can finish the global installation without regional datasets. **Skipping
regional setup leaves the configured regions active.** PyFinder still tries
the matching ShakeMap profile for events in those areas. Review the
[regional file checklist](docs/data-preparation.md#regional-file-checklist)
before deciding which profiles to use.

### FinDer settings

Review `REGIONAL_PROFILES` in `../pyfinder/pyfinder/finderconfigs/profiles.py`.
Keep the required global profile. If the supplied regions or settings don't
fit your workflow, follow the [FinDer setup guide](docs/installation-and-operations.md#configure-finder-profiles).

### ShakeMap coverage

PyFinder chooses a ShakeMap profile separately, using the location of the
selected FinDer solution written to `event.xml`. It can differ from the alert
location. Keep the supplied mapping if it fits your workflow.

To change coverage, place your boundary file in
`../pyfinder/pyfinder/extern/shakemap_regional_wkt/`. Use a WKT `POLYGON` or
`MULTIPOLYGON` with WGS84 longitude and latitude. Edit `regional-configurations`
under `shakemap` in `../pyfinder/pyfinder/pyfinderconfig.py`. Keep at least one
entry. For example, replace these three names with your area label, filename
and the ShakeMap profile directory name from step 5.

```text
"regional-configurations": {
    "my_service_area": {
        "wkt": "my_coverage.wkt",
        "configuration": "my_shakemap",
    },
},
```

Overlapping areas may share a profile. Outside all areas, PyFinder uses
`global`. Conflicting matches or an unusable boundary also select `global`
and produce a warning. See [regional configuration](docs/installation-and-operations.md#regional-configuration)
for the separate roles of these files.

**Finish source changes before building.** Changing these files later requires
a PyFinder rebuild and container replacement. If ShakeMap needs an
[additional model](docs/installation-and-operations.md#install-additional-shakemap-models),
include it in the ShakeMap image before building.

## 4. Build the images, prepare global data and start ShakeMap

Build both images. Wait for each build to succeed before continuing.

```sh
make build COMPONENT=pyfinder && make build COMPONENT=shakemap
```

### Prepare the two required grids

The global installation test uses both files, even for regional deployments.

| Destination on the host | Purpose |
| --- | --- |
| `runtime/shakemap/data/global/vs30/global_vs30.grd` | Ground conditions |
| `runtime/shakemap/data/global/topo/topo_30sec.grd` | Elevation for maps |

Check which files are present and readable. Missing files are expected on a new
installation. This check makes no changes.

```sh
make data COMPONENT=shakemap DATA_ACTION=inspect
```

Choose **one** route.

- **Already in the destinations above** — go straight to validation.
- **Already downloaded elsewhere** — [import your existing files](docs/data-preparation.md#use-files-you-already-have)
  with `manage-shakemap-data.sh`, then return here for validation.
- **Need a download** — run the command below. It downloads missing grids from
  USGS and reuses valid copies. It leaves invalid existing files untouched.

  ```sh
  make data COMPONENT=shakemap DATA_ACTION=provision
  ```

Validate both files against the expected versions. Reading them can take time.

```sh
make data COMPONENT=shakemap DATA_ACTION=validate
```

Continue when `pinned_integrity_valid` is `true`. Otherwise follow the reported
`corrective_action` and [grid replacement guide](docs/data-preparation.md#replace-an-existing-grid)
before retrying.

### Start ShakeMap and run the global test

Finalization can download the [installation test data](docs/data-preparation.md#installation-test-data)
even if you imported both grids locally. Follow that link to supply your own copy.

> **Before rerunning** let accepted work finish and save any results you need
> from the test ID `shakemap-docker-verification`. Finalization replaces earlier
> results for that ID and may replace the service container. It also activates
> any [staged grid replacements](docs/data-preparation.md#replace-an-existing-grid).

```sh
make finalize COMPONENT=shakemap
```

This prepares storage, checks access and calculates a supplied test earthquake.
Success prints the service address. **ShakeMap is already running.** On failure,
it may be stopped or unavailable. Correct the reported problem before retrying.
See [storage locations and access](docs/installation-and-operations.md#data-initialization-and-ownership)
and [permission errors](docs/installation-and-operations.md#fix-permission-errors)
if the container cannot access storage.

## 5. Install and test your ShakeMap profiles

If you're only checking the global installation, [continue to step 6](#6-check-pyfinder-before-starting-live-processing).
The global test covers only the global profile. Test each regional profile
you intend to use with an earthquake and station observations from its area.

### Install the files

Finalization copies bundled profiles only when the destination directory is
absent. It leaves existing profiles untouched. For your own profile, create the
directory named in step 3 and supply all five files shown here.

```text
runtime/shakemap/data/regional/my_shakemap/
├── gmpe_sets.conf
├── model.conf
├── modules.conf
├── products.conf
└── select.conf
```

Follow the [regional file checklist](docs/data-preparation.md#regional-file-checklist)
to place the required grids and model selection polygons and update paths
inside the configuration files. The global download helper leaves these to you.
Use paths beginning with `/home/sysop/runtime/` for files under `runtime/`.
Ensure user and group `1000:1000` can read them. Avoid edits during calculations.
Changes to these runtime files need no PyFinder rebuild.

### Check for missing files and models

Replace `my_shakemap` with your installed profile. The commands below use
`http://localhost:9010` on the host. For a different address, add
`--url http://127.0.0.1:19010` immediately after `shake-in-docker` in each
command, using your actual host and port.

```sh
shake-in-docker check --configuration my_shakemap
```

Correct the reported problems and repeat. `NO_KNOWN_BLOCKERS` means the
check found no known obstacles. Confirm it with a real calculation.

> **Reading long reports** — The client prints JSON on one line. For a more
> readable view, append `| python -m json.tool` to a `check`, `status` or
> `products` command. Read the status in the report itself.

### Run one representative calculation

- Choose an unused calculation ID. The name `regional-test-001` is an example.
  Set `TEST_ID` once and keep the same terminal open for all three commands.
- Use `event.xml` and `event_dat.xml` from the same representative ShakeMap
  input set. For a previous event, look in `runtime/shakemap/data/inputs/<id>/`
  and confirm the files still match that event. Supply their absolute **host**
  paths. Add another `--file` for each extra input, such as a rupture file.
- Keep `--overwrite false` to archive an earlier calculation if an ID is reused.
  The default `true` discards it.

```sh
TEST_ID=regional-test-001
shake-in-docker submit "$TEST_ID" --configuration my_shakemap --overwrite false \
  --file /absolute/path/event.xml --file /absolute/path/event_dat.xml
```

Save the returned `internal_sequence` and find it in the `jobs` list below.
If the reply is lost, check the status before considering another submission.

```sh
shake-in-docker status "$TEST_ID"
```

Repeat `status` until the job finishes. On `FAILED`, read its error and logs.
On `SUCCESS`, confirm `job_completed` and `products_ready` are both `true`
and inspect the output.

```sh
shake-in-docker products "$TEST_ID"
```

Check that `current.internal_sequence` matches the saved number,
`current.manifest_state` is `complete` and every required product passed.
[Review the files, logs and calculation details](docs/verification.md#check-a-regional-calculation)
and assess the maps for the intended region.

## 6. Check PyFinder before starting live processing

Keep `PYFINDER_SHAKEMAP_ENABLED=false`. Both checks need the container name
`pyfinder-docker` free. Even a stopped container occupies it. If one exists,
[follow the upgrade procedure](#upgrade-the-caller) first.

First check the installed packages in a temporary container with networking
disabled. This step runs no FinDer calculation.

```sh
make verify-image
```

Once you see `Installed image verification passed`, check the shared input
directory and ShakeMap connection from a temporary PyFinder container.
The command creates a report directory
outside `runtime` under the existing workspace. Replace `probe-001` with a fresh
name each time.

```sh
make verify-caller EVIDENCE="$(cd .. && pwd -P)/probe-001"
```

Look for `Finite installed caller checks passed` in the terminal and
`"passed": true` in the saved `summary.json`. On failure, review the error and any
saved logs, fix the problem and repeat with a new directory.

Once both checks pass, review the deployment.

```sh
make check
```

**Expect a `BLOCKED` report and a nonzero exit** for the absent PyFinder
container and disabled integration. [Review each finding](docs/verification.md#before-activation).
Resolve other settings, service, global data and connection problems. Decide
whether overdue work should run and whether email should be sent.

## 7. Start and operate PyFinder

Set `PYFINDER_SHAKEMAP_ENABLED=true` in `deployment.env` only after step 6.
**Starting PyFinder begins live processing and can resume overdue work.**

```sh
make start COMPONENT=pyfinder
```

Once both containers are running, check their images, mounts and settings.

```sh
make verify
```

If a selected regional profile fails because of a confirmed configuration
problem, PyFinder may submit one separate global calculation. It records both
attempts. ShakeMap itself never switches profiles.

### Stop and restart

Let current work finish, then stop PyFinder first and check ShakeMap's queue.
Use the host address and port from step 5.

```sh
make stop COMPONENT=pyfinder
shake-in-docker queue
```

When `capacity.queued` and `capacity.running` both reach zero, stop ShakeMap.
Stopping retains both containers and their data.

```sh
make stop COMPONENT=shakemap
```

To resume an unchanged installation, start ShakeMap first and inspect the queue
while PyFinder is still stopped.

```sh
make start COMPONENT=shakemap
make check
```

Expect the stopped PyFinder container to appear as `BLOCKED`. Review any overdue
work and investigate an unverified queue or other problems before running
`make start COMPONENT=pyfinder`, then `make verify`. There is no automatic restart
supervisor.

| Task | Command or guide |
| --- | --- |
| Show container state | `make status` |
| Diagnose problems | `make check` and [logs](docs/installation-and-operations.md#logs-and-troubleshooting) |
| Run a selected event | [Playback](docs/installation-and-operations.md#real-playback) |
| List deployment commands | `make help` |

## Upgrade the caller

The caller is the PyFinder container that sends requests to ShakeMap.
[Follow the upgrade procedure](docs/installation-and-operations.md#upgrade-the-caller)
to preserve container files, rebuild and check the replacement before starting it.
Keep your runtime and queue. Restarting the old container won't install updates.
