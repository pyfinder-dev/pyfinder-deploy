"""Manage the PyFinder and ShakeMap deployment from the host."""

from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import textwrap
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
PYFINDER_RUNTIME = ROOT / "runtime"
CONTAINER_RUNTIME = "/runtime"
LEGACY_RUNTIME = "/home/sysop/runtime"
INPUT_TARGET = f"{CONTAINER_RUNTIME}/shakemap/data/inputs"
INPUT_KEY = "PYFINDER_SHAKEMAP_INPUT_DIRECTORY"
NETWORK = "pyfinder-shakemap"
SERVICE_URL = "http://shakemap-docker:9010"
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
STEPS = {
    1: "Prepare the workspace",
    2: "Configure the connection",
    3: "Build the images, prepare the grids and start ShakeMap",
    4: "Check before going live",
    5: "Start and verify PyFinder",
}


class DeploymentError(Exception):
    """An actionable operator error whose message contains no setting values."""


def stage_header(step):
    """Locate a command in the guide without implying earlier steps passed."""
    rule = "=" * 64
    label = f"STEP {step} OF {len(STEPS)}"
    heading = "  PYFINDER DEPLOYMENT".ljust(len(rule) - len(label)) + label
    return "\n".join((rule, heading, "  " + STEPS[step], rule))


def progress(message):
    """Keep operator steps visible without mixing them into command data."""
    print(message, file=sys.stderr, flush=True)


def next_step(*lines):
    """Keep commands on their own lines so they can be copied verbatim."""
    progress("\nNEXT STEP")
    for line in lines:
        progress(f"  {line}" if line else "")


def failure(message):
    """Wrap diagnostics without breaking long identifiers and paths."""
    for index, line in enumerate(str(message).splitlines()):
        progress(textwrap.fill(
            line, width=80, initial_indent="  " if index else "[ERROR] ",
            subsequent_indent="  ", break_long_words=False, break_on_hyphens=False,
        ))


@contextmanager
def startup_notice(*, default_config=True):
    """A failed check or interrupted launch does not undo activation."""
    try:
        yield
    except (Exception, KeyboardInterrupt):
        progress("[WARNING] PyFinder may already be live.")
        if default_config:
            progress("  Check make status and deployment.env. To halt processing, run make stop.")
        else:
            progress("  Use the status and stop scripts with the same --config.")
        raise


def absolute_directory(value, name):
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


def require_launcher_runtime(repository=None):
    """Match the sibling directory derived from PyFinder's physical launcher."""
    # A fresh setup may have no repository settings yet. Even then, the
    # launcher always selects a sibling checkout named pyfinder-deploy.
    workspace = PYFINDER_RUNTIME.parent.parent
    if repository:
        try:
            launcher = (Path(repository) / "scripts/pyfinder").resolve()
        except (OSError, RuntimeError) as error:
            raise DeploymentError("Cannot resolve the launcher in PYFINDER_REPOSITORY") from error
        workspace = launcher.parent.parent.parent
    if workspace / "pyfinder-deploy/runtime" != PYFINDER_RUNTIME:
        raise DeploymentError(
            "The PyFinder launcher would use a different runtime. "
            "Keep pyfinder-deploy beside the PyFinder checkout and use its resolved path."
        )


def read_settings(path, *, warning_handler=None, for_stop=False):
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
            "check this file's path and read permissions. For a first installation see README.md"
        ) from exc

    # Console helpers emit safe messages directly; the read-only checker
    # collects them for both its JSON and human reports instead.
    warn = warning_handler or (
        lambda message: progress(textwrap.fill("[WARNING] " + message, width=80, subsequent_indent="  "))
    )
    if "PYFINDER_SHAKEMAP_CONFIGURATION" in os.environ:
        warn(
            "Environment PYFINDER_SHAKEMAP_CONFIGURATION is obsolete and ignored; "
            "unset it and use PyFinder regional-configurations"
        )

    settings = {}
    # Existing installations may still have these lines. Never silently switch
    # an operator who specified a different path to another data directory.
    input_paths = {Path(INPUT_TARGET), Path(LEGACY_RUNTIME) / "shakemap/data/inputs"}
    warned_saved_selector = False
    for number, line in enumerate(contents.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator and key == "PYFINDER_SHAKEMAP_CONFIGURATION":
            if not warned_saved_selector:
                warn(
                    "Saved PYFINDER_SHAKEMAP_CONFIGURATION is obsolete and ignored. "
                    "Remove it from the selected settings file."
                )
                warned_saved_selector = True
            continue

        if separator and key in {"SHAKEMAP_RUNTIME_ROOT", INPUT_KEY}:
            if for_stop:
                continue
            matches = Path(value) in input_paths if key == INPUT_KEY else Path(value) == PYFINDER_RUNTIME
            if value and not matches:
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

        # Translate only the old caller subtree. The resulting file must
        # pass the same containment and existence checks as a new setting.
        if key == "PYFINDER_ALERT_CONFIG" and value.startswith(f"{LEGACY_RUNTIME}/pyfinder/"):
            value = CONTAINER_RUNTIME + value.removeprefix(LEGACY_RUNTIME)
            warn(f"Line {number} uses the old email path. Update its prefix to {CONTAINER_RUNTIME}/pyfinder/.")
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
            if key == "PYFINDER_REPOSITORY":
                require_launcher_runtime(settings[key])
        except DeploymentError as error:
            problems.append((key, str(error)))

    alert_path = settings.get("PYFINDER_ALERT_CONFIG")
    if alert_path:
        path = Path(alert_path)
        caller_root = Path(CONTAINER_RUNTIME) / "pyfinder"
        if not path.is_absolute() or ".." in path.parts or path == caller_root or not path.is_relative_to(caller_root):
            problems.append(("PYFINDER_ALERT_CONFIG", f"use a file inside {caller_root} or empty to disable"))
        else:
            host_path = PYFINDER_RUNTIME / path.relative_to(CONTAINER_RUNTIME)
            try:
                valid = host_path.resolve() == host_path and host_path.is_file()
            except (OSError, RuntimeError):
                valid = False
            if not valid:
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
        # Directory diagnostics already identify the setting for standalone use.
        raise DeploymentError(f"{key}: " + reason.removeprefix(f"{key}: "))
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
    result["SHAKEMAP_SHARED_RUNTIME_ROOT"] = str(PYFINDER_RUNTIME)
    result[INPUT_KEY] = INPUT_TARGET
    for key in CONFIGURED_APPLICATION_KEYS:
        result[key] = settings[key]
    result.pop("PYFINDER_SHAKEMAP_INPUT_HOST_DIRECTORY", None)
    result.pop("PYFINDER_ALERT_CONFIG", None)
    if "PYFINDER_ALERT_CONFIG" in settings:
        result["PYFINDER_ALERT_CONFIG"] = settings["PYFINDER_ALERT_CONFIG"]
    return result


def run(command, *, cwd, env=None, capture=False, timeout=None):
    # Only the executable and working directory are safe diagnostic context.
    # Arguments, captured stderr and environment values may contain secrets.
    executable = str(command[0])
    try:
        if capture or timeout is not None:
            result = subprocess.run(command, cwd=cwd, env=env, text=True,
                                    capture_output=capture, check=False, timeout=timeout)
        else:
            # Ctrl+C reaches the whole terminal group. Let the helper finish its
            # own cleanup trap. subprocess.run would kill it on interruption.
            result = subprocess.Popen(command, cwd=cwd, env=env, text=True)
            try:
                result.wait()
            except KeyboardInterrupt:
                result.wait()
                raise
    except subprocess.TimeoutExpired as exc:
        raise DeploymentError(f"{executable} timed out. Check Docker access and retry.") from exc
    except OSError as exc:
        raise DeploymentError(
            f"Cannot execute {executable} from {cwd} ({type(exc).__name__}); "
            "check that this directory and executable exist and are accessible, "
            "and install the documented host prerequisites"
        ) from exc
    if result.returncode:
        if capture:
            detail = "Captured diagnostics are private."
            if executable == "docker":
                detail = "Check Docker access and the requested image or container."
        else:
            detail = "Check the diagnostics above before retrying."
        raise DeploymentError(f"{executable} exited with status {result.returncode}. {detail}")
    return result.stdout if capture else None


def helper(settings, component, filename, arguments=(), *, apply_settings=True):
    root = component_root(settings, component)
    script = root / "scripts" / filename
    return run([str(script), *arguments], cwd=root,
               env=environment(settings) if apply_settings else None)


def setup(destination=None, *, defaults=None):
    """Create only missing caller-owned directories and local configuration."""
    require_launcher_runtime()
    paths = [PYFINDER_RUNTIME, PYFINDER_RUNTIME / "pyfinder"]
    paths += [PYFINDER_RUNTIME / "pyfinder" / name
              for name in ("state", "logs", "runs", "playbacks")]
    destination = destination if destination is not None else ROOT / "deployment.env"
    existing = None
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
                if defaults:
                    for key, value in defaults.items():
                        template = template.replace(f"{key}=\n", f"{key}={value}\n", 1)
                operation = "write configuration"
                selected_path = destination
                stream.write(template)
        except FileExistsError:
            # Check the launcher's host bind before creating even an empty
            # caller tree. Existing operator settings are never rewritten.
            existing = read_settings(destination)
            require_launcher_runtime(existing.get("PYFINDER_REPOSITORY"))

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

    if defaults is None:
        setup_guidance(destination, existing)


def setup_guidance(destination, existing):
    """Guide new installations without directing live ones through a rebuild."""
    default_config = destination == ROOT / "deployment.env"
    name = destination.name if default_config else str(destination)
    progress("[OK] Shared runtime/ and PyFinder folders are in place.")
    if existing is None:
        progress(f"[OK] Created {name} from deployment.env.example.")
    else:
        progress(f"[OK] Kept {name} unchanged.")
        progress("  Template updates do not replace your settings.")

    progress("\n" + stage_header(2))
    # An existing file may be the untouched template. Offer the same instructions
    # for empty fields without printing operator values or claiming validation.
    fields = ("PYFINDER_REPOSITORY", "SHAKEMAP_REPOSITORY", "PYFINDER_SHAKEMAP_URL")
    if existing is None or not all(existing.get(key) for key in fields):
        progress("Open deployment.env." if default_config else "Open the settings file above.")
        progress(
            "Use literal values without quotes. For the paths, paste the output\n"
            "of each command after the equals sign.\n"
            "\nPYFINDER_REPOSITORY\n"
            "  (cd ../pyfinder && pwd -P)\n"
            "SHAKEMAP_REPOSITORY\n"
            "  (cd ../shakemap-docker && pwd -P)\n"
            f"PYFINDER_SHAKEMAP_URL={SERVICE_URL}\n"
            "  SHAKEMAP_PORT changes only the port on the Docker host."
        )
    else:
        progress("Review the saved paths and ShakeMap URL if your setup has changed.")

    if not default_config:
        next_step("Use --config with this file for later scripts.",
                  "Make targets read deployment.env.")
    elif existing and existing.get("PYFINDER_SHAKEMAP_ENABLED") == "true":
        next_step("For upgrades or restarts, see docs/installation-and-operations.md.")
    else:
        next_step("Keep PYFINDER_SHAKEMAP_ENABLED=false and save deployment.env.",
                  "For a new installation, choose one method.",
                  "To let the installer run all three stages, use",
                  "make install",
                  "To run one stage at a time, start with",
                  "make build COMPONENT=pyfinder")
        if existing is not None:
            progress("  For upgrades, see docs/installation-and-operations.md.")


def get_json(url):
    try:
        with urlopen(url, timeout=5) as response:
            return json.load(response)
    except (OSError, ValueError, HTTPError, URLError) as exc:
        raise DeploymentError("ShakeMap read-only HTTP check failed; inspect the service address and health") from exc


def inspect(resource, name):
    output = run(["docker", resource, "inspect", name], cwd=ROOT, capture=True, timeout=30)
    try:
        records = json.loads(output)
        if len(records) != 1 or not isinstance(records[0], dict):
            raise ValueError
        return records[0]
    except (ValueError, TypeError, IndexError) as exc:
        raise DeploymentError("Docker inspection returned an unexpected response") from exc


def container_problems(settings, component, image, container, *, for_stop=False):
    """Share canonical deployment wiring checks between verify and check."""
    problems = []
    if not image.get("Id") or container.get("Image") != image["Id"]:
        problems.append("stale image; deliberate container replacement is required")
    runtime = PYFINDER_RUNTIME
    expected = {(str(runtime), CONTAINER_RUNTIME, True)}
    if component == "shakemap":
        expected |= {(str(runtime / "shakemap/data" / name),
                      f"{CONTAINER_RUNTIME}/shakemap/data/{name}", False)
                     for name in ("global", "regional", "test")}
    mounts = {(item.get("Source"), item.get("Destination"), item.get("RW"))
              for item in container.get("Mounts", []) if item.get("Type") == "bind"}
    if mounts != expected or len(container.get("Mounts", [])) != len(expected):
        message = "runtime mounts do not match reviewed settings"
        if any(target == LEGACY_RUNTIME for _, target, _ in mounts):
            message += ". Preserve existing files and follow docs/installation-and-operations.md#upgrade-both-container-mounts"
        problems.append(message)
    # The service advertises the host path to clients, even though it reads
    # the same files under /runtime. Reject missing or ambiguous settings.
    actual = container.get("Config", {}).get("Env") or []
    host = container.get("HostConfig") or {}
    network = container.get("NetworkSettings") or {}
    # Keep the old port rule available only to drain an existing deployment.
    # An exposed service must never pass a start or readiness check.
    legacy = for_stop and host.get("NetworkMode") in ("default", "bridge")
    needs_bridge = component == "shakemap" or settings["PYFINDER_SHAKEMAP_ENABLED"] == "true"
    if needs_bridge and not legacy and (host.get("NetworkMode") != NETWORK
                                        or set(network.get("Networks") or {}) != {NETWORK}):
        problems.append(f"expected only the {NETWORK} network. See docs/installation-and-operations.md#network-upgrade")
    if component == "shakemap":
        expected_env = {
            "RUNTIME_ROOT": CONTAINER_RUNTIME,
            "SHAKEMAP_SHARED_RUNTIME_ROOT": str(runtime),
            "SHAKEMAP_IMAGE_ID": image.get("Id"),
            "SHAKEMAP_MAX_CONCURRENT": settings["SHAKEMAP_MAX_CONCURRENT"],
        }
        # Match ShakeMap's fixed publish rule. For a running service, Docker
        # also reports the effective mapping for each listening address.
        port = settings["SHAKEMAP_PORT"]
        bindings = host.get("PortBindings")
        expected = [{"HostIp": "" if legacy else "127.0.0.1", "HostPort": port}]
        if bindings != {"9010/tcp": expected}:
            problems.append("unexpected ShakeMap port binding. See docs/installation-and-operations.md#network-upgrade")
        if container.get("State", {}).get("Running") is True:
            addresses = (network.get("Ports") or {}).get("9010/tcp")
            if legacy:
                valid = addresses and all(item.get("HostPort") == port and item.get("HostIp")
                                          in ("0.0.0.0", "::") for item in addresses)
            else:
                valid = addresses == expected
            if not valid:
                problems.append("unexpected published ShakeMap address or port")
    else:
        caller = environment(settings)
        expected_env = {key: caller.get(key) for key in (*APPLICATION_KEYS, *OPTIONAL_KEYS)}
        if settings["PYFINDER_SHAKEMAP_ENABLED"] == "true":
            expected_env["SHAKEMAP_SHARED_RUNTIME_ROOT"] = str(runtime)
    for key, value in expected_env.items():
        entries = [item for item in actual if item.startswith(key + "=")]
        required = [f"{key}={value}"] if value is not None else []
        if entries != required:
            problems.append(f"{key} differs")
    return problems


def require_container(settings, component, image_name, container_name, *, for_stop=False):
    """Check the actual owner even if another service answers the HTTP port."""
    image = inspect("image", image_name)
    container = inspect("container", container_name)
    if container.get("State", {}).get("Running") is not True:
        raise DeploymentError(f"{container_name}: canonical container is not running")
    problems = container_problems(settings, component, image, container, for_stop=for_stop)
    if problems:
        raise DeploymentError(f"{container_name}: {problems[0]}")
    return container


def service_configuration_problems(configuration, image_id, maximum):
    """Compare /config with known host facts without printing service data."""
    configuration = configuration if isinstance(configuration, dict) else {}
    problems = []
    if configuration.get("shared_service_root") != str(PYFINDER_RUNTIME / "shakemap"):
        problems.append("shared_service_root")
    identity = configuration.get("identity")
    deployment = identity.get("deployment") if isinstance(identity, dict) else None
    if image_id and (not isinstance(deployment, dict) or deployment.get("image_id") != image_id):
        problems.append("identity.deployment.image_id")
    running = configuration.get("maximum_running")
    if maximum is not None and (type(running) is not int or running != int(maximum)):
        problems.append("maximum_running")
    return problems


def require_shakemap_container(settings, *, for_stop=False):
    service = require_container(settings, "shakemap", "shakemap-docker:latest", "shakemap-docker",
                                for_stop=for_stop)
    if not for_stop:
        bridge = inspect("network", NETWORK)
        members = bridge.get("Containers") or {}
        if (bridge.get("Driver") != "bridge" or bridge.get("Internal") is not False
                or (bridge.get("Labels") or {}).get(NETWORK) != "true"
                or service.get("Id") not in members
                or any(item.get("Name") not in {"shakemap-docker", "pyfinder-docker"}
                       for item in members.values())):
            raise DeploymentError(f"Check the owner and connected containers of {NETWORK}.")
    return service["Image"]


def require_shakemap(settings, *, for_stop=False):
    """Check the service before either starting or verifying the live caller."""
    image_id = require_shakemap_container(settings, for_stop=for_stop)
    host_url = f"http://127.0.0.1:{settings['SHAKEMAP_PORT']}"
    health = get_json(host_url + "/healthz")
    if not isinstance(health, dict) or health.get("ready") is not True:
        raise DeploymentError("ShakeMap does not report ready; inspect component status and finalization")
    problems = service_configuration_problems(
        get_json(host_url + "/config"), image_id, settings["SHAKEMAP_MAX_CONCURRENT"]
    )
    if problems:
        raise DeploymentError(
            "ShakeMap /config differs from this deployment for " + ", ".join(problems)
            + ". Check the service port and running container before starting PyFinder."
        )
    return host_url, image_id


def check_running_caller(settings, image_id):
    """Use the installed client and the running container's own environment."""
    caller = require_container(settings, "pyfinder", "pyfinder:dev", "pyfinder-docker")
    if settings["PYFINDER_SHAKEMAP_ENABLED"] != "true":
        progress("  ShakeMap integration is disabled. Skipped the PyFinder connection check.")
        return
    program = """
import json, os
from pyfinder.services.shakemap_client import ShakeMapClient
client = ShakeMapClient(os.environ["PYFINDER_SHAKEMAP_URL"],
                        timeout=min(10, float(os.environ["PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS"])))
health, configuration = client.check_readiness(shared_runtime=os.environ["SHAKEMAP_SHARED_RUNTIME_ROOT"])
print(json.dumps(configuration))
"""
    try:
        # A custom URL needs three requests of up to 10 seconds each, plus exec overhead.
        reply = run(["docker", "exec", caller["Id"], "/opt/python-3.12/bin/python3.12", "-IB", "-c", program],
                    cwd=ROOT, capture=True, timeout=40)
        problems = service_configuration_problems(json.loads(reply), image_id, settings["SHAKEMAP_MAX_CONCURRENT"])
    except (DeploymentError, ValueError) as error:
        raise DeploymentError("Cannot confirm ShakeMap readiness from PyFinder. "
                              "Check the container network and PYFINDER_SHAKEMAP_URL.") from error
    if problems:
        raise DeploymentError("PyFinder reaches a different ShakeMap deployment. Check " + ", ".join(problems))
    progress("[OK] PyFinder can reach the expected ShakeMap service.")


def preflight(settings, *, show_log_hint=True):
    """Verify the running pair without submitting a calculation."""
    runtime = service_runtime()
    absolute_directory(str(runtime / "shakemap/data/inputs"), "Shared ShakeMap inputs")
    for name in ("state", "logs", "runs", "playbacks"):
        absolute_directory(str(PYFINDER_RUNTIME / "pyfinder" / name), "PyFinder runtime")

    host_url, image_id = require_shakemap(settings)
    configurations = get_json(host_url + "/configurations")
    if not isinstance(configurations, dict) or not isinstance(configurations.get("configurations"), list):
        raise DeploymentError("ShakeMap configuration inventory is unavailable; no fallback is applied")

    check_running_caller(settings, image_id)
    progress("[OK] Both containers are running. Images, mounts, network and settings match.")
    if show_log_hint:
        next_step(
            "Check the EMSC listener log for this run.",
            "tail -n 50 runtime/pyfinder/logs/continuous/seismiclistener.log",
            'Look for "WebSocket connection established" since startup.',
            "If a disconnect or error follows, wait for a new connection.",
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
        progress("[OK] No scheduler database exists. Nothing was reset.")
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

    progress(f"[OK] Deleted {count} scheduler rows. Other records and files were preserved.")
    progress("  Accepted ShakeMap jobs can still finish. Pending mail remains.")


def component_hint(action):
    if action == "data":
        return ("Use make data to prepare the ShakeMap grids.\n"
                "To list files without downloading, use make data DATA_ACTION=inspect\n"
                "or --component shakemap --data-action inspect with the script.")
    if action == "finalize":
        return "Finalization requires COMPONENT=shakemap (--component shakemap)."
    return ("With Make, use COMPONENT=pyfinder or COMPONENT=shakemap.\n"
            "With a script, use --component pyfinder or --component shakemap.")


def option(name):
    value = os.environ.get(name, "") or "0"
    if value not in {"0", "1"}:
        raise DeploymentError(f"Use {name}=1 to enable this option or omit it.")
    return value == "1"


def pin_docker_context():
    """Keep all steps on the daemon selected at the beginning of this command."""
    if not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT"):
        context = run(["docker", "context", "show"], cwd=ROOT, capture=True, timeout=15).strip()
        if not context or "\n" in context:
            raise DeploymentError("Cannot identify the active Docker context.")
        os.environ["DOCKER_CONTEXT"] = context


def check_ownership():
    import cleanup
    pin_docker_context()
    return cleanup.check_ownership(sys.modules[__name__])


def build_image(settings, component, *, fresh=False):
    # A fresh clone shares Docker tags with every other clone on this daemon.
    # Check before updating a tag, not just at the later finalization step.
    if check_ownership() and fresh:
        raise DeploymentError("A container appeared during installation. Check make status before continuing.")
    flags = ["--no-cache"] if option("NO_CACHE") else []
    if component == "shakemap":
        progress("Building and checking the ShakeMap image...")
        helper(settings, component, "build-shakemap-docker.sh", flags)
        progress("[OK] Built and checked shakemap-docker:latest.")
    else:
        root = component_root(settings, component)
        progress("Building the PyFinder image...")
        run(["docker", "build", *flags, "--platform", "linux/amd64",
             "--tag", "pyfinder:dev", str(root)], cwd=root)
        progress("[OK] Built pyfinder:dev.")


def prepare_data(settings, action):
    arguments = [action, "--runtime", str(service_runtime())]
    if action in {"provision", "stage"}:
        for name in ("VS30_SOURCE", "TOPO_SOURCE"):
            value = os.environ.get(name)
            if value:
                # The helper runs in the ShakeMap checkout, not the caller's cwd.
                arguments.extend(["--" + name.lower().replace("_", "-"), str(Path(value).absolute())])
    progress("Preparing the ShakeMap grids..." if action == "provision" else f"Global grids ({action})...")
    helper(settings, "shakemap", "manage-shakemap-data.sh", arguments)


def finalize_service(settings, *, default_config=True):
    # A failed Docker query does not establish that the image is missing.
    # Leave image identity and release verification to the ShakeMap helper.
    try:
        image = run(["docker", "image", "ls", "--quiet", "shakemap-docker:latest"],
                    cwd=ROOT, capture=True)
    except DeploymentError as error:
        raise DeploymentError(
            "Could not list Docker images. Check Docker access.\ndocker info"
        ) from error
    if not image.strip():
        first_install = (
            "make build COMPONENT=shakemap\n"
            "Put your grids in the folders listed in docs/data-preparation.md or download missing files with\n"
            "make data\n"
            "make finalize COMPONENT=shakemap"
            if default_config else
            "Use the build, data (--data-action provision) and finalize scripts "
            "with --component shakemap and the same --config."
        )
        raise DeploymentError(
            "Missing image tag shakemap-docker:latest. Finalization can replace a container.\n"
            "For an existing installation, follow the upgrade steps first.\n"
            "docs/installation-and-operations.md#upgrade-shakemap\n"
            f"First installation only\n{first_install}"
        )
    progress(f"Running the global test before starting ShakeMap on port {settings['SHAKEMAP_PORT']}...")
    helper(settings, "shakemap", "finalize-shakemap.sh", service_arguments(settings))
    progress("\n[OK] ShakeMap is running. The global test passed.")



def start_caller(settings, *, guided=False, default_config=True):
    if settings["PYFINDER_SHAKEMAP_ENABLED"] != "true" or not settings["PYFINDER_SHAKEMAP_URL"]:
        raise DeploymentError(
            "Set PYFINDER_SHAKEMAP_URL in the selected file. Complete the checks\n"
            "before enabling live processing with PYFINDER_SHAKEMAP_ENABLED=true.\n"
            "For deployment.env see README.md. For another file see\n"
            "scripts/README.md#alternate-settings."
        )
    absolute_directory(str(service_runtime() / "shakemap/data/inputs"), "Shared ShakeMap inputs")
    _, image_id = require_shakemap(settings)
    # The common parent bind already exposes these inputs to the caller.
    # Its component helper retains ownership of image/env compatibility
    # and lifecycle; do not require an invented second mount interface.
    progress("Starting PyFinder. Overdue work may resume.")
    if settings.get("PYFINDER_ALERT_CONFIG") != "":
        progress("  Pending email may be sent.")
    # Guided startup verifies the caller after the listener has connected.
    # The direct component command has no later verification step.
    with nullcontext() if guided else startup_notice(default_config=default_config):
        helper(settings, "pyfinder", "pyfinder", ["continuous"])
        if not guided:
            check_running_caller(settings, image_id)
        progress("\n[OK] The PyFinder start command succeeded.")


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
        progress(stage_header(1))
        setup(args.config)
        return

    default_config = args.config == ROOT / "deployment.env"

    def guide(*lines):
        # Make has no --config equivalent. A suggested command must not
        # silently switch repositories or ports after an alternate-file run.
        if default_config:
            next_step(*lines)
        else:
            next_step("Use the scripts in scripts/README.md with the same --config.",
                      "Make commands use deployment.env.")

    component = args.component
    if args.action in {"build", "data", "finalize", "start", "stop"} and component is None:
        raise DeploymentError(component_hint(args.action))

    # Recovery commands address existing container names. They must remain
    # available when moving a workspace or replacing stale runtime settings.
    if args.action == "status":
        run(["docker", "container", "ls", "--all", "--filter", "name=^/(pyfinder-docker|shakemap-docker)$",
             "--format", "{{.Names}}\t{{.Status}}\t{{.Image}}"], cwd=ROOT)
        guide("If both containers are running, check them and follow the log hint.",
              "make verify",
              "For a missing or stopped container, see",
              "docs/installation-and-operations.md#retry-an-installation.")
        return
    if args.action == "stop":
        settings = read_settings(args.config, for_stop=True)
        key = f"{component.upper()}_REPOSITORY"
        absolute_directory(settings.get(key, ""), key)
        progress(f"[WARNING] Stopping {component}-docker by name without checking its mounts.")
        if component == "pyfinder":
            progress("  PyFinder can mark unfinished work interrupted.\n"
                     "  If email is enabled, pending messages may be sent.")
            helper(settings, component, "pyfinder", ["stop"], apply_settings=False)
            progress("[OK] PyFinder is stopped.")
            next_step("Before stopping ShakeMap, let its queue drain.",
                      "See docs/installation-and-operations.md#stop-and-restart.")
        else:
            progress("  This command skips the ShakeMap queue check.")
            helper(settings, component, "stop-shakemap-docker.sh", apply_settings=False)
            progress("[OK] ShakeMap is not running.")
        return

    settings = load_settings(args.config)
    if args.action == "build":
        build_image(settings, component)
        if component == "shakemap":
            guide(
                "Put your two grids in the folders listed in docs/data-preparation.md.",
                "To check existing files and download any missing ones, run",
                "make data",
                "To copy files from another folder instead, use your own paths with",
                'make data VS30_SOURCE="/path/to/global_vs30.grd" TOPO_SOURCE="/path/to/topo_30sec.grd"',
            )
        else:
            guide(
                "For a first installation, build ShakeMap.",
                "make build COMPONENT=shakemap",
                "For a PyFinder upgrade, see docs/installation-and-operations.md.",
            )
    elif args.action == "data":
        if component != "shakemap" or args.data_action is None:
            raise DeploymentError(component_hint(args.action))
        prepare_data(settings, args.data_action)
        if args.data_action in {"provision", "validate"}:
            progress("\n[OK] Both global grids passed validation.")
            progress("  Stage 3 applies pending grid replacements before testing ShakeMap.")
            progress("  For an existing installation, let jobs finish, stop PyFinder and save")
            progress("  any files kept only in the container. See docs/installation-and-operations.md.")
            guide(
                f"First install only. After both builds, ShakeMap will use 127.0.0.1:{settings['SHAKEMAP_PORT']}.",
                "Run the global test and start ShakeMap.",
                "make finalize COMPONENT=shakemap",
            )
        elif args.data_action == "stage":
            progress("\n[OK] Staged replacement grids. Active grids are unchanged.")
            next_step(
                "Review the replacements first. See docs/data-preparation.md.",
                "Finalization activates staged grids. Let jobs finish first.",
            )
        else:
            progress("\n[OK] Inspected grid locations. Checksums were not tested.")
            guide(
                "To check existing grids, run",
                "make data DATA_ACTION=validate",
                "To download missing grids, run",
                "make data",
                "To import local copies, see docs/data-preparation.md.",
            )
    elif args.action == "finalize":
        if component != "shakemap":
            raise DeploymentError(component_hint(args.action))
        finalize_service(settings, default_config=default_config)
        guide(
            "For a new or replacement PyFinder container, check the image first.",
            "Keep PYFINDER_SHAKEMAP_ENABLED=false and the container name free.",
            "make verify-image",
            "",
            "To resume an unchanged PyFinder installation, check the queue first.",
            "make check",
        )
    elif args.action == "start":
        if component == "shakemap":
            progress(f"Starting ShakeMap on port {settings['SHAKEMAP_PORT']}...")
            helper(settings, component, "start-shakemap-docker.sh", service_arguments(settings))
            progress("\n[OK] ShakeMap is running and ready.")
            guide("If PyFinder is running, check both containers with make verify.",
                  "If PyFinder is offline, review the queue with make check.")
        else:
            start_caller(settings, default_config=default_config)
            guide("Check both running containers.", "make verify")
    elif args.action == "verify":
        if not args.live:
            progress("Checking both running containers. This check is read-only.")
            preflight(settings)
        elif component == "shakemap":
            progress("Running the ShakeMap global test. A failed test can stop the service.\n"
                     "  Run this check separately from installation and finalization.")
            helper(settings, component, "verify-shakemap-deployment.sh", service_arguments(settings))
            progress("\n[OK] ShakeMap passed the global test.")
        elif component == "pyfinder":
            progress("Checking the PyFinder image in a temporary offline container...")
            helper(settings, component, "verify-pyfinder-image.sh")
            progress("\n[OK] PyFinder image checks passed.")
            guide(
                "Keep ShakeMap running, PyFinder absent and integration disabled.",
                "A private temporary report will be created automatically.",
                "make verify-caller",
            )
        else:
            raise DeploymentError("Explicit --live verification requires --component pyfinder or shakemap")


class DeploymentParser(argparse.ArgumentParser):
    """Keep usage errors concise and preserve argparse's exit status."""

    def error(self, message):
        failure(message)
        self.exit(2)


class DeploymentSelector(argparse.Action):
    """Validate each choice, including empty Make values and repeated flags."""

    def __call__(self, parser, namespace, value, option_string=None):
        if self.dest == "component" and value not in {"pyfinder", "shakemap"}:
            parser.error(component_hint(namespace.action))
        if self.dest == "data_action" and value not in {"inspect", "validate", "provision", "stage"}:
            parser.error("Use DATA_ACTION with Make or --data-action with a script.\n"
                         "Choose inspect, validate, provision or stage.")
        setattr(namespace, self.dest, value)


def main():
    parser = DeploymentParser(
        description=__doc__,
        epilog=(
            "Use make check for read-only diagnostics and make verify to check both running containers. "
            "verify --live --component pyfinder (make verify-image) uses an offline temporary container. "
            "verify --live --component shakemap (make verify-native) archives the previous test "
            "and can stop the service on failure."
        ),
    )
    parser.add_argument("action", choices=("setup", "build", "data", "finalize", "start", "stop", "status", "check", "verify", "reset"))
    parser.add_argument("--config", type=Path, default=ROOT / "deployment.env")
    parser.add_argument("--component", action=DeploymentSelector, metavar="{pyfinder,shakemap}")
    parser.add_argument(
        "--data-action", action=DeploymentSelector, metavar="{inspect,validate,provision,stage}",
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
    try:
        # Each action owns its report. In particular, do not decorate JSON.
        return dispatch(args)
    except KeyboardInterrupt:
        print("Deployment command interrupted.", file=sys.stderr)
        return 130
    except DeploymentError as exc:
        failure(exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
