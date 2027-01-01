# Deployment verification

Run these checks from `pyfinder-deploy` with the workspace environment active.
In a new terminal, run `source ../.venv/bin/activate` from that directory.
The deployment tools automatically use `pyfinder-deploy/runtime/` for both
containers.

## Verification layers and order

Follow the [installation guide](../README.md) for setup and startup. Use this
table to find the check you need. Normal installation requires no host install
of PyFinder or ParamWS.

> **Reserve `shakemap-docker-verification` for the installation test.** Both
> `make finalize COMPONENT=shakemap` and `make verify-native` keep this ID
> fixed for reproducibility. Each run archives the previous result and gets
> a new sequence. Allow disk space for those archives. The helpers reuse
> matching XML files without replacing them. If inputs differ or include
> extra files, preserve the directory and review it before retrying.

| When | Check | What you learn |
| --- | --- | --- |
| After [preparing global data](data-preparation.md) | `make finalize COMPONENT=shakemap` | Can ShakeMap run inside Docker and produce results for the supplied global test earthquake? Success leaves the service running. |
| Before live startup | [Check the PyFinder image](#check-the-pyfinder-image) | Can the installed software load and prepare inputs offline? |
| With ShakeMap running | [Check the ShakeMap connection](#check-the-shakemap-connection) | Can PyFinder reach ShakeMap and share input files? |
| Before starting or resuming PyFinder | [Review `make check`](#before-activation) | Which settings, files or queued tasks need attention? |
| With both containers running | [Run `make verify`](#after-startup) | Do the images, storage mounts and PyFinder settings match the deployment? |

Skip the [synthetic calculation](#optional-synthetic-native-calculation) and
[developer tests](#optional-developer-host-tests) for ordinary installation.
Successful finalization already starts and tests ShakeMap.
For regional results, [test each ShakeMap profile you intend to use](#check-a-regional-calculation)
separately with a representative event.

## Before activation

For a new installation or upgrade, keep `PYFINDER_SHAKEMAP_ENABLED=false`
in `deployment.env`. Both temporary checks need the name `pyfinder-docker`.
Even a stopped container holds that name. If one exists and you are replacing it,
[save its files and follow the upgrade procedure](installation-and-operations.md#upgrade-the-caller).

1. Run the [image check](#check-the-pyfinder-image).
2. Once it passes, run the [connection check](#check-the-shakemap-connection).
3. Once both pass, run `make check`. Review the findings below before enabling
   live processing.

For a [restart of an unchanged installation](installation-and-operations.md#stop-and-restart),
keep the existing container. Start ShakeMap first and review `make check` while
PyFinder is still stopped. You can skip the two temporary checks for this restart.

> **Expect `BLOCKED` before startup.** Make may print an error because PyFinder
> is absent or stopped. During installation, disabled integration also appears
> as a problem. Review each finding before continuing. Starting PyFinder just
> to clear the report can trigger overdue work.

On a fresh installation, PyFinder creates an empty queue at startup and the
default `PYFINDER_ALERT_CONFIG=` disables email. Neither needs setup. Review
queue or mail settings only if the report flags them or you want to enable mail.

| Finding | What to do |
| --- | --- |
| PyFinder absent for installation or stopped for restart | Expected at this step. Check for other problems, especially a stale image or incorrect mounts. |
| PyFinder source settings blocked | Read the detailed reason. Only disabled integration is expected during the temporary checks. Correct other settings errors first. |
| ShakeMap unavailable, invalid global data, failed image check or failed connection | Fix the reported problem and repeat the affected check before startup. |
| Missing or unverified regional files or models | You can finish global setup. Use the [profile findings](data-preparation.md#check-what-shakemap-already-has) to identify any gaps and test the regions you plan to use. |
| Overdue pending work | PyFinder resumes it at startup. Decide whether it should run. Preserve the queue while reviewing it. |
| Queue state unknown | Check for an active process or unfinished database writes. Resolve the uncertainty before resuming. |
| Email delivery unverified | [Review the email settings](installation-and-operations.md#overwrite-and-email-settings) and verify delivery separately, or set `PYFINDER_ALERT_CONFIG=` to disable mail. |
| Obsolete `PYFINDER_SHAKEMAP_CONFIGURATION` | PyFinder ignores this setting. You can remove it at your convenience. |

Once you've addressed the applicable findings, follow the [live startup instructions](../README.md#5-start-and-operate-pyfinder).

## Check the PyFinder image

This check runs temporary containers with networking disabled and temporary
storage. It uses the packages installed in the image. No FinDer calculation,
provider request or email delivery takes place.

```sh
make verify-image
```

Look for `Installed image verification passed`. The check covers the Python
and base image versions, package locations, runtime user, logging and
preparation of FinDer inputs.

If you're checking a specific dependency release, record the image ID and
compare `paramws_commit` in `PYFINDER_IMAGE_RESULT` with the revision you
intend to deploy. A build can reuse a cached dependency. For a newer version,
follow the
[dependency refresh procedure](installation-and-operations.md#upgrade-the-caller)
and verify the fix separately.

## Check the ShakeMap connection

Keep integration disabled and ShakeMap running. A temporary PyFinder container
tests the [address configured in step 2](installation-and-operations.md#choose-the-shakemap-url).
It uses the same user (`1000:1000`) and shared storage as the live application.
A successful request from the host alone cannot confirm this connection.

Choose a **new report folder** outside `runtime/`. Its parent must already exist
and use an absolute path with all symbolic links resolved. The example uses
`pwd -P` to find the physical workspace path. Change `probe-001` if that
name already exists. Let the helper create the folder.

```sh
make verify-caller EVIDENCE="$(cd .. && pwd -P)/probe-001"
```

The helper checks service readiness and the profile list. It creates temporary
files in `runtime/shakemap/data/inputs/` to confirm the host and container can
read each other's files, then removes its files and temporary container.
It does not start monitoring, run FinDer, submit a calculation or send mail.

- **Success.** When the terminal prints `Finite installed caller checks passed`,
  continue to [`make check`](#interpret-make-check). For details, the report
  folder's `summary.json` lists any missing profiles in `result.missing_configurations`.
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

For other output or settings, choose **one** of these alternatives.

| Need | Command |
| --- | --- |
| Full JSON details | `./scripts/check-deployment.sh --json` |
| Another settings file | `./scripts/check-deployment.sh --config /absolute/path/to/deployment.env` |

Replace the example path with your file's absolute path. Another settings file
still uses this checkout's `runtime/`. For automation, invoke the script directly
to distinguish the exit codes below. GNU Make returns 2 on a failed recipe.

| Status | Meaning | Script exit code |
| --- | --- | --- |
| `usable` | The checks found no known problem. | 0 |
| `degraded` | You can proceed with the reported limitations. | 0 |
| `blocked` | A problem or decision needs attention. See [expected findings before startup](#before-activation). | 1 |
| `unverified` | The check could not determine the result, for example because the service was unreachable. | 2 |

`blocked` takes precedence over `unverified`. Incorrect command usage also returns 2.

### What the report covers

- **Settings and regions.** The check reads PyFinder's source checkout. It asks
  the running ShakeMap service to inspect the global profile and each profile it
  can identify from those settings. An older service may lack this check.
  A passing report cannot confirm which code is installed in the PyFinder image
  or whether a calculation will succeed.
- **Regional failures.** PyFinder tries the selected region first. After a
  confirmed regional configuration failure, it may submit one separate global
  calculation. The report cannot guarantee that recovery will work.
- **Queue.** An absent database means PyFinder starts with an empty queue.
  The check reads counts and overdue tasks only when PyFinder is inactive and
  the database can be safely inspected. An active or uncertain queue is
  `unverified`. The [scheduler reset](installation-and-operations.md#deliberate-scheduler-reset)
  permanently deletes scheduling history and pending work. It is never part of
  verification.
- **Email.** The check sends no mail. Configured or automatically discovered
  email remains unverified.

## After startup

Once both containers are running, check their images, storage mounts, PyFinder
settings and the service's readiness and configuration list.

```sh
make verify
```

Look for `Host preflight passed`. On failure, use `make check` and the
[troubleshooting guide](installation-and-operations.md#logs-and-troubleshooting).
This check starts no containers and runs no earthquake calculations.

## Check a regional calculation

Use this test when you need results for a particular ShakeMap region. It is
separate from the global installation test. ShakeMap must be running, but
PyFinder can stay stopped.

### Check for missing files and models

If `make check` shows `USABLE` for this profile or a direct profile check
returned `NO_KNOWN_BLOCKERS`, use that result while the image, settings and
data remain unchanged. Otherwise, [check the profile and resolve any findings](data-preparation.md#check-what-shakemap-already-has).
These checks cannot establish that an actual calculation will succeed.

### Run one representative calculation

- Replace `my_shakemap` with the name of the profile you just checked.
- The commands use `http://localhost:9010` on the host. For a different
  address, add `--url http://127.0.0.1:19010` immediately after `shake-in-docker`
  in each command, using your actual host and port.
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

Choose a new report folder and a calculation ID unused in the playback,
input, product, job and archive folders. Change `global-001` to an unused
name containing only letters A–Z or a–z, digits, hyphens or underscores.
Keep the prefix `pyfinder-verification-` and suffix `_t00000`. The full ID
can have at most 231 characters. These rules apply only to this helper.

```sh
./scripts/verify-caller-deployment.sh \
  --evidence "$(cd .. && pwd -P)/synthetic-001" \
  --calculation-fixture tests/fixtures/shakemap-global.json \
  --event-id pyfinder-verification-global-001_t00000
```

The JSON file supplies the origin time in UTC, location, magnitude, depth and
station peak ground acceleration in cm/s². Keep `network`, `station`, `channel`
and `location` as separate JSON fields. The first observation has PyFinder
identifier `XX.S01.HNE.00`. Its ShakeMap XML station code is `S01`.

The helper submits once and follows the accepted sequence. If the result is
uncertain, check the job before retrying. A timeout does not cancel accepted work.

Inspect `summary.json` in your report folder. The default expected outcome is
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

These tests include PyFinder input preparation with sample data. They use
temporary files, simulated commands and a local HTTP server. They do not run
FinDer or verify a deployed service.

### Comprehensive ShakeMap recheck

This optional command runs the ShakeMap host test suite, checks modules inside
the container, then tests the running service with a global calculation. It
requires a running, finalized ShakeMap service. Host PyFinder and ParamWS
are unnecessary.

> **Plan for interruption.** The recheck archives the preceding test. A failure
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

Look for `All three verification sections passed.` If the service stops or
becomes unavailable, [inspect the logs](installation-and-operations.md#logs-and-troubleshooting),
correct the reported error and repeat the [finalization step](../README.md#start-shakemap-and-run-the-global-test).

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
