"""Guard the shared Docker names and remove only reviewed, stopped deployments."""

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import stat
import sys


TARGETS = {"pyfinder-docker": "pyfinder:dev", "shakemap-docker": "shakemap-docker:latest"}
CONFIRM = "REMOVE CONTAINERS AND TAGS INCLUDING CONTAINER-ONLY FILES"


def _docker(deployment, *args):
    return deployment.run(["docker", *args], cwd=deployment.ROOT, capture=True, timeout=30)


def _project_image(tag, image):
    """Recognize the component even if a rebuild moved its tag to a newer ID."""
    config = image.get("Config")
    if not isinstance(config, dict) or not isinstance(config.get("Labels"), dict):
        return False
    labels = config["Labels"]
    if tag == "pyfinder:dev":
        return (
            config.get("Entrypoint") == ["/usr/local/bin/pyfinder-entrypoint"]
            and config.get("User") == "1000:1000" and config.get("Cmd") == ["continuous"]
            and labels.get("org.opencontainers.image.base.name") == "ghcr.io/sceylan/finder-base:gmt5"
        )
    return (
        config.get("Entrypoint") == ["/app/entrypoint.sh"] and config.get("User") == "sysop"
        and bool(labels.get("org.usgs.shakemap.release"))
    )


def _mounts_match(deployment, name, mounts):
    runtime = deployment.service_runtime()
    target = deployment.CONTAINER_RUNTIME
    expected = {target: (str(runtime), True)}
    if name == "shakemap-docker":
        for dataset in ("global", "regional", "test"):
            path = runtime / "shakemap/data" / dataset
            deployment.absolute_directory(str(path), "ShakeMap dataset mount")
            expected[f"{target}/shakemap/data/{dataset}"] = (str(path), False)
    if not isinstance(mounts, list) or len(mounts) != len(expected):
        return False
    for item in mounts:
        if not isinstance(item, dict) or item.get("Type") != "bind":
            return False
        destination = item.get("Destination")
        if not isinstance(destination, str) or destination not in expected:
            return False
        source, writable = expected.pop(destination)
        if item.get("Source") != source or item.get("RW") is not writable:
            return False
    return True


def _containers(deployment):
    names = _docker(deployment, "container", "ls", "--all", "--filter",
                    "name=^/(pyfinder-docker|shakemap-docker)$", "--format", "{{.Names}}").splitlines()
    if len(names) != len(set(names)) or set(names) - TARGETS.keys():
        raise deployment.DeploymentError("Ambiguous Docker container inventory. Check Docker access.")
    containers = {}
    for name in names:
        tag = TARGETS[name]
        container = deployment.inspect("container", name)
        config = container.get("Config")
        identifier = container.get("Id")
        image_id = container.get("Image")
        if not (
            container.get("Name") == "/" + name
            and isinstance(identifier, str) and re.fullmatch("[0-9a-f]{64}", identifier)
            and isinstance(image_id, str) and re.fullmatch("sha256:[0-9a-f]{64}", image_id)
            and isinstance(config, dict) and config.get("Image") == tag
            and _mounts_match(deployment, name, container.get("Mounts"))
        ):
            raise deployment.DeploymentError(
                f"Cannot verify {name} belongs to this checkout. Check its image and runtime mounts. "
                "For older mounts see docs/installation-and-operations.md#upgrade-both-container-mounts."
            )
        image = deployment.inspect("image", image_id)
        if (image.get("Id") != image_id or not _project_image(tag, image)
                or any(config.get(key) != image["Config"].get(key) for key in ("Entrypoint", "User"))
                or (config.get("Cmd") or []) != (image["Config"].get("Cmd") or [])):
            raise deployment.DeploymentError(f"Cannot verify the image or startup command for {name}.")
        containers[name] = container
    return containers


def _tagged_image(deployment, tag):
    # Inspection failure cannot distinguish an absent tag from a failed daemon.
    listed = _docker(deployment, "image", "ls", "--quiet", "--no-trunc", tag).splitlines()
    if not listed:
        return None
    image = deployment.inspect("image", tag)
    if listed != [image.get("Id")] or not re.fullmatch("sha256:[0-9a-f]{64}", listed[0]):
        raise deployment.DeploymentError(f"Ambiguous or changing image ID for {tag}. Check Docker.")
    return image


def check_ownership(deployment):
    """Reject collisions before a build changes daemon-wide tags. Allow cold builds."""
    containers = _containers(deployment)
    for tag in TARGETS.values():
        image = _tagged_image(deployment, tag)
        if image is not None and not _project_image(tag, image):
            raise deployment.DeploymentError(f"Unrecognized image at {tag}. Check for a Docker name conflict.")
    return containers


def _present(path, *, directory=False):
    """Missing state is allowed on first installation. Redirected or unreadable state is not."""
    if path.resolve() != path:
        raise ValueError
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    return True


def _caller_idle(directory):
    path = directory / "scheduled_queries.sqlite3"
    # Immutable reads avoid creating SQLite locks or journals, but can miss WAL
    # records. Never inspect a snapshot if a writer's sidecars are present.
    if any(_present(Path(str(path) + suffix)) for suffix in ("-wal", "-shm", "-journal")):
        return False
    if not _present(path):
        return True
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        rows = db.execute("SELECT status, julianday(next_query_time) > julianday('now') FROM event_tracker")
        for status, future in rows:
            if status not in ("completed", "failed", "incomplete") and not (status == "pending" and future):
                return False
        # Delivery and ShakeMap ledgers are optional. Their work can outlive
        # scheduler rows, even after an explicit scheduler reset.
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "alert_deliveries" in tables:
            for state, in db.execute("SELECT state FROM alert_deliveries"):
                if state not in ("SENT", "SUPPRESSED", "FAILED", "BLOCKED"):
                    return False
        if "shakemap_scheduled_attempts" in tables:
            if db.execute("SELECT 1 FROM shakemap_scheduled_attempts WHERE finalized IS NOT 1 LIMIT 1").fetchone():
                return False
        if "shakemap_evidence_holds" in tables:
            if db.execute("SELECT 1 FROM shakemap_evidence_holds LIMIT 1").fetchone():
                return False
        if "shakemap_submissions" in tables:
            rows = db.execute("SELECT submission_state, observation_json, last_error FROM shakemap_submissions")
            for state, observation, error in rows:
                if state == "REJECTED":
                    continue
                if state != "ACCEPTED" or error is not None or observation is None:
                    return False
                if json.loads(observation)["details"]["status"] not in ("SUCCESS", "FAILED"):
                    return False
    return True


def _service_idle(service):
    readiness = service / "readiness.json"
    if _present(readiness):
        record = json.loads(readiness.read_text(encoding="utf-8"))
        if (type(record["schema_version"]) is not int or record["schema_version"] != 1
                or record["state"] not in ("ready", "not_ready")):
            return False
    seen = set()
    for tree in ("queue", "events"):
        directory = service / tree
        if not _present(directory, directory=True):
            continue
        for entry in directory.iterdir():
            if tree == "queue" and entry.name == ".next-sequence":
                if not _present(entry):
                    return False
                token = entry.read_text(encoding="ascii").strip()
                if not token.isdigit() or int(token) < 1:
                    return False
                continue
            path = entry / "status.json"
            if not _present(path):
                return False
            record = json.loads(path.read_text(encoding="utf-8"))
            sequence = record["internal_sequence"]
            if (type(record["schema_version"]) is not int or record["schema_version"] != 1
                    or type(sequence) is not int or sequence < 1 or sequence in seen
                    or not isinstance(record["event_id"], str) or not record["event_id"]
                    or record["status"] not in ("SUCCESS", "FAILED")):
                return False
            seen.add(sequence)
            expected = f"{sequence:020d}" if tree == "queue" else record["event_id"]
            if entry.name != expected:
                return False
            # A status word alone is insufficient after interrupted record writes.
            for key in ("submitted_at", "started_at", "completed_at"):
                stamp = record["timestamps"][key]
                if not isinstance(stamp, str) or not stamp.endswith("Z"):
                    return False
                datetime.fromisoformat(stamp)
            if record["status"] == "FAILED":
                if not isinstance(record["failure"], dict):
                    return False
            elif record["failure"] is not None:
                return False
    return True


def _require_idle(deployment):
    root = deployment.service_runtime()
    state = root / "pyfinder/state"
    playbacks = state / "playbacks"
    try:
        callers = [state]
        if _present(playbacks, directory=True):
            callers.extend(playbacks.iterdir())
        if not all(_caller_idle(path) for path in callers):
            raise deployment.DeploymentError(
                "Review PyFinder work, pending deliveries or SQLite sidecars before cleanup."
            )
        # A crash can leave an owner even after its scheduler row was finalized.
        # PyFinder retains a zero-length lock file on normal release.
        locks = root / "shakemap/data/inputs/.pyfinder-locks"
        if _present(locks, directory=True):
            for marker in locks.iterdir():
                if not _present(marker) or marker.stat().st_size:
                    raise deployment.DeploymentError("Review retained PyFinder calculation claims before cleanup.")
        if not _service_idle(root / "shakemap/.service"):
            raise deployment.DeploymentError("Resolve unfinished or unknown ShakeMap work before cleanup.")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        raise deployment.DeploymentError(
            "Cannot verify saved work is idle. Check PyFinder databases and ShakeMap service records."
        ) from error


def _single_reference(tag, image):
    # Docker can remove digest references along with the last named tag.
    prefix = tag.split(":")[0] + "@sha256:"
    digests = image.get("RepoDigests") or []
    return (image.get("RepoTags") == [tag] and isinstance(digests, list)
            and all(isinstance(ref, str) and ref.startswith(prefix) for ref in digests))


def _snapshot(deployment):
    containers = {}
    for name, item in _containers(deployment).items():
        state = item.get("State")
        if (not isinstance(state, dict) or state.get("Status") not in ("created", "exited")
                or any(state.get(key) is not False for key in ("Running", "Restarting", "Paused", "Dead"))):
            raise deployment.DeploymentError(f"Drain work and stop {name} before cleanup. Check make status.")
        changes = _docker(deployment, "container", "diff", item["Id"]).splitlines()
        containers[name] = (item["Id"], item["Image"], state, sorted(changes))
    images = {}
    for name, tag in TARGETS.items():
        image = _tagged_image(deployment, tag)
        if image is None:
            continue
        image_id = image["Id"]
        # Removing an ID can also remove other tags. Leave shared images intact.
        users = _docker(deployment, "container", "ls", "--all", "--filter",
                        "ancestor=" + image_id, "--format", "{{.Names}}").splitlines()
        owned = name in containers and image_id == containers[name][1]
        exclusive = _single_reference(tag, image) and users == ([name] if owned else [])
        images[tag] = (image_id, exclusive)
    return containers, images


def clean(deployment):
    """Preview offline removals. Require human review and recheck before each change."""
    show = deployment.progress
    show("CLEAN PREVIEW   pyfinder-docker, shakemap-docker, pyfinder:dev, shakemap-docker:latest")
    containers, images = _snapshot(deployment)
    remove = []
    for name, tag in TARGETS.items():
        if name in containers:
            identifier, image_id, _, changes = containers[name]
            show(f"  REMOVE {name}  {identifier}\n"
                 f"    {len(changes)} writable-layer changes. Review docker diff {identifier}")
        else:
            show(f"  ABSENT {name}")
        if tag not in images:
            show(f"  ABSENT {tag}")
        elif name in containers and images[tag] == (containers[name][1], True):
            show(f"  REMOVE {tag}  {image_id}")
            remove.append(tag)
        else:
            show(f"  KEEP {tag}  {images[tag][0]} (shared or no matching container)")
    if not containers:
        show("Nothing verified for removal.")
        return
    _require_idle(deployment)
    show("Container-only files and Docker logs will be lost. Save them first.\n"
         "Keep all other Docker and deployment operations paused. Mounted files and settings stay in place.")
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        show("Preview only. Run make clean in a terminal to confirm.")
        return
    show("To delete only items marked REMOVE, type the phrase below.")
    show("Any other response cancels.")
    show(CONFIRM)
    try:
        answer = input()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer != CONFIRM:
        show("Cancelled. Nothing removed.")
        return

    # Recompute both inventories, including resources absent at preview time.
    # Docker has no atomic multi-resource delete. Stop on the first discrepancy
    # and never retry by name, force a removal, delete volumes or prune parents.
    for resource, keys, expected in (("container", list(containers), containers), ("image", remove, images)):
        for key in keys:
            if _snapshot(deployment) != (containers, images):
                raise deployment.DeploymentError("Docker state changed. Check make status and review a new preview.")
            _require_idle(deployment)
            identifier = expected[key][0]
            if resource == "image":
                image = deployment.inspect("image", identifier)
                if image.get("Id") != identifier or not _single_reference(key, image):
                    raise deployment.DeploymentError(f"References to {key} changed. Review a new preview.")
                _docker(deployment, "image", "rm", "--no-prune", identifier)
            else:
                _docker(deployment, "container", "rm", identifier)
            del expected[key]
            show(f"Removed {key}  {identifier}")
