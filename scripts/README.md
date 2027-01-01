# Deployment command reference

For your first installation, follow the [step-by-step guide](../README.md).
Run the commands below from `pyfinder-deploy` on the same Docker host,
one at a time.

## Guided commands

Make selects the workspace environment with `./scripts/deploy --workspace`.
The action column shows which command it passes to `deploy`.

| Make | Action | Effect |
| --- | --- | --- |
| `make help` | Make only | Print the command summary. |
| `make install` | `install` | Prepare settings and folders. After approval, build both images, prepare the grids and start ShakeMap. Check PyFinder and leave it offline. A retry with a ready service only repeats the checks. |
| `make start` | `up` | Restart a stopped ShakeMap, review the queue and ask before starting PyFinder. Check the new EMSC connection. An already running PyFinder gets a read-only check. |
| `make stop` | `down` | [Check unfinished work and pending mail first](../docs/installation-and-operations.md#stop-and-restart). Stop PyFinder, then wait up to five minutes for ShakeMap jobs. ShakeMap stays running if jobs might still be active. |
| `make clean` | `clean` | Preview removal of stopped containers and eligible image tags. Confirmation discards container-only files and Docker logs. Settings and mounted data stay in place. |

## Individual commands

Use individual commands for troubleshooting or [planned maintenance](../docs/installation-and-operations.md).
For a manual installation, follow the same order as the five stages in the guided installer.

1. **Prepare the workspace** by installing the [host tools](../docs/installation-and-operations.md#host-prerequisites) and running `make setup`.
2. **Configure the connection** in `deployment.env`. Set both repository paths and the [ShakeMap URL](../docs/installation-and-operations.md#choose-the-shakemap-url).
3. **Build both images** and [prepare the grids](../docs/data-preparation.md#download-missing-grids). Then [start and test ShakeMap](../docs/installation-and-operations.md#data-initialization-and-ownership).
4. **Check PyFinder** by [testing its image and connection, then reviewing the queue](../docs/verification.md#before-activation).
5. **Start and verify PyFinder** with `make start` when you are ready to approve live processing.

### Before you run a command

- **Component start skips approval.** PyFinder can immediately resume work and send mail.
- **Component stop acts by name.** It skips the checkout and queue checks.
- **Run `make verify-native` and finalization separately.** Both run a real
  calculation and can stop ShakeMap on failure.
- **`make reset` permanently deletes scheduler rows without confirmation.**
  Read the [reset procedure](../docs/installation-and-operations.md#deliberate-scheduler-reset) first.

Replace `NAME` with `pyfinder` or `shakemap`. Set `COMPONENT` on the Make
command line. To use a script directly, run `source ../.venv/bin/activate`
first. Each script supplies its own action to `deploy`.

| Make | Action and arguments | Script in `scripts/` |
| --- | --- | --- |
| `make status` | `status` | `status-deployment.sh` |
| `make check` | `check` (optional `--json`) | `check-deployment.sh` |
| `make verify` | `verify` | `verify-deployment.sh` |
| `make setup` | `setup` | `setup-deployment.sh` |
| `make build COMPONENT=NAME` | `build --component NAME` | `build-deployment.sh` |
| `make data COMPONENT=shakemap DATA_ACTION=ACTION` | `data --component shakemap --data-action ACTION` | `data-deployment.sh` |
| `make finalize COMPONENT=shakemap` | `finalize --component shakemap` | `finalize-deployment.sh` |
| `make verify-image` | `verify --live --component pyfinder` | `verify-deployment.sh` |
| `make verify-caller` | `verify-caller` (optional `--evidence PATH`) | `verify-caller-deployment.sh` |
| `make verify-native` | `verify --live --component shakemap` | `verify-deployment.sh` |
| `make start COMPONENT=NAME` | `start --component NAME` | `start-deployment.sh` |
| `make stop COMPONENT=NAME` | `stop --component NAME` | `stop-deployment.sh` |
| `make test` | `test` | `test-deployment.sh` |
| `make reset` | `reset` | `reset-deployment.sh` |

## Options

Pass one-time options on the Make command line. For direct scripts set the
build and data options in the environment. Keep them out of `deployment.env`.

| Option | Where it applies |
| --- | --- |
| `SHAKEMAP_URL` | Address reachable from PyFinder when `install` creates a new settings file. Edit `PYFINDER_SHAKEMAP_URL` in an existing file. |
| `NO_CACHE=1` | Skip Docker layer cache on builds performed by `install` or `build`. |
| `DATA_ACTION` | [Inspect, validate, provision or stage global grids](../docs/data-preparation.md#global-grids) with `inspect`, `validate`, `provision` or `stage`. |
| `VS30_SOURCE`, `TOPO_SOURCE`, `NO_DOWNLOAD=1` | Supply local grid files or prevent grid downloads during `install`, `provision` or `stage`. Other downloads can still occur. |
| `EVIDENCE` | Choose an unused absolute [report directory](../docs/verification.md#find-the-report) for `make install` or `make verify-caller`. |

## Alternate settings

Make uses `deployment.env`. For a different file, use the scripts above
with `--config "$config"` for every setup, build, data, finalize, check,
verify, verify-caller, start or stop command. All settings files share
this checkout's `runtime/` and the same Docker names.

**1. Check the image and connection.** ShakeMap must be ready and the
PyFinder container absent. Keep `PYFINDER_SHAKEMAP_ENABLED=false` in your
chosen file. Replace the path and use the same terminal throughout.

```sh
config=/absolute/path/to/other.env
./scripts/verify-deployment.sh --live --component pyfinder --config "$config"
```

If the image check passes, check the connection.

```sh
./scripts/verify-caller-deployment.sh --config "$config"
```

**2. Review the queue.** Continue only if both checks passed.

```sh
./scripts/check-deployment.sh --config "$config"
```

Expect `BLOCKED` while PyFinder is absent and integration is disabled.
[Investigate other findings](../docs/verification.md#before-activation).

**3. Start PyFinder.** When ready to process live events, set
`PYFINDER_SHAKEMAP_ENABLED=true` in the same file. The next command
starts PyFinder **without asking**.

```sh
./scripts/start-deployment.sh --component pyfinder --config "$config"
```

**4. Check both containers** once PyFinder starts.

```sh
./scripts/verify-deployment.sh --config "$config"
```

[Check the current EMSC listener log](../docs/verification.md#after-startup)
yourself. The component command skips the automatic listener check.

## Helpers and tests

| Python module | Responsibility |
| --- | --- |
| `workflow.py` | Guided installation, activation, listener check and shutdown. |
| `deployment.py` | Settings, component commands, container checks and scheduler reset. |
| `cleanup.py` | Check Docker ownership, review saved work and remove confirmed resources. |
| `check_deployment.py` | Read-only [diagnostic report and exit codes](../docs/verification.md#interpret-make-check). |
| `verify_caller_boundary.py` | Check the installed caller, mounted folders and service connection. |
| `calculation_fixture.py` | Handle the [optional synthetic calculation](../docs/verification.md#optional-synthetic-native-calculation) using `--calculation-fixture`, `--event-id` and optional `--expect-native`. |

Use [`make test`](../docs/verification.md#optional-developer-host-tests) for
offline host tests. [Installed image and service checks](../docs/verification.md)
are separate operations. The test suite does not start the deployment.
