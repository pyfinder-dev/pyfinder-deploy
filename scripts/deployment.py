"""Manage the PyFinder and ShakeMap deployment from the host."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
PYFINDER_RUNTIME = ROOT / "runtime"
INPUT_TARGET = "/home/sysop/runtime/shakemap/data/inputs"
INPUT_KEY = "PYFINDER_SHAKEMAP_INPUT_DIRECTORY"
CONFIGURED_APPLICATION_KEYS = (
    "PYFINDER_SHAKEMAP_ENABLED",
    "PYFINDER_SHAKEMAP_URL",
    "PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS",
    "PYFINDER_SHAKEMAP_OVERWRITE",
)
# Both containers mount this checkout's runtime/. PyFinder still needs the
# input path inside that mount, but operators never have to supply either path.
APPLICATION_KEYS = (*CONFIGURED_APPLICATION_KEYS, INPUT_KEY)
OPTIONAL_KEYS = {"PYFINDER_ALERT_CONFIG"}
KEYS = set(CONFIGURED_APPLICATION_KEYS) | {
    "PYFINDER_REPOSITORY", "SHAKEMAP_REPOSITORY",
    "SHAKEMAP_PORT", "SHAKEMAP_MAX_CONCURRENT",
}


class DeploymentError(Exception):
    """An actionable operator error whose message contains no setting values."""


def progress(message):
    """Keep operator steps visible without mixing them into command data."""
    print(f"deployment: {message}", file=sys.stderr, flush=True)


def absolute_directory(value, name, *, required=True):
    if not value and not required:
        return None

    path = Path(value)
    try:
        if not value or not path.is_absolute() or path.resolve() != path:
            raise DeploymentError(f"{name}: use an absolute resolved directory path")
        if not path.is_dir():
            raise DeploymentError(f"{name}: directory does not exist; inspect the intended host path")
    except OSError as error:
        raise DeploymentError(
            f"{name}: cannot inspect directory {path} ({type(error).__name__}); "
            "check read/search permissions on this directory and its parents before retrying"
        ) from error

    return path


def read_settings(path, *, warning_handler=None):
    """Read literal values without interpreting shell quotes or substitutions."""
    try:
        contents = path.read_text(encoding="utf-8")
    except UnicodeError as exc:
        raise DeploymentError(
            f"Configuration {path} is not valid UTF-8 text; "
            "save the literal settings file as UTF-8 before retrying"
        ) from exc
    except OSError as exc:
        raise DeploymentError(
            f"Cannot read configuration {path} ({type(exc).__name__}); "
            "run make setup for a new installation, or check this file's path and read permissions"
        ) from exc

    # Console helpers emit safe messages directly; the read-only checker
    # collects them for both its JSON and human reports instead.
    warn = warning_handler or (
        lambda message: print("warning: " + message, file=sys.stderr)
    )
    if "PYFINDER_SHAKEMAP_CONFIGURATION" in os.environ:
        warn(
            "Environment PYFINDER_SHAKEMAP_CONFIGURATION is obsolete and ignored; "
            "unset it and use PyFinder regional-configurations"
        )

    settings = {}
    # Existing installations may still have these lines. Never silently switch
    # an operator who specified a different path to another data directory.
    old_paths = {"SHAKEMAP_RUNTIME_ROOT": PYFINDER_RUNTIME, INPUT_KEY: Path(INPUT_TARGET)}
    warned_saved_selector = False
    for number, line in enumerate(contents.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator and key == "PYFINDER_SHAKEMAP_CONFIGURATION":
            if not warned_saved_selector:
                warn(
                    "Saved PYFINDER_SHAKEMAP_CONFIGURATION is obsolete and ignored; "
                    "remove it from deployment.env and use PyFinder regional-configurations"
                )
                warned_saved_selector = True
            continue

        if separator and key in old_paths:
            if value and Path(value) != old_paths[key]:
                raise DeploymentError(
                    f"Line {number} sets {key} to a different path. "
                    "Check where your data is stored before removing this line. "
                    "Deployment is blocked until the paths agree."
                )
            warn(f"You can remove line {number} ({key}). This path is set automatically.")
            continue

        if not separator or key not in KEYS | OPTIONAL_KEYS or key in settings:
            raise DeploymentError(
                f"Configuration line {number}: unknown, duplicate, or malformed setting"
            )

        if (
            any(character in value for character in "$`;|&<>\x00\r\n")
            or value != value.strip()
        ):
            raise DeploymentError(
                f"Configuration line {number}: use a literal value without "
                "shell syntax or edge whitespace"
            )

        settings[key] = value

    return settings


def settings_problems(settings):
    """Collect independent setting errors without exposing supplied values.

    Mutating helpers still reject the first problem through load_settings.
    The read-only check uses the same rules to explain incomplete setup at once.
    """
    problems = []
    for key in sorted(KEYS - settings.keys()):
        problems.append((key, "required setting is missing"))

    for key in ("PYFINDER_REPOSITORY", "SHAKEMAP_REPOSITORY"):
        if key not in settings:
            continue
        try:
            absolute_directory(settings[key], key)
        except DeploymentError as error:
            problems.append((key, str(error)))

    alert_path = settings.get("PYFINDER_ALERT_CONFIG")
    if alert_path:
        path = Path(alert_path)
        caller_root = Path("/home/sysop/runtime/pyfinder")
        if not path.is_absolute() or ".." in path.parts or path == caller_root or not path.is_relative_to(caller_root):
            problems.append(("PYFINDER_ALERT_CONFIG", "use a file inside /home/sysop/runtime/pyfinder or empty to disable"))
        else:
            host_path = PYFINDER_RUNTIME / path.relative_to("/home/sysop/runtime")
            if host_path.resolve() != host_path or not host_path.is_file():
                problems.append(("PYFINDER_ALERT_CONFIG", "mapped file is missing or uses symlinks; place the existing separate email configuration in caller runtime"))

    for key in ("PYFINDER_SHAKEMAP_ENABLED", "PYFINDER_SHAKEMAP_OVERWRITE"):
        if key in settings and settings[key] not in {"true", "false"}:
            problems.append((key, "use exactly true or false"))
    for key in ("SHAKEMAP_PORT", "SHAKEMAP_MAX_CONCURRENT"):
        value = settings.get(key)
        if value is None:
            continue
        if not value.isascii() or not value.isdigit() or int(value) < 1:
            problems.append((key, "use a positive integer"))
        elif key == "SHAKEMAP_PORT" and int(value) > 65535:
            problems.append((key, "use an integer from 1 through 65535"))

    key = "PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS"
    if key in settings:
        try:
            timeout = float(settings[key])
        except ValueError:
            timeout = math.nan
        if not math.isfinite(timeout) or timeout <= 0:
            problems.append((key, "use a positive finite number"))

    # URLs are checked even when integration is disabled. Their contents never
    # enter diagnostics because malformed values may contain credentials.
    url = settings.get("PYFINDER_SHAKEMAP_URL", "")
    if url:
        try:
            parsed = urlsplit(url)
            valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                     and parsed.username is None and parsed.password is None
                     and not parsed.query and not parsed.fragment
                     and parsed.port != 0 and "\\" not in url
                     and not any(character.isspace() or ord(character) < 32
                                 or ord(character) == 127 for character in url))
        except ValueError:
            valid = False
        if not valid:
            problems.append(("PYFINDER_SHAKEMAP_URL", "use an absolute HTTP(S) URL without credentials, query, or fragment"))
    return problems


def load_settings(path):
    """Require complete, valid settings before an operational action."""
    settings = read_settings(path)
    problems = settings_problems(settings)
    if problems:
        key, reason = problems[0]
        raise DeploymentError(f"{key}: {reason}")
    service_runtime()
    return settings


def component_root(settings, component):
    return Path(settings[f"{component.upper()}_REPOSITORY"])


def service_runtime():
    """Require the shared host directory created by make setup, without following aliases."""
    return absolute_directory(str(PYFINDER_RUNTIME), "pyfinder-deploy/runtime")


def service_arguments(settings):
    return ["--runtime-root", str(service_runtime()),
            "--port", settings["SHAKEMAP_PORT"],
            "--max-concurrent", settings["SHAKEMAP_MAX_CONCURRENT"]]


def environment(settings):
    # Configuration is complete and authoritative. An unrelated shell variable
    # must not quietly enable integration or replace a reviewed endpoint.
    result = os.environ.copy()
    # The warning belongs to settings consumption. Never pass the ignored
    # value into a component process or a newly created caller container.
    result.pop("PYFINDER_SHAKEMAP_CONFIGURATION", None)
    result.pop("SHAKEMAP_RUNTIME_ROOT", None)
    result[INPUT_KEY] = INPUT_TARGET
    for key in CONFIGURED_APPLICATION_KEYS:
        result[key] = settings[key]
    result.pop("PYFINDER_SHAKEMAP_INPUT_HOST_DIRECTORY", None)
    result.pop("PYFINDER_ALERT_CONFIG", None)
    if "PYFINDER_ALERT_CONFIG" in settings:
        result["PYFINDER_ALERT_CONFIG"] = settings["PYFINDER_ALERT_CONFIG"]
    return result


def run(command, *, cwd, env=None, capture=False):
    # Only the executable and working directory are safe diagnostic context.
    # Arguments, captured stderr and environment values may contain secrets.
    executable = str(command[0])
    try:
        result = subprocess.run(command, cwd=cwd, env=env, text=True,
                                capture_output=capture, check=False)
    except OSError as exc:
        raise DeploymentError(
            f"Cannot execute {executable} from {cwd} ({type(exc).__name__}); "
            "check that this directory and executable exist and are accessible, "
            "and install the documented host prerequisites"
        ) from exc
    if result.returncode:
        raise DeploymentError(
            f"{executable} failed with exit status {result.returncode}; "
            "inspect its preceding diagnostics (captured inspection output is kept private)"
        )
    return result.stdout if capture else None


def helper(settings, component, filename, arguments=(), *, capture=False):
    root = component_root(settings, component)
    script = root / "scripts" / filename
    progress(f"Delegating to {component} helper: {script}")
    result = run([str(script), *arguments], cwd=root,
                 env=environment(settings), capture=capture)
    progress(f"{component} helper completed: {filename}")
    return result


def setup(destination=None):
    """Create only missing caller-owned directories and local configuration."""
    paths = [PYFINDER_RUNTIME, PYFINDER_RUNTIME / "pyfinder"]
    paths += [PYFINDER_RUNTIME / "pyfinder" / name
              for name in ("state", "logs", "runs", "playbacks")]
    destination = destination if destination is not None else ROOT / "deployment.env"
    operation = "inspect configuration parent"
    selected_path = destination
    try:
        for path in paths:
            operation = "inspect runtime directory"
            selected_path = path
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                raise DeploymentError(
                    f"Required runtime directory {path} is a symlink or non-directory; "
                    "inspect its intended location before retrying setup"
                )

        operation = "inspect configuration parent"
        selected_path = destination.parent
        if not destination.parent.is_dir():
            raise DeploymentError(
                f"Configuration parent directory {destination.parent} does not exist; "
                "create the intended directory explicitly before retrying setup"
            )
        operation = "create configuration"
        selected_path = destination
        try:
            with destination.open("x", encoding="utf-8") as stream:
                os.chmod(destination, 0o600)
                operation = "read configuration template"
                selected_path = ROOT / "deployment.env.example"
                template = selected_path.read_text(encoding="utf-8")
                operation = "write configuration"
                selected_path = destination
                stream.write(template)
            created = True
        except FileExistsError:
            created = False

        for path in paths:
            operation = "create runtime directory"
            selected_path = path
            path.mkdir(exist_ok=True)
    except OSError as exc:
        raise DeploymentError(
            f"Cannot {operation}: {selected_path} ({type(exc).__name__}); "
            "check permissions and available storage, then retry setup. "
            "Existing files were preserved; inspect any partially created setup files"
        ) from exc

    print(f"PyFinder and ShakeMap use the shared folder {PYFINDER_RUNTIME}.")
    if created:
        print(f"Created {destination} from deployment.env.example.")
        print("Enter the two repository paths and the ShakeMap URL in this file.")
        print("Leave PYFINDER_SHAKEMAP_ENABLED=false until the live startup step in README.md.")
        return

    print(f"Setup left {destination} unchanged.")
    print("When you run git pull, changes to deployment.env.example stay in the template.")
    # Setup preserves local edits even when a setting needs attention. Use
    # the same parser as the deployment commands to identify obsolete lines.
    try:
        read_settings(destination, warning_handler=print)
    except DeploymentError as error:
        print(f"Review your settings before deployment. {error}")


def get_json(url):
    try:
        with urlopen(url, timeout=5) as response:
            return json.load(response)
    except (OSError, ValueError, HTTPError, URLError) as exc:
        raise DeploymentError("ShakeMap read-only HTTP check failed; inspect the service address and health") from exc


def inspect(resource, name):
    output = run(["docker", resource, "inspect", name], cwd=ROOT, capture=True)
    try:
        records = json.loads(output)
        if len(records) != 1 or not isinstance(records[0], dict):
            raise ValueError
        return records[0]
    except (ValueError, TypeError, IndexError) as exc:
        raise DeploymentError("Docker inspection returned an unexpected response") from exc


def container_problems(settings, component, image, container):
    """Share canonical deployment wiring checks between verify and check."""
    problems = []
    if container.get("Image") != image.get("Id"):
        problems.append("stale image; deliberate container replacement is required")
    runtime = PYFINDER_RUNTIME
    expected = {(str(runtime), "/home/sysop/runtime", True)}
    if component == "shakemap":
        expected |= {(str(runtime / "shakemap/data" / name),
                      f"/home/sysop/runtime/shakemap/data/{name}", False)
                     for name in ("global", "regional", "test")}
    mounts = {(item.get("Source"), item.get("Destination"), item.get("RW"))
              for item in container.get("Mounts", []) if item.get("Type") == "bind"}
    if mounts != expected or len(container.get("Mounts", [])) != len(expected):
        problems.append("runtime mounts do not match reviewed settings")
    if component == "pyfinder":
        actual = dict(item.split("=", 1) for item in container.get("Config", {}).get("Env", []) if "=" in item)
        expected_env = environment(settings)
        for key in (*APPLICATION_KEYS, *OPTIONAL_KEYS):
            if actual.get(key) != expected_env.get(key):
                problems.append(f"{key} differs")
    return problems


def preflight(settings):
    """Inspect wiring only; do not run native verification or start processes."""
    runtime = service_runtime()
    absolute_directory(str(runtime / "shakemap/data/inputs"), "Shared ShakeMap inputs")
    for name in ("state", "logs", "runs", "playbacks"):
        absolute_directory(str(PYFINDER_RUNTIME / "pyfinder" / name), "PyFinder runtime")

    host_url = f"http://127.0.0.1:{settings['SHAKEMAP_PORT']}"
    health = get_json(host_url + "/healthz")
    configurations = get_json(host_url + "/configurations")
    if not isinstance(health, dict) or health.get("ready") is not True:
        raise DeploymentError("ShakeMap does not report ready; inspect component status and finalization")
    if not isinstance(configurations, dict) or not isinstance(configurations.get("configurations"), list):
        raise DeploymentError("ShakeMap configuration inventory is unavailable; no fallback is applied")

    for component, image_name, container_name in (
        ("shakemap", "shakemap-docker:latest", "shakemap-docker"),
        ("pyfinder", "pyfinder:dev", "pyfinder-docker"),
    ):
        image = inspect("image", image_name)
        container = inspect("container", container_name)

        # Matching mounts and image bytes do not establish a running caller.
        # Strict verification observes both owners and never starts either one.
        if container.get("State", {}).get("Running") is not True:
            raise DeploymentError(
                f"{container_name}: canonical container is not running; no container was changed"
            )

        problems = container_problems(settings, component, image, container)
        if problems:
            raise DeploymentError(f"{container_name}: {problems[0]}; no container was changed")
        print(f"{container_name}: inspected image identity and runtime mounts.")

    print(
        "Host preflight passed. This checks running containers and settings. "
        "It does not test PyFinder connectivity, write access, installed modules or calculations."
    )



def reset_scheduler():
    """Clear only scheduled rows after proving the canonical caller is stopped."""
    names = run(
        ["docker", "container", "ls", "--all", "--filter",
         "name=^/pyfinder-docker$", "--format", "{{.Names}}"],
        cwd=ROOT,
        capture=True,
    ).splitlines()
    if names:
        if names != ["pyfinder-docker"]:
            raise DeploymentError("Caller inventory is ambiguous; scheduler state was preserved")
        state = inspect("container", "pyfinder-docker").get("State")
        if (
            not isinstance(state, dict)
            or state.get("Running") is not False
            or state.get("Restarting") is not False
            or state.get("Status") not in {"created", "exited", "dead"}
        ):
            raise DeploymentError(
                "Canonical caller must be stopped before reset; scheduler state was preserved"
            )

    database = PYFINDER_RUNTIME / "pyfinder/state/scheduled_queries.sqlite3"
    if database.resolve() != database:
        raise DeploymentError("Scheduler database path uses a symlink; state was preserved")

    # SQLite owns its journals. Check only this database and its real sidecars;
    # never remove a whole state directory or unlink files to reset the queue.
    present = []
    for path in [database, *(Path(str(database) + suffix)
                             for suffix in ("-wal", "-shm", "-journal"))]:
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        except OSError as error:
            raise DeploymentError("Scheduler path cannot be inspected; state was preserved") from error
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise DeploymentError(
                "Scheduler database or sidecar is redirected or not a regular private file; state was preserved"
            )
        present.append(path)
    if database not in present:
        if present:
            raise DeploymentError("Scheduler sidecars exist without their database; state was preserved")
        print("No scheduler database exists; nothing was reset.")
        return

    # The same file also holds alert deliveries and ShakeMap evidence. A single
    # table deletion preserves those records and lets SQLite handle valid WAL
    # state atomically. A busy writer or unfamiliar schema is a refusal, not a
    # reason to recreate the database.
    connection = None
    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=0)
        connection.execute("BEGIN IMMEDIATE")
        table = connection.execute(
            "SELECT type FROM sqlite_master WHERE name='event_tracker'"
        ).fetchone()
        columns = connection.execute("PRAGMA table_info(event_tracker)").fetchall()
        primary_key = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
        triggers = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='event_tracker'"
        ).fetchall()
        if (
            table != ("table",)
            or primary_key != ["event_id", "service", "current_delay_time"]
            or not {"status", "next_query_time"}.issubset({row[1] for row in columns})
            or triggers
        ):
            raise DeploymentError("Scheduler schema is unfamiliar; state was preserved")
        count = connection.execute("SELECT COUNT(*) FROM event_tracker").fetchone()[0]
        connection.execute("DELETE FROM event_tracker")
        connection.commit()
    except sqlite3.Error as error:
        raise DeploymentError(
            "Scheduler database is busy or unreadable; reset was not committed"
        ) from error
    finally:
        if connection is not None:
            connection.close()

    print(f"Reset {count} local scheduled rows; other database records and runtime files were preserved.")
    print("Already accepted ShakeMap jobs may finish and be observed; pending mail remains. Neither was cancelled.")


def dispatch(args):
    if args.action == "reset":
        if args.component is not None:
            raise DeploymentError("reset clears only PyFinder scheduled rows; omit --component")
        if args.config != ROOT / "deployment.env":
            raise DeploymentError("reset uses this checkout's scheduler database; omit --config")
        reset_scheduler()
        return
    if args.action == "check":
        # Import only the small diagnostic helper. Scientific application
        # startup, log handlers and database owners are never constructed here.
        from check_deployment import check
        return check(sys.modules[__name__], args.config, json_output=args.json)
    if args.action == "setup":
        setup(args.config)
        # Keep setup guidance ahead of the completion message in captured logs.
        sys.stdout.flush()
        return
    progress(f"Reading configuration: {args.config}")
    settings = load_settings(args.config)
    component = args.component
    if args.action in {"build", "data", "finalize", "start", "stop"} and component is None:
        raise DeploymentError("Select --component pyfinder or shakemap explicitly")

    if args.action == "build":
        if component == "shakemap":
            helper(settings, component, "build-shakemap-docker.sh")
        else:
            root = component_root(settings, component)
            progress(f"Building pyfinder:dev from {root} using the Docker build cache")
            run(["docker", "build", "--platform", "linux/amd64", "--tag", "pyfinder:dev", str(root)], cwd=root)
        if component == "shakemap":
            progress(
                "For a new installation, run make data COMPONENT=shakemap DATA_ACTION=provision "
                "or import local grids as shown in docs/data-preparation.md."
            )
        else:
            progress(
                "For a new installation, build ShakeMap with make build COMPONENT=shakemap. "
                "For a PyFinder upgrade, follow docs/installation-and-operations.md."
            )
    elif args.action == "data":
        if component != "shakemap" or args.data_action is None:
            raise DeploymentError("Data operations require --component shakemap and an explicit --data-action")
        helper(settings, component, "manage-shakemap-data.sh",
               [args.data_action, "--runtime", str(service_runtime())])
        if args.data_action in {"provision", "validate"}:
            progress(
                "Both global grids passed validation. Once the ShakeMap image is built, "
                "run make finalize COMPONENT=shakemap to start and test ShakeMap."
            )
        elif args.data_action == "stage":
            progress(
                "Active grids are unchanged. Finalization will replace them with staged copies. "
                "Review the replacements first. See docs/data-preparation.md."
            )
        else:
            progress(
                "Use make data COMPONENT=shakemap DATA_ACTION=provision to download missing grids "
                "or follow docs/data-preparation.md to import local copies. "
                "Use make data COMPONENT=shakemap DATA_ACTION=validate to check manually placed grids."
            )
    elif args.action == "finalize":
        if component != "shakemap":
            raise DeploymentError("Finalization belongs to ShakeMap; use --component shakemap")
        # A failed Docker query does not establish that the image is missing.
        # Leave image identity and release verification to the ShakeMap helper.
        try:
            image = run(["docker", "image", "ls", "--quiet", "shakemap-docker:latest"],
                        cwd=ROOT, capture=True)
        except DeploymentError as error:
            raise DeploymentError(
                "Could not list Docker images. Check Docker access with docker info."
            ) from error
        if not image.strip():
            raise DeploymentError(
                "Docker has no local shakemap-docker:latest image. "
                "Run make build COMPONENT=shakemap, then retry make finalize COMPONENT=shakemap."
            )
        helper(settings, component, "finalize-shakemap.sh", service_arguments(settings))
        progress(
            "ShakeMap is running. For a new installation, keep PYFINDER_SHAKEMAP_ENABLED=false "
            "and run make verify-image before creating the PyFinder container."
        )
    elif args.action == "start":
        if component == "shakemap":
            helper(settings, component, "start-shakemap-docker.sh", service_arguments(settings))
            progress("Before resuming PyFinder, run make check while PyFinder is stopped.")
        else:
            if settings["PYFINDER_SHAKEMAP_ENABLED"] != "true" or not settings["PYFINDER_SHAKEMAP_URL"]:
                raise DeploymentError(
                    "Set PYFINDER_SHAKEMAP_URL and complete the checks in README.md "
                    "before you enable live processing with PYFINDER_SHAKEMAP_ENABLED=true."
                )
            absolute_directory(str(service_runtime() / "shakemap/data/inputs"), "Shared ShakeMap inputs")
            # The common parent bind already exposes these inputs to the caller.
            # Its component helper retains ownership of image/env compatibility
            # and lifecycle; do not require an invented second mount interface.
            helper(settings, component, "pyfinder", ["continuous"])
            progress("Once both containers are running, run make verify.")
    elif args.action == "stop":
        if component == "pyfinder":
            helper(settings, component, "pyfinder", ["stop"])
        else:
            helper(settings, component, "stop-shakemap-docker.sh")
    elif args.action == "status":
        run(["docker", "container", "ls", "--all", "--filter", "name=^/(pyfinder-docker|shakemap-docker)$",
             "--format", "{{.Names}}\t{{.Status}}\t{{.Image}}"], cwd=ROOT)
        print("Use make check for diagnostics or make verify to check both running containers.")
    elif args.action == "verify":
        if not args.live:
            preflight(settings)
        elif component == "shakemap":
            helper(settings, component, "verify-shakemap-deployment.sh", service_arguments(settings))
        elif component == "pyfinder":
            helper(settings, component, "verify-pyfinder-image.sh")
            progress(
                "With ShakeMap running, keep integration disabled and the PyFinder container absent. "
                "Use a new report folder name each time.\n"
                'make verify-caller EVIDENCE="$(cd .. && pwd -P)/probe-001"'
            )
        else:
            raise DeploymentError("Explicit --live verification requires --component pyfinder or shakemap")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Use make check for read-only diagnostics and make verify to check both running containers. "
            "verify --live --component pyfinder (make verify-image) uses an offline temporary container. "
            "verify --live --component shakemap (make verify-native) runs a calculation, replaces "
            "previous test results and can stop the service on failure."
        ),
    )
    parser.add_argument("action", choices=("setup", "build", "data", "finalize", "start", "stop", "status", "check", "verify", "reset"))
    parser.add_argument("--config", type=Path, default=ROOT / "deployment.env")
    parser.add_argument("--component", choices=("pyfinder", "shakemap"))
    parser.add_argument(
        "--data-action", choices=("inspect", "validate", "provision", "stage"),
        help="Use provision to download missing grids and check both files. Use inspect to list "
             "files, validate to check existing grids or stage to prepare replacements "
             "for the next finalization. See docs/data-preparation.md for local imports.",
    )
    parser.add_argument("--live", action="store_true",
                        help="Run the selected component verifier with the side effects described below")
    parser.add_argument("--json", action="store_true",
                        help="Print the full structured check report instead of concise operator text")
    args = parser.parse_args()
    if args.json and args.action != "check":
        parser.error("--json belongs to check only")
    if args.live and args.action != "verify":
        parser.error("--live belongs to verify only")
    if args.data_action and args.action != "data":
        parser.error("--data-action belongs to data only")
    if sys.prefix == sys.base_prefix:
        parser.error(
            f"Activate the existing environment: source {ROOT.parent / '.venv/bin/activate'}; "
            "do not use system Python"
        )
    # The accumulated check owns its human and JSON reports. In particular, a
    # machine-readable check must not acquire extra banners on either stream.
    announce = args.action != "check"
    label = args.action + (f" ({args.component})" if args.component else "")
    if announce:
        progress(f"Starting {label}")
    try:
        result = dispatch(args)
    except DeploymentError as exc:
        progress(f"{label} failed: {exc}")
        return 1
    if announce:
        progress(f"Completed {label}")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
