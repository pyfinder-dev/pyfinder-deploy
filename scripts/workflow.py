"""Guided lifecycle for the two components. Individual component commands remain available."""

import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

import check_deployment
import cleanup
import deployment as d
import verify_caller_boundary as probe


CALLER = "pyfinder-docker"
SERVICE = "shakemap-docker"
MISSING_SERVICE = (
    "PyFinder exists but ShakeMap is missing or stopped.\n"
    "If finalization succeeded and the image and settings are unchanged,\n"
    "restore ShakeMap first.\n"
    "make start COMPONENT=shakemap\n"
    "Then run make start. Otherwise follow the recovery guide.\n"
    "docs/installation-and-operations.md#retry-an-installation"
)


def confirm(word, message):
    d.progress(message)
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise d.DeploymentError("Open an interactive terminal to review and confirm this operation.")
    d.progress(f"Type {word} to continue. Any other response cancels.")
    if input() != word:
        raise d.DeploymentError("Cancelled.")


def prepare_settings(config):
    if config.is_symlink():
        raise d.DeploymentError("The guided installer needs a regular deployment.env in this checkout.")
    defaults = {}
    if not config.exists():
        defaults = {"PYFINDER_REPOSITORY": str((d.ROOT.parent / "pyfinder").resolve()),
                    "SHAKEMAP_REPOSITORY": str((d.ROOT.parent / "shakemap-docker").resolve()),
                    "PYFINDER_SHAKEMAP_URL": os.environ.get("SHAKEMAP_URL") or d.SERVICE_URL}
        if any(any(c in value for c in "$`;|&<>\r\n\0") for value in defaults.values()):
            raise d.DeploymentError("Use literal repository paths and an HTTP(S) URL without shell syntax.")
        problems = d.settings_problems(d.read_settings(d.ROOT / "deployment.env.example") | defaults)
        if problems:
            raise d.DeploymentError(f"{problems[0][0]}: {problems[0][1]}")
    d.setup(config, defaults=defaults)
    settings = d.load_settings(config)
    if not settings["PYFINDER_SHAKEMAP_URL"]:
        raise d.DeploymentError("Set PYFINDER_SHAKEMAP_URL in deployment.env before installation.")
    for key, filename in (("PYFINDER_REPOSITORY", "scripts/pyfinder"),
                          ("SHAKEMAP_REPOSITORY", "scripts/build-shakemap-docker.sh")):
        root = Path(settings[key])
        if not (root / filename).is_file() or not (root / "Dockerfile").is_file():
            raise d.DeploymentError(f"Inspect {key}. The expected checkout is incomplete.")
    return settings


def install_tools(settings):
    root = d.component_root(settings, "shakemap")
    package = importlib.util.find_spec("shakemap_service")
    if (package and package.origin and Path(package.origin).resolve().parent.parent == root
            and Path(sys.prefix, "bin", "shake-in-docker").is_file()):
        return
    d.progress("Installing the ShakeMap host tools in the workspace environment...")
    d.run([sys.executable, "-m", "pip", "install", "-e", str(root)], cwd=d.ROOT)


def verify_new_caller(settings, evidence=None):
    # These probes share one canonical container name. Keep them sequential.
    # Override activation only in the child environment, never in the saved file.
    disabled = settings | {"PYFINDER_SHAKEMAP_ENABLED": "false"}
    image, _ = probe.image_context()
    d.progress("Checking the PyFinder image offline...")
    d.helper(disabled, "pyfinder", "verify-pyfinder-image.sh")
    report = probe.report_path(evidence)
    result = probe.verify(disabled, report)
    if result.get("image_id") != image:
        raise d.DeploymentError("The PyFinder image changed during verification. Repeat the checks.")
    d.progress(f"[OK] PyFinder reached ShakeMap and shared the input files. Report in\n  {report}")
    return image


def queue_summary(item):
    return item["status"], item.get("counts"), item.get("overdue_pending")


def review(config, *, new_caller):
    """Interpret real diagnostics for this phase without swallowing a failed check."""
    report = check_deployment.build_report(d, config, for_display=True)
    problems = []
    queue = None
    for warning in report["warnings"]:
        d.progress(f"[WARNING] {warning}")
    for item in report["findings"]:
        key = item["check"]
        if item["component"] == "pyfinder":
            if key == "container" and item["status"] == "blocked":
                # The independently inspected caller must be absent or stopped.
                continue
            if key == "source_settings" and new_caller and report["prestart"]:
                continue
            if key == "email_policy":
                if item["status"] == "unverified":
                    d.progress("[WARNING] Pending email may be sent. Delivery has not been tested.")
                    continue
                if item["status"] == "usable":
                    d.progress("[OK] Email is off.")
            if key == "queue":
                queue = queue_summary(item)
                d.progress(f"Queue: {item['reason']}")
                if "counts" in item:
                    d.progress("  " + ", ".join(f"{k}={v}" for k, v in sorted(item["counts"].items())))
                    if item["counts"].get("processing"):
                        d.progress("[WARNING] Review 'processing' jobs. Startup marks abandoned jobs as failed.")
                    if item["overdue_pending"]:
                        d.progress(f"[WARNING] {item['overdue_pending']} overdue tasks will resume.")
                        continue
        if key == "routing_configuration" and item.get("configuration") != "global":
            continue
        if item["status"] != "usable":
            problems.append(f"{item['component']} {key}: {item['reason']}")
    profiles = report["configurations"]
    if queue is None:
        problems.append("Scheduler queue could not be checked.")
    if profiles.get("global", {}).get("status") != "usable":
        problems.append("Global ShakeMap profile could not be verified.")
    pending = [name for name, profile in profiles.items()
               if name != "global" and profile["status"] != "usable"]
    if pending:
        d.progress("[WARNING] Profiles needing review: " + ", ".join(pending))
        d.progress("  PyFinder still tries matching profiles. Global recovery is not guaranteed.")
    if problems:
        raise d.DeploymentError("\n".join(problems) + "\nRun make check for details before going live.")
    d.progress("[OK] Deployment checks complete. PyFinder is still offline.")
    return queue


def grid_inventory(settings):
    """Use ShakeMap's own paths and presence checks without reading grid contents."""
    root = d.component_root(settings, "shakemap")
    try:
        output = d.run([str(root / "scripts/manage-shakemap-data.sh"), "inspect",
                        "--runtime", str(d.service_runtime())], cwd=root, capture=True, timeout=30)
        assets = json.loads(output)["assets"]
        return {option: assets[name] for option, name in (
            ("VS30_SOURCE", "global_vs30"), ("TOPO_SOURCE", "global_topography")
        )}
    except d.DeploymentError as error:
        raise d.DeploymentError(
            "Cannot inspect the grids. Check access with make data DATA_ACTION=inspect."
        ) from error
    except (KeyError, TypeError, ValueError) as error:
        raise d.DeploymentError("Cannot read grid inventory. Check the ShakeMap checkout version.") from error


def preview_grids(assets):
    """Show the Stage 2 choices before building anything. Checksums run during provisioning."""
    d.progress("\nShakeMap global grids")
    blocked = []
    downloads = []
    try:
        for option, asset in assets.items():
            path = Path(asset["path"])
            source = os.environ.get(option)
            if asset["present"]:
                action = "check and reuse existing file"
                if source:
                    action += f" (takes priority over {option})"
            elif source:
                action = f"copy from {source}"
                try:
                    if not Path(source).is_file() or not os.access(source, os.R_OK):
                        blocked.append(f"Check {option}. No readable file at {source}.")
                except OSError as error:
                    blocked.append(f"Cannot inspect {option} at {source}. {error}")
            else:
                action = "download from USGS"
                downloads.append(f'{option}="/path/to/{path.name}"')
            d.progress(f"  {path.name} ({asset['expected_size'] / 1_000_000:.0f} MB)  {action}")
            if asset["staged"]:
                d.progress("    A replacement is waiting. Stage 3 will check it and use it in place of this grid.")
    except (KeyError, TypeError, ValueError) as error:
        raise d.DeploymentError("Cannot read grid inventory. Check the ShakeMap checkout version.") from error
    if blocked:
        raise d.DeploymentError("\n".join(blocked))
    if downloads:
        d.progress("  Already have a file marked for download? Cancel and repeat your command with\n  "
                   + " ".join(downloads))
    d.progress("  Builds and the separate California test package may still need internet access.")


def install(config):
    d.progress(d.stage_header(1))
    containers = d.check_ownership()
    if CALLER in containers:
        if SERVICE not in containers or (containers[CALLER]["State"]["Running"]
                                         and not containers[SERVICE]["State"]["Running"]):
            raise d.DeploymentError(MISSING_SERVICE)
        raise d.DeploymentError("PyFinder already exists. Use make start to resume or see the upgrade guide.")
    d.option("NO_CACHE")
    try:
        d.run(["docker", "buildx", "version"], cwd=d.ROOT, capture=True, timeout=15)
    except d.DeploymentError as error:
        raise d.DeploymentError(
            "Could not confirm Docker Buildx. Run this command to see the error.\n"
            "docker buildx version\n"
            "See docs/installation-and-operations.md#check-buildx."
        ) from error
    settings = prepare_settings(config)
    d.progress("[OK] Docker Buildx and both source checkouts are available.")
    d.progress("\n" + d.stage_header(2))
    d.progress(f"PyFinder source    {settings['PYFINDER_REPOSITORY']}\n"
               f"ShakeMap source    {settings['SHAKEMAP_REPOSITORY']}\n"
               f"Python environment {sys.prefix}\n"
               f"Settings           {config}\n"
               f"Shared data        {d.service_runtime()}\n"
               f"ShakeMap address   {settings['PYFINDER_SHAKEMAP_URL']}")
    if SERVICE in containers:
        # Safe retry after a failed caller check: never re-finalize a running service.
        if not containers[SERVICE]["State"]["Running"]:
            d.progress("If finalization succeeded and settings are unchanged, use make start.\n"
                       "Otherwise see docs/installation-and-operations.md#retry-an-installation.")
        d.require_shakemap(settings)
        d.progress("Using the existing ready ShakeMap service. Skipping builds and data preparation.")
        if os.environ.get("VS30_SOURCE") or os.environ.get("TOPO_SOURCE"):
            d.progress("[WARNING] Supplied grids were not imported. See docs/data-preparation.md for replacements.")
    else:
        def check_installation():
            if d.check_ownership() or d.load_settings(config) != settings:
                raise d.DeploymentError("Containers or settings changed. Review before continuing.")

        reviewed = grid_inventory(settings)
        preview_grids(reviewed)
        confirm("INSTALL", f"Build both images and publish ShakeMap on 127.0.0.1:{settings['SHAKEMAP_PORT']}?\n"
                "This installs missing host tools, prepares the grids above and runs the global test.\n"
                "An earlier test may be archived. PyFinder stays offline.\n"
                "Cancelling keeps deployment.env and the folders for later use.")
        check_installation()
        d.progress(d.stage_header(3))
        d.progress("[1/3] Build the PyFinder and ShakeMap images.")
        install_tools(settings)
        for component in ("pyfinder", "shakemap"):
            d.build_image(settings, component, fresh=True)
        check_installation()
        if grid_inventory(settings) != reviewed:
            raise d.DeploymentError("Grid choices changed during the build. Repeat make install to review them.")
        d.progress("[2/3] Prepare the two ShakeMap grids and check both files.")
        d.prepare_data(settings, "provision")
        check_installation()
        # Provisioning fills missing active files. It never stages replacements.
        for option, asset in grid_inventory(settings).items():
            if not asset["present"] or asset["staged"] != reviewed[option]["staged"]:
                raise d.DeploymentError("Grid availability or staging changed. Review the grids before finalizing.")
        d.progress("[3/3] Run the global test and start ShakeMap.")
        d.finalize_service(settings)
    d.progress(d.stage_header(4))
    verify_new_caller(settings, os.environ.get("EVIDENCE"))
    review(config, new_caller=True)
    d.next_step("When ready to review the queue and enable live processing, run", "make start")


def enable_caller(config):
    """After approval change only the exact disabled line, preserving comments and line endings."""
    info = config.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
        raise d.DeploymentError("Update the enabled setting manually in the original regular settings file.")
    original = config.read_bytes()
    old = b"PYFINDER_SHAKEMAP_ENABLED=false"
    lines = original.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == old]
    if len(matches) != 1:
        raise d.DeploymentError("Review PYFINDER_SHAKEMAP_ENABLED in deployment.env.")
    index = matches[0]
    lines[index] = lines[index].replace(old, b"PYFINDER_SHAKEMAP_ENABLED=true")
    with tempfile.NamedTemporaryFile(dir=config.parent, delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.writelines(lines)
            stream.flush()
            os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode) & 0o777)
            if config.lstat().st_ino != info.st_ino or config.read_bytes() != original:
                raise d.DeploymentError("Settings changed. Repeat the review.")
            os.replace(path, config)
        finally:
            path.unlink(missing_ok=True)


def listener_position(log):
    if log.resolve() != log:
        raise d.DeploymentError("Inspect the listener log path before starting PyFinder.")
    try:
        info = log.stat()
    except FileNotFoundError:
        return None, 0
    if not stat.S_ISREG(info.st_mode):
        raise d.DeploymentError("Inspect the listener log path before starting PyFinder.")
    return info.st_ino, info.st_size


def wait_for_listener(log, before, timeout=45):
    """Read only this startup's messages. An old successful connection proves nothing."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        inode, size = listener_position(log)
        if inode is not None:
            offset = before[1] if inode == before[0] and size >= before[1] else 0
            connected = False
            with log.open("rb") as stream:
                stream.seek(offset)
                for line in stream:
                    if b"WebSocket connection established" in line:
                        connected = True
                    elif any(x in line for x in (b"WebSocket closed", b"Connection error", b"Retrying connection")):
                        connected = False
            if connected:
                d.progress("[OK] EMSC listener connected.")
                return
        time.sleep(1)
    raise d.DeploymentError("Could not confirm a new EMSC connection. Check docker logs pyfinder-docker "
                            f"for startup errors before checking {log}.")


def start(config):
    settings = d.load_settings(config)
    containers = d.check_ownership()
    caller = containers.get(CALLER)
    if caller and caller["State"]["Running"]:
        d.progress("PyFinder is already running. Checking the current deployment.")
        if SERVICE not in containers or not containers[SERVICE]["State"]["Running"]:
            d.progress(f"[WARNING] {MISSING_SERVICE}")
        with d.startup_notice():
            d.preflight(settings)
        return
    if SERVICE not in containers:
        raise d.DeploymentError(MISSING_SERVICE if caller else "Both containers are absent. Run make install.")
    if not containers[SERVICE]["State"]["Running"]:
        d.helper(settings, "shakemap", "start-shakemap-docker.sh", d.service_arguments(settings))
    d.require_shakemap(settings)
    d.progress(d.stage_header(4))
    # A previous shell's successful install is not evidence about today's tags.
    image = verify_new_caller(settings) if caller is None else caller["Image"]
    reviewed_queue = review(config, new_caller=caller is None)
    disabled = settings["PYFINDER_SHAKEMAP_ENABLED"] == "false"
    if disabled:
        d.progress("Approval sets PYFINDER_SHAKEMAP_ENABLED=true in deployment.env.")
    confirm("START", "Start live processing? Scheduled work can resume.")
    current = d.check_ownership()
    if (d.load_settings(config) != settings or d.inspect("image", "pyfinder:dev")["Id"] != image
            or current.get(CALLER, {}).get("Id") != (caller or {}).get("Id")
            or current.get(CALLER, {}).get("State", {}).get("Running")
            or current.get(SERVICE, {}).get("Id") != containers[SERVICE]["Id"]
            or current[SERVICE]["State"]["Running"] is not True):
        raise d.DeploymentError("The deployment changed during review. Check make status and retry.")
    # A stopped or unhealthy service must not leave a newly enabled caller setting.
    d.require_shakemap(settings)
    database = d.PYFINDER_RUNTIME / "pyfinder/state/scheduled_queries.sqlite3"
    if queue_summary(check_deployment.backlog(database, caller_running=False)) != reviewed_queue:
        raise d.DeploymentError("Scheduled work changed during review. Run make start to review it again.")
    log = d.PYFINDER_RUNTIME / "pyfinder/logs/continuous/seismiclistener.log"
    before = listener_position(log)
    with d.startup_notice():
        if disabled:
            enable_caller(config)
            settings = d.load_settings(config)
        d.progress(d.stage_header(5))
        d.start_caller(settings, guided=True)
        wait_for_listener(log, before)
        d.preflight(settings, show_log_hint=False)


def stop(config, timeout=300):
    containers = d.check_ownership()
    service = containers.get(SERVICE)
    caller = containers.get(CALLER)
    if caller and caller["State"]["Running"]:
        if caller.get("ExecIDs"):
            raise d.DeploymentError("Wait for playback or other PyFinder commands to finish before stopping.")
        d.progress("Stopping PyFinder and waiting for its workers...\n"
                   "  If email is enabled, pending messages may be sent. PyFinder can mark\n"
                   "  a run interrupted even if ShakeMap finishes it later.")
        d.run(["docker", "stop", "--time", "-1", caller["Id"]], cwd=d.ROOT)
        d.progress("[OK] PyFinder stopped.")
    if service and service["State"]["Running"]:
        d.progress("Waiting for ShakeMap to finish accepted jobs...")
        try:
            url, _ = d.require_shakemap(d.load_settings(config), for_stop=True)
        except d.DeploymentError as error:
            raise d.DeploymentError(f"ShakeMap was left running. {error}") from error
        deadline = time.monotonic() + timeout
        while True:
            try:
                queue = d.get_json(url + "/queue")
            except d.DeploymentError as error:
                raise d.DeploymentError("Could not read the queue. ShakeMap was left running.") from error
            capacity = queue.get("capacity") if isinstance(queue, dict) else None
            if not isinstance(capacity, dict) or any(type(capacity.get(k)) is not int or capacity[k] < 0
                                                    for k in ("queued", "running")):
                raise d.DeploymentError("Unknown queue state. ShakeMap was left running.")
            if capacity["queued"] == capacity["running"] == 0:
                break
            if time.monotonic() >= deadline:
                raise d.DeploymentError("Jobs remain. ShakeMap was left running. Retry make stop later.")
            time.sleep(2)
        current = d.check_ownership()
        if (current.get(CALLER, {}).get("State", {}).get("Running")
                or current.get(SERVICE, {}).get("Id") != service["Id"]):
            raise d.DeploymentError("Container state changed. Check make status before stopping ShakeMap.")
        d.run(["docker", "stop", "--time", "65", service["Id"]], cwd=d.ROOT)
    d.progress("[OK] Both services are stopped or absent. Containers and files were retained.")


def main():
    parser = d.DeploymentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "up", "down", "clean"))
    action = parser.parse_args().action
    if sys.prefix == sys.base_prefix or sys.version_info < (3, 11):
        parser.error("Use the workspace .venv with Python 3.11 or newer.")
    try:
        if action == "clean":
            d.pin_docker_context()
            cleanup.clean(d)
        else:
            {"install": install, "up": start, "down": stop}[action](d.ROOT / "deployment.env")
    except (KeyboardInterrupt, EOFError):
        d.failure("Interrupted. Check make status before retrying.")
        return 1
    except d.DeploymentError as exc:
        d.failure(exc)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        d.failure(f"{type(exc).__name__}. Inspect permissions, Docker access and the last step before retrying.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
