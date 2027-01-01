# Deployment verification

**Installing for the first time?** Follow the [installation guide](../README.md).
`make install` runs the global ShakeMap test, checks the PyFinder image and
connection, then reviews the queue. It leaves PyFinder offline. You don't
need to install PyFinder or ParamWS on your computer.

**Already running?** Skip to [checking both containers and the EMSC listener](#after-startup).

## Choose a check

Use the [individual commands](../scripts/README.md#individual-commands) for
troubleshooting or maintenance. Run them from `pyfinder-deploy`. In a new
terminal, activate the environment there with `source ../.venv/bin/activate`.
Make uses `deployment.env` and the shared `runtime/` folder. If you chose a
different file, follow [alternate settings](../scripts/README.md#alternate-settings).

> **Never run `make verify-native` during finalization, including `make install`.**
> Both use the reserved calculation ID `shakemap-docker-verification`.
> Each run archives the previous result and gets a new sequence.
> Allow disk space for those archives. The helpers reuse
> matching XML files without replacing them. If inputs differ or include
> extra files, preserve the directory and review it before retrying.

| When | Check | What you learn |
| --- | --- | --- |
| After [preparing global data](data-preparation.md) | `make finalize COMPONENT=shakemap` | Can ShakeMap run inside Docker and produce results for the supplied global test earthquake? Success leaves the service running. |
| Before live startup | [Check the PyFinder image](#check-the-pyfinder-image) | Can the installed software load and prepare inputs offline? |
| With ShakeMap running | [Check the ShakeMap connection](#check-the-shakemap-connection) | Can PyFinder reach ShakeMap and share input files? |
| Before starting or resuming PyFinder | [Review `make check`](#before-activation) | Which settings, files or queued tasks need attention? |
| With both containers running | [Run `make verify` and check the listener log](#after-startup) | Do the images, storage mounts and PyFinder settings match the deployment? Has this listener connected to EMSC? |

Finalization tests writable ShakeMap paths as `1000:1000`, checks installed
modules and data, and runs the global calculation before publishing the port.
It checks the retained result through the public service before marking it
ready. [Test any profiles you plan to use](#check-a-regional-calculation)
separately with representative events.

## Before activation

`make start` restarts ShakeMap if it is stopped. If the ShakeMap container
is missing, follow [installation recovery](installation-and-operations.md#retry-an-installation).

- **First start.** The installer checks the PyFinder image and connection
  again. It temporarily disables integration for both checks.
- **[Restart](installation-and-operations.md#stop-and-restart).** The installer
  reuses the stopped PyFinder container. It checks the image, mounts, network
  and saved settings without creating another PyFinder container.

The launcher refuses an older PyFinder image that lacks startup checks.
Follow the [caller upgrade](installation-and-operations.md#upgrade-the-caller)
if you need to rebuild it.

When integration is enabled, PyFinder checks readiness and the shared host
directory from inside its container before starting the EMSC listener or
opening the scheduler database. A custom URL must also match the bridge
service's image ID and concurrency limit. If the connection check fails,
PyFinder exits. Check `docker logs pyfinder-docker` before retrying.

Review the queue and warnings before confirming with `START`. Approval can
enable integration in `deployment.env` and resume scheduled work.

**For manual checks**, keep `PYFINDER_SHAKEMAP_ENABLED=false` in
`deployment.env`. Both checks need the name `pyfinder-docker`, so run them
one at a time. Even a stopped container holds that name. If replacing it,
[save its files and follow the upgrade procedure](installation-and-operations.md#upgrade-the-caller).

1. Run [`make verify-image`](#check-the-pyfinder-image).
2. Once it passes, run [`make verify-caller`](#check-the-shakemap-connection).
3. If both checks pass (exit status 0), run `make check` and review the findings below.

**Expect a separate `make check` to report `BLOCKED` and exit nonzero
before startup.** The guided commands account for the expected findings
below. Investigate other findings before approving live work. A fresh
installation starts with an empty queue and email disabled.

| Finding | What to do |
| --- | --- |
| PyFinder absent for installation or stopped for restart | Expected at this step. Check for other problems, especially a stale image or incorrect mounts. |
| PyFinder source settings blocked | Read the detailed reason. Only disabled integration is expected during the temporary checks. Correct other settings errors first. |
| ShakeMap unavailable, invalid global data, failed image check or failed connection | Fix the reported problem and repeat the affected check before startup. |
| Missing or unverified regional files or models | You can finish global setup. PyFinder still tries matching profiles and global recovery can fail. Before `START`, [resolve findings](data-preparation.md#check-what-shakemap-already-has) and [test the regions you rely on](#check-a-regional-calculation). |
| Overdue pending work | PyFinder resumes it at startup. Decide whether it should run. Preserve the queue while reviewing it. |
| Jobs still marked `processing` after shutdown | Check those jobs before starting PyFinder. Startup marks abandoned jobs as failed. |
| Queue state unknown | Check for an active process or unfinished database writes. Resolve the uncertainty before resuming. |
| Email delivery unverified | [Review the email settings](installation-and-operations.md#overwrite-and-email-settings) and verify delivery separately, or set `PYFINDER_ALERT_CONFIG=` to disable mail. |
| Obsolete `PYFINDER_SHAKEMAP_CONFIGURATION` | PyFinder ignores this setting. You can remove it at your convenience. |

After review, use [guided startup](../README.md#5-start-live-processing) for
`deployment.env` or [manual startup](../scripts/README.md#alternate-settings)
for another file.

## Check the PyFinder image

This check runs temporary containers with networking disabled and temporary
storage. It uses the packages installed in the image. No FinDer calculation,
provider request or email delivery takes place.

```sh
make verify-image
```

Look for `[OK] PyFinder image checks passed.` This covers Python, the base
image, installed packages, the container user, logging and preparation of
FinDer inputs. The check uses temporary folders. The next step checks
access to the shared `runtime/`.

If you're checking a dependency release, record the image ID and compare
the displayed ParamWS commit with the revision you intend to deploy.
Redirected standard output includes the full `PYFINDER_IMAGE_RESULT` record
with `paramws_commit`. A build can reuse a cached dependency. For a newer version,
follow the
[dependency refresh procedure](installation-and-operations.md#upgrade-the-caller)
and verify the fix separately.

The image verifier uses a temporary container as UID 1000 to clean up
its test outputs. On Linux, check the reported path and ownership if
cleanup fails. Treat this as a failed check.

## Check the ShakeMap connection

Keep integration disabled, ShakeMap running and the `pyfinder-docker` name
free. A temporary PyFinder container
tests the [configured address](installation-and-operations.md#choose-the-shakemap-url).
It uses the same `pyfinder-shakemap` network, user (`1000:1000`) and shared
storage as the live application.
A successful request from the host alone cannot confirm this connection.

```sh
make verify-caller
```

Look for `[OK] PyFinder reached ShakeMap and shared the input files.`

The check covers installed modules, service readiness and the profile list.
Like startup, it needs access to `http://shakemap-docker:9010` even when
you set a custom URL. Both addresses must report the same image ID, shared
host directory and concurrency limit. The check also compares these values
with this deployment.

The check creates and removes temporary files in two places.

- In `runtime/pyfinder/` and its `state`, `logs`, `playbacks` and `runs`
  folders, it tests whether the container user can create files.
- In `runtime/shakemap/data/inputs/`, it checks that the host and the
  container can each read a file written by the other.

No monitoring, FinDer run, calculation or email delivery occurs. A successful
check cannot establish access to every existing file, nested log directory
or database. On Linux, check [permissions](installation-and-operations.md#fix-permission-errors)
for both the host user and the container identity. The check does not change
ownership or permissions on your working folders.

### Find the report

The connection check prints the path to a private `pyfinder-probe-<unique-id>` folder
in the host's temporary directory. This also applies to checks during
`make install` and `make start`. Temporary files can expire. The temporary
directory must be outside the workspace. If needed, set `TMPDIR` to a
writable directory outside it before `make start`, which ignores `EVIDENCE`.
To keep the report elsewhere, use `EVIDENCE` with `make install` or
`make verify-caller`. Choose an unused absolute path outside the workspace.
Its parent must already exist, with symbolic links resolved. This example
puts the report in your home directory. Change the name each time.

```sh
make verify-caller EVIDENCE="$(cd "$HOME" && pwd -P)/pyfinder-probe-001"
```

- **Success (exit 0).** `summary.json` lists any missing profiles in
  `result.missing_configurations`. For manual verification, continue to
  [`make check`](#interpret-make-check).
- **Failure.** Read the terminal error and any available `summary.json`,
  `stdout.log` and `stderr.log`. Early failures can occur before a folder is
  created. Fix the reported issue and retry with a new folder name.

## Interpret `make check`

Run the standard diagnostic whenever you need a read-only report.

```sh
make check
```

It inspects settings, Docker images and containers, ShakeMap health and profiles,
and the PyFinder scheduling queue. It prints findings and suggested actions to
the terminal. It leaves the deployment unchanged and saves no report.

For other output or settings, use the script directly.

| Need | Command |
| --- | --- |
| Full JSON details | `./scripts/check-deployment.sh --json` |
| Another settings file | `./scripts/check-deployment.sh --config /absolute/path/to/deployment.env` |

Replace the example path with your file's absolute path. Keep using
[the same settings file](../scripts/README.md#alternate-settings). For automation, invoke the script directly
to distinguish the exit codes below. GNU Make returns 2 on a failed recipe.

| Status | Meaning | Script exit code |
| --- | --- | --- |
| `usable` | The checks found no known problem. | 0 |
| `degraded` | You can proceed with the reported limitations. | 0 |
| `blocked` | A problem or decision needs attention. See [expected findings before startup](#before-activation). | 1 |
| `unverified` | The check could not determine the result, for example because the service was unreachable. | 2 |

`blocked` takes precedence over `unverified`. Incorrect command usage also returns 2.

**If PyFinder is running**, the check skips its active database. This can
produce `unverified` and a nonzero exit even during normal operation.
Review other findings and [verify the running deployment and listener](#after-startup).

### What the report covers

- **Settings and regions.** The check reads PyFinder's source checkout. It asks
  the running ShakeMap service to inspect the global profile and each profile it
  can identify from those settings. An older service may lack this check.
  A passing report cannot confirm which code is installed in the PyFinder image
  or whether a calculation will succeed.
- **Regional failures.** PyFinder tries the selected region first. After a
  confirmed regional configuration failure, it may submit one separate global
  calculation. The report cannot guarantee that recovery will work.
- **Queue.** A fresh installation has no database or SQLite sidecar files.
  If only `-wal`, `-shm` or `-journal` files remain, preserve them and check
  the database restore before starting PyFinder.
  The check reads counts and overdue tasks only when PyFinder is inactive and
  the database can be safely inspected. An active or uncertain queue is
  `unverified`. The [scheduler reset](installation-and-operations.md#deliberate-scheduler-reset)
  permanently deletes scheduling history and pending work. It is never part of
  verification.
- **Email.** The check sends no mail. Configured or automatically discovered
  email remains unverified.

## After startup

When `make start` launches PyFinder, it waits up to 45 seconds for a new
EMSC connection in the listener log, then checks the running deployment.
**A failed check can leave PyFinder live.** Check `make status` and the logs
before retrying. An already running PyFinder gets only the deployment check.

**Check both containers.** This command checks the images, mounts, settings,
network and loopback port. With integration enabled it also runs the installed
client inside PyFinder to read `/healthz` and `/config`. It applies the same
[connection checks](#check-the-shakemap-connection) to the configured URL
and the Docker address, including the comparison with the host.

```sh
make verify
```

Expect these messages with integration enabled.

```text
[OK] PyFinder can reach the expected ShakeMap service.
[OK] Both containers are running. Images, mounts, network and settings match.
```

The check submits no calculations and leaves running processes in place.
Check the EMSC connection separately.

**Check the EMSC listener.** Read the latest log entries.

```sh
tail -n 50 runtime/pyfinder/logs/continuous/seismiclistener.log
```

Look for `WebSocket connection established` since startup. If you see a later
closure, error or retry, wait for a subsequent successful connection. An old
connection or an attempt to connect is insufficient. If the relevant entries
are outside the last 50 lines, review the earlier log entries. If the listener
cannot connect or `make verify` fails, use `make status`, `make check` and the
[troubleshooting guide](installation-and-operations.md#logs-and-troubleshooting).
Confirm provider requests, FinDer results and the complete workflow separately.

## Check a regional calculation

Use this test when you need results for a particular ShakeMap region. It is
separate from the global installation test. ShakeMap must be running, but
PyFinder can stay stopped.

### Check for missing files and models

If you see only a count, use `./scripts/check-deployment.sh --json` for names.
If this profile passes its static check in `make check` or a direct profile check
returned `NO_KNOWN_BLOCKERS`, use that result while the image, settings and
data remain unchanged. Otherwise, [check the profile and resolve any findings](data-preparation.md#check-what-shakemap-already-has).
These checks cannot establish that an actual calculation will succeed.

### Run one representative calculation

- Replace `my_shakemap` with the name of the profile you just checked.
- The commands use `http://127.0.0.1:9010` on the host. For a different
  address, add `--url http://127.0.0.1:19010` immediately after `shake-in-docker`
  in each command, using your actual host and port.
- Choose an unused calculation ID. The name `regional-test-001` is an example.
  Set `TEST_ID` once and keep the same terminal open for all three commands.
- Use `event.xml` and `event_dat.xml` from the same representative ShakeMap
  input set. For a previous event, look in `runtime/shakemap/data/inputs/<id>/`
  and confirm the files still match that event. Supply their absolute **host**
  paths. Add another `--file` for each extra input, such as a rupture file.
- `--overwrite false` archives earlier products and service records only.
  Uploads can replace shared inputs. Omitted files such as `rupture.json`
  can carry over into the new calculation. Use a fresh ID.

```sh
TEST_ID=regional-test-001
shake-in-docker submit "$TEST_ID" --configuration my_shakemap --overwrite false \
  --file /absolute/path/event.xml --file /absolute/path/event_dat.xml
```

Save the returned `internal_sequence`. This number identifies your attempt
even if someone later reuses the ID. In a new terminal, set `TEST_ID` again
to your chosen ID.

> **If a response is lost, check the original job before submitting again.**
> A timeout does not cancel an accepted calculation.

### Find the accepted job

> **Reading long reports** — The client prints JSON on one line. For a more
> readable view, append `| python -m json.tool` to a `check`, `status` or
> `products` command. Read the status in the report itself.

```sh
shake-in-docker status "$TEST_ID"
```

Find the row in `jobs` with the saved `internal_sequence`. Repeat the status
command while it is `QUEUED` or `RUNNING`. If the job was archived, inspect
`archives` for that attempt. A newer job with the same ID has its own sequence.

| Field | What to check |
| --- | --- |
| `status` | Wait for `SUCCESS` or `FAILED`. |
| `job_completed` and `products_ready` | A successful job needs both set to `true`. A failed job can also have `job_completed=true`. |
| `failure` and `native_outcome` | On failure, read the reported reason before correcting the inputs or configuration. |
| `shared_paths.service_log` and `shared_paths.shake_log` | Open these host paths for the service and calculation logs. |
| `provenance` and `shared_paths.provenance` | Confirm which configuration, image and inputs produced the result. |

### Confirm the products

For a successful current job, run the following command.

```sh
shake-in-docker products "$TEST_ID"
```

- Match `current.internal_sequence` to your saved number.
- Require `current.manifest_state="complete"` and `passed=true` for every
  check in `current.required_products`.
- Review file names and sizes in `current.products`. Keep the manifest at
  `current.shared_paths.product_manifest` with the logs and provenance record.
  The manifest contains file hashes.

Review the resulting maps and scientific output for the intended event and
region. Use a fresh ID for a repeat test unless you deliberately plan to archive
or replace the previous result.

## Optional synthetic native calculation

This optional test sends synthetic data through PyFinder's installed input
preparation code to **a real ShakeMap calculation**. It bypasses FinDer and
the live scheduler. ShakeMap may contact external services, including STREC.

Use the [connection check prerequisites](#check-the-shakemap-connection).
Confirm ShakeMap is idle with `shake-in-docker queue` on the default local
service. For a custom port, use `shake-in-docker --url http://127.0.0.1:19010 queue`
with your own address. Both `capacity.running` and `capacity.queued` must be zero.

Choose a calculation ID unused in the playback,
input, product, job and archive folders. Change `global-001` to an unused
name containing only letters A–Z or a–z, digits, hyphens or underscores.
Keep the prefix `pyfinder-verification-` and suffix `_t00000`. The full ID
can have at most 231 characters. These rules apply only to this helper.

```sh
./scripts/verify-caller-deployment.sh \
  --calculation-fixture tests/fixtures/shakemap-global.json \
  --event-id pyfinder-verification-global-001_t00000
```

The JSON file supplies the origin time in UTC, location, magnitude, depth and
station peak ground acceleration in cm/s². Keep `network`, `station`, `channel`
and `location` as separate JSON fields. The first observation has PyFinder
identifier `XX.S01.HNE.00`. Its ShakeMap XML station code is `S01`.

The helper submits once and follows the accepted sequence. If the result is
uncertain, check the job before retrying. A timeout does not cancel accepted work.

Inspect `summary.json` in the [report folder](#find-the-report).
The default expected outcome is
`SUCCESS`. The helper checks the selected profile, logs, provenance, required
products and file hashes. It keeps inputs, a separate SQLite database and
available diagnostics under
`runtime/pyfinder/playbacks/<event_id>/shakemap-verification/`, including
records from failed runs. The service retains its outputs.

For a deliberately failing test, add `--expect-native FAILED` to the command.
Matching an expected failure cannot establish regional readiness. This test
exercises one profile and skips the scheduler's global recovery logic.

## Optional developer host tests

### Deployment and application fixture tests

Check the active workspace interpreter first.

```sh
python --version
```

Continue only with Python 3.12 or newer. Keep an older operator environment
intact. These tests require the PyFinder scientific dependencies on the host.
If needed, install ParamWS from the application's chosen upstream branch.

```sh
python -m pip install \
  'paramws-clients @ git+https://github.com/pyfinder-dev/paramws-clients.git@master'
```

Once ParamWS is available, install PyFinder from the sibling checkout.

```sh
python -m pip install -e ../pyfinder
```

Run the deployment tests once the dependencies are available.

```sh
make test
```

The tests cover guided commands, cleanup, deployment checks and PyFinder
input preparation with sample data. They use temporary files, simulated
commands and a local HTTP server. They do not activate live processing,
run FinDer or verify a deployed service.

## Comprehensive ShakeMap recheck

This optional command runs the ShakeMap host test suite, checks modules inside
the container, then tests the running service with a global calculation. It
requires a running, finalized ShakeMap service. Host PyFinder and ParamWS
are unnecessary.

> **Plan for interruption.** Stop external submissions and let jobs finish.
> If PyFinder is running, follow the [planned stop precautions](installation-and-operations.md#stop-and-restart)
> and stop only PyFinder with `make stop COMPONENT=pyfinder` after checking
> container ownership. Keep ShakeMap running for the recheck.
> Never run this alongside `make install` or `make finalize COMPONENT=shakemap`.
> The recheck archives the preceding test. A failure
> during container or service checks can mark ShakeMap unavailable and stop it.
> Choose a time when interruption is safe.

Install ShakeMap's host test dependencies first. The command runs from the
ShakeMap checkout because its requirements include the local package.

```sh
(cd ../shakemap-docker && python -m pip install -r requirements.txt)
```

After installation succeeds, run the recheck from `pyfinder-deploy`.

```sh
make verify-native
```

Require exit status 0 for the full recheck. If you stopped PyFinder,
[review the queue and resume it](installation-and-operations.md#start-live-processing)
after success. If the service stops or becomes
unavailable, [inspect the logs](installation-and-operations.md#logs-and-troubleshooting),
correct the reported error and repeat [finalization](installation-and-operations.md#data-initialization-and-ownership).

## Evidence limits

- A successful global test leaves regional profiles untested. Each needs its
  own models, grids, polygons, settings and representative events.
- A successful software check cannot establish scientific accuracy across
  geographic areas, models or future inputs.
- To exercise provider access and FinDer, use [real playback](installation-and-operations.md#real-playback).
  Playback uses data available today and leaves continuous monitoring active.
  Scheduler recovery, email delivery and process supervision need separate checks.
- Keep the image IDs, dependency versions, logs, inputs and results for each
  accepted deployment. Save local configuration changes separately because a
  fresh checkout cannot reproduce runtime edits. Repeat the affected checks
  whenever code, settings or data change.
