# PyFinder deployment

PyFinder listens for EMSC earthquake alerts, gathers observations and runs
FinDer. A separate ShakeMap service produces the maps.

**`make install`** builds both images and starts ShakeMap.
**`make start`** asks for approval before PyFinder processes live events.
Already installed? See [everyday commands](#7-everyday-commands).

## 1. Check what you need

| Computer | Before you start |
| --- | --- |
| Mac | Start Docker Desktop. |
| Linux | Start Docker Engine. Check that your account can use Docker and [access the shared files](docs/installation-and-operations.md#fix-permission-errors). |

Both need Git, Bash, Make, Python 3.11 or newer with `venv`, internet access
and space for data and results. Docker needs [Buildx](docs/installation-and-operations.md#check-buildx),
access to the [FinDer base image](docs/installation-and-operations.md#access-to-the-finder-base-image)
and support for building and running `linux/amd64` containers.

## 2. Download the software

Open a terminal in a writable folder on the computer running Docker.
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
commands from `pyfinder-deploy`.

## 4. Install both containers

Using rootless Docker or a custom network? [Set the ShakeMap address](docs/installation-and-operations.md#settings-and-connectivity)
when you first run the installer.

```sh
make install
```

The installer has its own five steps. `make install` runs the first four.
Review the folders, Python environment and [ShakeMap address](docs/installation-and-operations.md#choose-the-shakemap-url).
Check who can reach the default port `9010`.

| Docker setup | Expected address |
| --- | --- |
| Docker Desktop | `http://host.docker.internal:9010` |
| Linux Docker Engine running as root with the default IPv4 bridge | The host gateway, for example `http://172.17.0.1:9010`. Your address can differ. |

The installer asks for approval before it builds anything.

```text
Build both images and publish ShakeMap on port 9010?
```

**If the settings are correct, type `INSTALL`.** The installer builds both
images, prepares the data, starts ShakeMap and tests the connection from PyFinder.

> **Need to change settings?** A blank answer cancels the installation.
> `[ERROR] Cancelled.` is expected. The folders and settings stay in place.
> [Edit `deployment.env`](docs/installation-and-operations.md#settings-and-connectivity)
> and repeat your install command.

Look for these messages before continuing.

```text
[OK] ShakeMap is running. The global test passed.
[OK] Deployment checks complete. PyFinder is still offline.
```

If a step fails, [check where to resume](docs/installation-and-operations.md#retry-an-installation).

## 5. Start live processing

```sh
make start
```

The terminal repeats `STEP 4 OF 5` to check the PyFinder image and connection.
Review the queue and warnings. Overdue work resumes at startup. If you
enabled email, pending messages may be sent. The default settings keep
email off and [replace previous results](docs/installation-and-operations.md#overwrite-and-email-settings)
when a calculation ID is reused.

```text
Start live processing? Scheduled work can resume.
```

**Type `START` to process live events.** A blank answer leaves PyFinder
offline and ShakeMap running.

## 6. Confirm both containers are running

At `STEP 5 OF 5`, look for both messages.

```text
[OK] EMSC listener connected.
[OK] Both containers are running. Images, mounts and settings match.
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
| `make verify` | Check running containers, images, mounts and settings. |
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
