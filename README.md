# PyFinder deployment

**PyFinder** listens for earthquake alerts, collects observations and runs
FinDer. It sends the selected solution to **ShakeMap**, which calculates maps
and saves the results. Each runs in its own Docker container.

- **First installation** — follow steps 1–5. Live processing starts only in step 5.
- **Already installed** — [migrate older container mounts](docs/installation-and-operations.md#upgrade-both-container-mounts),
  [stop or restart](#stop-and-restart) or
  [upgrade PyFinder](#upgrade-the-caller).
- **Preparing files** — see [data preparation](docs/data-preparation.md) for
  downloads, existing files and regional requirements.

## 1. Prepare your workspace and host tools

You need Docker with Buildx, Bash, Make, Git and Python 3.11 or newer. Run
these commands on the machine running Docker Desktop or Docker Engine.
The containers supply PyFinder, ParamWS, FinDer and ShakeMap. Docker needs
[access to the FinDer base image](#access-to-the-finder-base-image) on that machine.

**Choose a workspace with room for the data and results.** Keep all three
repositories together. Both containers automatically share the same host
folder, `pyfinder-deploy/runtime/`, mounted at `/runtime/` inside both
containers. Keep this real directory at its original host location. The
containers need no runtime directory in a user's home.

### Get the three repositories

If you already have the repositories, open their common parent directory and
skip the clones. For a new installation, start in a writable directory where
you want the workspace to live.

```sh
PYFINDER_WORKSPACE="$PWD/pyfinder-workspace"
mkdir -p "$PYFINDER_WORKSPACE"
cd -P "$PYFINDER_WORKSPACE"
git clone https://github.com/pyfinder-dev/pyfinder.git
git clone https://github.com/pyfinder-dev/shakemap-docker.git
git clone https://github.com/pyfinder-dev/pyfinder-deploy.git
```

### Prepare Python

The PyFinder connection check expects `.venv` alongside the three repositories.
**If you already have this environment, skip to activation.** Otherwise check
your Python version before creating it.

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
```

If you're reusing an environment, check that `command -v python` points inside
`.venv` and `python --version` reports at least 3.11.

Install the ShakeMap management tools, including `shake-in-docker`.

```sh
cd pyfinder-deploy
python -m pip install -e ../shakemap-docker
```

After installation succeeds, run setup. It creates `deployment.env` from the
template and prepares `runtime/` and the PyFinder folders inside it.

```sh
make setup
```

> **Already have a `deployment.env`?** `git pull` updates the template
> (`deployment.env.example`). Running `make setup` again leaves your settings
> unchanged and points out obsolete paths. Keep your existing values if you
> already completed step 2.

> **In a new terminal** return to `pyfinder-deploy` and run
> `source ../.venv/bin/activate`. Run the rest of this guide from that directory.

## 2. Set paths and the ShakeMap address

Open `deployment.env` and fill in **only the three settings below**. For each path,
run the command in the table and paste its output after the `=` sign.
Use literal values without quotes or variables such as `$HOME`.

| Setting | How to get its value |
| --- | --- |
| `PYFINDER_REPOSITORY` | `(cd ../pyfinder && pwd -P)` |
| `SHAKEMAP_REPOSITORY` | `(cd ../shakemap-docker && pwd -P)` |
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
- **Rootless Docker or custom networking** — follow the
  [networking guide](docs/installation-and-operations.md#choose-the-shakemap-url).

Inside PyFinder, `localhost` points back to PyFinder itself. Commands you run on
the Docker host can use `localhost` with the published port.

### Before you save

Keep the other defaults for a first installation. The template already sets
`PYFINDER_SHAKEMAP_ENABLED=false` for the checks in step 4 and disables
email with `PYFINDER_ALERT_CONFIG=`.

> **Reusing a calculation ID replaces the previous results by default.**
> To archive earlier results or enable notifications, see the
> [email and overwrite settings](docs/installation-and-operations.md#overwrite-and-email-settings).

## 3. Build the images, prepare global data and start ShakeMap

### Access to the FinDer base image

PyFinder builds from `ghcr.io/sceylan/finder-base:gmt5`. GitHub can grant access
to the source repository and the image separately. If Docker can already pull
this image, skip to [building both images](#build-both-images).

**First sign-in or `denied: denied` from `ghcr.io`?** On the build machine,
use the same local account that runs `make build`.

1. Use a GitHub account with read access to the `sceylan/finder-base` package.
   If you need access, ask the package owner.
2. Use a GitHub personal access token **(classic)** with `read:packages`.
   You can [create one in GitHub](https://github.com/settings/tokens/new?scopes=read:packages).
   [Authorize the token for single sign-on](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-with-a-personal-access-token-classic)
   if your organization requires it.
3. Replace `YOUR_GITHUB_USERNAME` with your GitHub username. Paste the token at
   Docker's password prompt. Keep it out of commands and `deployment.env`.

```sh
docker login ghcr.io --username YOUR_GITHUB_USERNAME
docker pull --platform linux/amd64 ghcr.io/sceylan/finder-base:gmt5
```

If login succeeds but the pull is denied, check the token permissions. Ask
the owner to confirm that your account can read the package and that the
`gmt5` tag is available.

### Build both images

If Docker warns about the legacy builder, [check Buildx](docs/installation-and-operations.md#check-buildx).

Build PyFinder first. It includes the regional settings and WKT boundary
files for selecting FinDer and ShakeMap profiles.

```sh
make build COMPONENT=pyfinder
```

Then build ShakeMap. Its build checks the image before naming it
`shakemap-docker:latest`.

```sh
make build COMPONENT=shakemap
```

If a build fails, fix the error and retry just that build. Continue once
both have succeeded.

### Prepare the two required grids

**Already downloaded the grids elsewhere?** [Import your existing files](docs/data-preparation.md#use-files-you-already-have)
instead of running the download command below.

Otherwise, download the ground conditions and elevation grids from USGS.
This command creates the folders, checks both files and reuses valid copies
already in place. It leaves invalid files untouched and reports the problem.

```sh
make data COMPONENT=shakemap DATA_ACTION=provision
```

Once both images and grids are ready, continue to finalization. For
manually placed files or troubleshooting, the [global grid guide](docs/data-preparation.md#global-grids)
lists both destinations and the optional inspection and validation commands.

### Start ShakeMap and run the global test

Finalization automatically prepares the [installation test data](docs/data-preparation.md#installation-test-data).
It can download this separate package even if you imported both grids locally.

> **Before rerunning** let accepted work finish. Finalization can replace the
> service container and activates [staged grids](docs/data-preparation.md#replace-an-existing-grid).
> The global test reuses its fixed ID and matching XML files. It archives
> earlier results and stops if it finds conflicting inputs.

```sh
make finalize COMPONENT=shakemap
```

ShakeMap prepares storage, checks that the container can access it, verifies
both grids and calculates a supplied test earthquake.
Success prints the service address. **ShakeMap is already running.** On failure,
it may be stopped or unavailable. Correct the reported problem before retrying.
See [storage locations and access](docs/installation-and-operations.md#data-initialization-and-ownership)
and [permission errors](docs/installation-and-operations.md#fix-permission-errors)
if the container cannot access storage.

## 4. Check PyFinder before starting live processing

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
The command creates a report folder in the workspace outside `runtime`.
Replace `probe-001` with an unused name each time.

```sh
make verify-caller EVIDENCE="$(cd .. && pwd -P)/probe-001"
```

When the terminal prints `Finite installed caller checks passed`, run the
deployment check below. If the connection check fails, review the error and
any saved `summary.json` and logs. Fix the problem and retry with a new directory.

```sh
make check
```

**Expect a `BLOCKED` report and a nonzero exit** for the absent PyFinder
container and disabled integration. [Review each finding](docs/verification.md#before-activation).
Resolve other settings, service, global data and connection problems.
If no scheduling database exists, PyFinder creates an empty queue at startup.
Review the queue or email settings only if the report flags them.

**The supplied regional files are non-operational examples.** For each route
you intend to use, [supply a compatible profile](docs/data-preparation.md#regional-file-checklist)
and [test a representative event](docs/verification.md#check-a-regional-calculation).
PyFinder automatically requests matching profiles. A global test only checks the global setup.

## 5. Start and operate PyFinder

Set `PYFINDER_SHAKEMAP_ENABLED=true` in `deployment.env` only after step 4.
**Starting PyFinder begins live processing and can resume overdue work.**

```sh
make start COMPONENT=pyfinder
```

Once both containers are running, check their images, mounts and settings.

```sh
make verify
```

**`Host preflight passed` confirms the running containers and their wiring.**
Verify the complete processing workflow separately. If verification fails, see
[logs and troubleshooting](docs/installation-and-operations.md#logs-and-troubleshooting).

If a selected regional profile fails because of a confirmed configuration
problem, PyFinder may submit one separate global calculation. It records both
attempts. ShakeMap itself never switches profiles.

## Stop and restart

Let current work finish, then stop PyFinder first and check ShakeMap's queue.
The queue command assumes the default host port `9010`. For another port, use
`shake-in-docker --url http://127.0.0.1:19010 queue` with your published port.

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
| Add or change a region | [Optional regional configuration](docs/installation-and-operations.md#regional-configuration) |
| Run a selected event | [Playback](docs/installation-and-operations.md#real-playback) |
| List deployment commands | `make help` |

## Upgrade the caller

The caller is the PyFinder container that sends requests to ShakeMap.
[Follow the upgrade procedure](docs/installation-and-operations.md#upgrade-the-caller)
to preserve container files, rebuild and check the replacement before starting it.
Keep your runtime and queue. Restarting the old container won't install updates.
