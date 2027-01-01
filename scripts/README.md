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

For a new installation, [prepare the folders and settings](../README.md#prepare-the-folders-and-settings)
and follow the three stages in order.

1. [Build PyFinder and ShakeMap](../README.md#stage-1-build-pyfinder-and-shakemap).
2. [Put the two files in place or run `make data`](../README.md#stage-2-prepare-the-shakemap-data).
3. [Test and start ShakeMap](../README.md#stage-3-test-and-start-shakemap).

Then [check PyFinder](../README.md#check-pyfinder-before-starting-it) and
[review your regions and queue](../README.md#5-start-live-processing).
For an existing deployment, follow the [maintenance guide](../docs/installation-and-operations.md).

### Before you run a command

- **Component start skips approval.** PyFinder can immediately resume work and send mail.
- **Component stop acts by name.** It skips the checkout and queue checks.
- **Run `make verify-native` and finalization separately.** Both run a real
  calculation and can stop ShakeMap on failure.
- **`make reset` permanently deletes scheduler rows without confirmation.**
  Read the [reset procedure](../docs/installation-and-operations.md#deliberate-scheduler-reset) first.

Replace `NAME` with `pyfinder` or `shakemap`. Only set `COMPONENT` where
shown. To use a script directly, run `source ../.venv/bin/activate`
first. Each script supplies its own action to `deploy`.

| Make | Action and arguments | Script in `scripts/` |
| --- | --- | --- |
| `make status` | `status` | `status-deployment.sh` |
| `make check` | `check` (optional `--json`) | `check-deployment.sh` |
| `make verify` | `verify` | `verify-deployment.sh` |
| `make setup` | `setup` | `setup-deployment.sh` |
| `make build COMPONENT=NAME` | `build --component NAME` | `build-deployment.sh` |
| `make data` | `data --component shakemap --data-action provision` | `data-deployment.sh` |
| `make data DATA_ACTION=ACTION` | `data --component shakemap --data-action ACTION` | `data-deployment.sh` |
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
| `SHAKEMAP_URL` | Optional URL for the same [ShakeMap service](../docs/installation-and-operations.md#choose-the-shakemap-url) when creating a settings file. For an existing file edit `PYFINDER_SHAKEMAP_URL`. |
| `NO_CACHE=1` | Skip Docker layer cache on builds performed by `install` or `build`. |
| `DATA_ACTION` | Omit this for ordinary downloads and copies. Use `inspect` to [list files](../docs/data-preparation.md#inspect-existing-grids), `validate` to [check both files](../docs/data-preparation.md#validate-the-grids), or `stage` on the Make command line to [prepare replacements](../docs/data-preparation.md#replace-an-existing-grid). |
| `VS30_SOURCE`, `TOPO_SOURCE` | Supply one or both [local files](../docs/data-preparation.md#use-files-you-already-have). Supplying both paths prevents both grid downloads. |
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
