"""Check the connection from PyFinder to ShakeMap with an optional synthetic calculation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4

import deployment
import calculation_fixture


CONTAINER = "pyfinder-docker"
IMAGE = "pyfinder:dev"
LABEL = "io.pyfinder.verification"
OWNER = "caller-boundary"
BASE = "ghcr.io/sceylan/finder-base:gmt5"
PYTHON = "/opt/python-3.12/bin/python3.12"
MODULES = (
    "cli", "runtime", "start_monitoring", "findermanager", "pyfinderconfig",
    "services.scheduler", "services.database", "services.eventtracker",
    "services.shakemap_settings", "services.shakemap_client",
    "services.shakemap_inputs", "services.shakemap_workflow", "utils.shakemap",
)

# This is verification logic, sent on stdin. No application source or host
# environment is mounted into the image, so a missing installed module cannot
# accidentally be supplied by the development checkout.
CONTAINER_PROBE = r'''
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import tempfile
import sqlite3
from unittest.mock import patch


def installed_module_origins(package, names):
    """Require normal installed imports and report the code actually exercised."""
    assert "site-packages" in package.parts, "application not normally installed"
    origins = {}
    for name in names:
        module = importlib.import_module("pyfinder." + name)
        source = Path(module.__file__).resolve()
        assert source.is_relative_to(package), "module outside installed package"
        origins[name] = str(source)
    return origins


assert (os.geteuid(), os.getegid()) == (1000, 1000), "wrong runtime identity"
assert platform.python_version() == context["python_version"], "wrong Python version"
assert Path.cwd() == Path("/home/sysop"), "unexpected working directory"

# ParamWS logging is an import-time behavior. Keep that log in disposable
# container storage and forbid database/subprocess/SMTP use during all imports.
real_connect = sqlite3.connect

def guarded_connect(database, *arguments, **keywords):
    expected = context.get("calculation_workspace")
    if expected is None or keywords.get("uri"):
        raise AssertionError("database access forbidden")
    requested = Path(database)
    allowed = Path(expected) / "workflow.sqlite"
    if requested != allowed or requested.resolve() != allowed:
        raise AssertionError("database outside owned fixture workspace")
    return real_connect(database, *arguments, **keywords)

with tempfile.TemporaryDirectory(prefix="pyfinder-boundary-") as temporary:
    os.environ["PARAMWS_LOG_FILE"] = str(Path(temporary) / "paramws.log")
    with patch("sqlite3.connect", side_effect=guarded_connect), \
         patch("subprocess.Popen", side_effect=AssertionError("subprocess forbidden")), \
         patch("smtplib.SMTP", side_effect=AssertionError("SMTP forbidden")):
        import pyfinder
        from pyfinder import runtime
        assert runtime.SERVICE_ROOT == Path("/runtime/pyfinder"), "rebuild the stale PyFinder image"
        # The offline image check uses scratch storage. Confirm that UID 1000
        # can also use the actual caller folders before enabling live work.
        for name in ("", "logs", "state", "playbacks", "runs"):
            folder = runtime.SERVICE_ROOT / name
            if not folder.is_dir() or folder.resolve() != folder:
                raise RuntimeError(f"Missing or redirected PyFinder folder: {folder}")
            with tempfile.NamedTemporaryFile(dir=folder):
                pass
        package = Path(pyfinder.__file__).resolve().parent
        origins = installed_module_origins(package, context["modules"])

        from pyfinder.pyfinderconfig import pyfinderconfig
        from pyfinder.services.shakemap_settings import continuous_shakemap_configuration
        from pyfinder.services.shakemap_client import ShakeMapClient
        settings = continuous_shakemap_configuration(pyfinderconfig)["shakemap"]
        assert settings["service-enabled"] is False, "probe requires disabled integration"
        inputs = Path(settings["input-directory"])
        assert inputs == Path("/runtime/shakemap/data/inputs")
        assert (inputs / context["host_marker"]).read_text() == context["nonce"]

        # Exclusive creation proves this container's UID can write the actual
        # shared directory. The host will compare these bytes and remove only
        # this uniquely owned marker after the finite container exits.
        with (inputs / context["caller_marker"]).open("x") as stream:
            stream.write(context["nonce"])

        # Exercise the same installed check that gates continuous startup.
        client = ShakeMapClient(
            settings["service-url"],
            timeout=min(10, settings.get("request-timeout-seconds", 30)),
        )
        health, configuration = client.check_readiness(
            shared_runtime=os.environ["SHAKEMAP_SHARED_RUNTIME_ROOT"]
        )
        service = {
            "shared_service_root": configuration["shared_service_root"],
            "image_id": configuration["identity"]["deployment"]["image_id"],
            "maximum_running": configuration["maximum_running"],
        }
        assert type(service["maximum_running"]) is int and service == context["service"], (
            "caller URL reaches a service with different runtime, image or concurrency"
        )
        configurations = client.configurations()

        # This installed geometry check is separate from service inventory.
        # A missing native profile must not skip its eventual regional request.
        from pyfinder.utils.regionlocator import RegionLocator
        catalog = settings["regional-configurations"]
        probe_configuration = RegionLocator(catalog).get_configuration(46.8, 8.2)
        assert probe_configuration in (
            {region["configuration"] for region in catalog.values()} | {"global"}
        ), (
            "installed region selector returned an unconfigured profile"
        )
        assert isinstance(configurations["configurations"], list), (
            "invalid configuration inventory"
        )

        # Image verification owns build-record consistency. This network probe
        # reports installed versions and keeps the containment checks needed to
        # prove its imports came from the image, not a host checkout.
        versions = {name: importlib.metadata.version(name)
                    for name in ("pyfinder", "paramws-clients")}
        import paramws
        paramws_root = Path(paramws.__file__).resolve().parent
        assert "site-packages" in paramws_root.parts, "dependency not normally installed"
        for distribution, module_root in (
            ("pyfinder", package),
            ("paramws-clients", paramws_root),
        ):
            distribution_root = Path(importlib.metadata.distribution(distribution).locate_file("")).resolve()
            assert module_root.is_relative_to(distribution_root)

        result = {
            "uid": os.geteuid(), "gid": os.getegid(),
            "python_version": platform.python_version(), "versions": versions,
            "installed_package": str(package), "installed_paramws": str(paramws_root),
            "installed_modules": origins,
            "regional_configurations": catalog,
            "probe_configuration": probe_configuration,
            "missing_configurations": sorted(
                {region["configuration"] for region in catalog.values()}
                - set(configurations["configurations"])
            ),
            "health": health, "configuration_listed": True,
            "service": service,
            "shared_input_read_write": True, "integration_enabled": False,
        }
        if context.get("calculation_fixture") is not None:
            result["calculation"] = run_calculation(context, client)
        print("PYFINDER_CALLER_PROBE=" + json.dumps(result, sort_keys=True))
'''


def command(arguments, *, timeout=30, input=None, env=None):
    """Bound every Docker command and keep unreviewed output out of diagnostics."""
    return subprocess.run(arguments, input=input, env=env, capture_output=True,
                          text=True, timeout=timeout, check=False)


def present():
    result = command(["docker", "container", "ls", "--all", "--filter",
                      "name=^/pyfinder-docker$", "--format", "{{.Names}}"])
    if result.returncode:
        raise deployment.DeploymentError("Could not establish canonical caller presence")
    return bool(result.stdout.strip())


def image_context():
    result = command(["docker", "image", "inspect", IMAGE])
    if result.returncode:
        raise deployment.DeploymentError("Canonical PyFinder image is unavailable")
    try:
        image = json.loads(result.stdout)[0]
        configuration = image["Config"]
        labels = configuration["Labels"]
        valid = (
            re.fullmatch(r"sha256:[0-9a-f]{64}", image["Id"])
            and image["Os"] == "linux" and image["Architecture"] == "amd64"
            and configuration["User"] == "1000:1000"
            and configuration["Entrypoint"] == ["/usr/local/bin/pyfinder-entrypoint"]
            and configuration["Cmd"] == ["continuous"]
            and labels["org.opencontainers.image.base.name"] == BASE
            and re.fullmatch(r"3\.12\.[0-9]+", labels["io.pyfinder.python.version"])
        )
        if not valid:
            raise ValueError
    except (ValueError, KeyError, TypeError, IndexError):
        raise deployment.DeploymentError("Image identity/entrypoint/platform differs from the supported caller") from None
    return image["Id"], labels["io.pyfinder.python.version"]


def cleanup_container(cidfile):
    """Remove only this probe's exact recorded ID if --rm did not finish."""
    if not present():
        return
    if not cidfile.is_file():
        raise deployment.DeploymentError("Caller container remains without this probe's ID; left untouched")
    identity = cidfile.read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", identity):
        raise deployment.DeploymentError("Probe container ID is invalid; remaining container left untouched")
    inspected = command(["docker", "container", "inspect", "--format",
                         '{{.Id}}|{{index .Config.Labels "io.pyfinder.verification"}}', CONTAINER])
    if inspected.returncode or inspected.stdout.strip() != f"{identity}|{OWNER}":
        raise deployment.DeploymentError("Probe container ownership differs; remaining container left untouched")
    removed = command(["docker", "container", "rm", "--force", identity])
    if removed.returncode:
        raise deployment.DeploymentError("Could not remove the probe's own container")


def cleanup_marker(path, nonce):
    """Never remove a preexisting/replaced entry merely because its name matches."""
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or path.read_text() != nonce:
        raise deployment.DeploymentError("Probe marker ownership changed; entry left untouched")
    path.unlink()


def verify(settings, evidence, *, fixture=None, event_id=None, expected_outcome="SUCCESS"):
    """Run one disposable canonical caller; retain evidence outside the runtime."""
    deployment.progress("Checking settings, shared inputs and the pyfinder-docker name.")
    runtime = deployment.service_runtime()
    if (fixture is None) != (event_id is None):
        raise deployment.DeploymentError("Calculation fixture and event ID must be supplied together")
    if fixture is not None:
        calculation_fixture.validate_fixture(fixture, event_id)
        deployment.absolute_directory(str(runtime / "pyfinder/playbacks"), "Experimental workspace root")
        calculation_root = runtime / "pyfinder/playbacks" / event_id
        if calculation_root.exists() or calculation_root.is_symlink():
            raise deployment.DeploymentError("Experimental fixture workspace already exists; choose a fresh ID")
    inputs = deployment.absolute_directory(str(runtime / "shakemap/data/inputs"), "Shared inputs")
    if settings["PYFINDER_SHAKEMAP_ENABLED"] != "false" or not settings["PYFINDER_SHAKEMAP_URL"]:
        raise deployment.DeploymentError("Probe requires disabled integration and an explicit caller URL")
    try:
        resolved_parent = evidence.parent.resolve(strict=True)
    except OSError as error:
        raise deployment.DeploymentError(
            f"Cannot inspect evidence parent {evidence.parent} ({type(error).__name__}); "
            "create an accessible, resolved parent directory before retrying; no probe evidence was created"
        ) from error
    if (not evidence.is_absolute() or resolved_parent != evidence.parent
            or evidence.exists() or evidence.is_symlink() or evidence.is_relative_to(runtime)):
        raise deployment.DeploymentError("Use a fresh absolute evidence directory outside runtime with an existing resolved parent")
    if present():
        raise deployment.DeploymentError("Canonical pyfinder-docker exists; preserve it and arrange explicit replacement first")
    deployment.progress("Checking the installed PyFinder image and ShakeMap container.")
    image_id, python_version = image_context()
    service_image = deployment.require_shakemap_container(settings)
    # Probe the installed image's capabilities. Local uncommitted edits do not
    # define an operator's installed release and must not gate verification.
    modules = list(MODULES)

    evidence.mkdir(mode=0o700)
    deployment.progress(f"Saving the protected report in\n  {evidence}")
    nonce = uuid4().hex
    host_marker = inputs / (".pyfinder-boundary-" + nonce + "-host")
    caller_marker = inputs / (".pyfinder-boundary-" + nonce + "-caller")
    cidfile = evidence / "container.cid"
    context = {"python_version": python_version, "modules": modules,
               "service": {"shared_service_root": str(runtime / "shakemap"),
                           "image_id": service_image,
                           "maximum_running": int(settings["SHAKEMAP_MAX_CONCURRENT"])},
               "nonce": nonce, "host_marker": host_marker.name,
               "caller_marker": caller_marker.name}
    if fixture is not None:
        modules.extend(("finderutils", "eventcontext"))
        context.update(
            calculation_fixture=fixture, event_id=event_id,
            host_service=context["service"]["shared_service_root"],
            calculation_workspace=f"/runtime/pyfinder/playbacks/{event_id}/shakemap-verification",
        )
    # JSON is embedded as a Python string literal, never as shell code or an
    # application source mount. Only probe context and verification code travel.
    fixture_code = ""
    if fixture is not None:
        fixture_code = Path(calculation_fixture.__file__).read_text() + "\n"
    program = "import json\ncontext = json.loads(" + repr(json.dumps(context)) + ")\n" + fixture_code + CONTAINER_PROBE
    arguments = ["docker", "run", "--rm", "--interactive", "--name", CONTAINER,
                 "--network", deployment.NETWORK,
                 "--cidfile", str(cidfile), "--label", f"{LABEL}={OWNER}",
                 "--platform", "linux/amd64", "--pull=never", "--user", "1000:1000",
                 "--mount", f"type=bind,source={runtime},target={deployment.CONTAINER_RUNTIME}",
                 "--workdir", "/home/sysop", "--entrypoint", PYTHON]
    for key in (*deployment.APPLICATION_KEYS, "SHAKEMAP_SHARED_RUNTIME_ROOT"):
        arguments.extend(["--env", key])
    arguments.extend([image_id, "-I", "-"])

    result = None
    failure = None
    cleanup_errors = []
    phase = "creating exclusive host marker"
    host_created = False
    launched = False
    try:
        with host_marker.open("x") as stream:
            host_created = True
            stream.write(nonce)
        host_marker.chmod(0o644)
        if caller_marker.exists() or caller_marker.is_symlink():
            raise deployment.DeploymentError("Caller marker already exists; left untouched")
        launched = True
        process_deadline = 780 if fixture is not None else 120
        phase = f"running finite installed caller ({process_deadline} second process deadline)"
        deployment.progress(
            f"Running a temporary PyFinder container (timeout {process_deadline} seconds)."
        )
        completed = command(arguments, timeout=process_deadline, input=program, env=deployment.environment(settings))
        (evidence / "stdout.log").write_text(completed.stdout)
        (evidence / "stderr.log").write_text(completed.stderr)
        if completed.returncode:
            raise deployment.DeploymentError(f"Finite caller probe exited {completed.returncode}; inspect protected evidence")
        phase = "validating returned evidence and host-visible caller marker"
        deployment.progress("Checking the ShakeMap connection and shared input files.")
        rows = [line.split("=", 1)[1] for line in completed.stdout.splitlines()
                if line.startswith("PYFINDER_CALLER_PROBE=")]
        if len(rows) != 1:
            raise deployment.DeploymentError("Finite caller probe produced no unique verified result")
        result = json.loads(rows[0])
        if result.get("service") != context["service"]:
            raise deployment.DeploymentError("Caller did not verify this deployment's ShakeMap service")
        if caller_marker.is_symlink() or caller_marker.read_text() != nonce:
            raise deployment.DeploymentError("Caller marker is not visible through the expected host inputs")
        result.update(image_id=image_id, runtime_root=str(runtime), host_shared_bytes_verified=True)
        if fixture is not None:
            calculation = result["calculation"]
            calculation["expected_outcome"] = expected_outcome
            if calculation["classification"] != "NATIVE_TERMINAL":
                raise deployment.DeploymentError("Fixture did not produce validated terminal evidence; inspect its retained workspace")
            if calculation["outcome"] != expected_outcome:
                raise deployment.DeploymentError(f"Native fixture outcome {calculation['outcome']} differs from expected {expected_outcome}")
    except BaseException as error:
        failure = error
    finally:
        # A failed/timeout probe must not leave a service-like container behind.
        # Cleanup errors remain visible without losing the original failure.
        deployment.progress("Cleaning up this check's temporary container and files.")
        operations = []
        if launched:
            operations.append(lambda: cleanup_container(cidfile))
        if host_created:
            operations.append(lambda: cleanup_marker(host_marker, nonce))
        if launched:
            operations.append(lambda: cleanup_marker(caller_marker, nonce))
        for operation in operations:
            try:
                operation()
            except BaseException as error:
                detail = str(error) if isinstance(error, deployment.DeploymentError) else type(error).__name__
                cleanup_errors.append(detail)
                if failure is None:
                    failure = error
                    phase = "cleaning this probe's owned resources"
                else:
                    failure.add_note(f"Cleanup also failed: {type(error).__name__}: {detail}")
        diagnostic = None
        if failure is not None:
            diagnostic = {
                "type": type(failure).__name__, "phase": phase,
                "message": str(failure) if isinstance(failure, deployment.DeploymentError)
                else "Operation failed; inspect phase and protected process logs if present",
            }
        report = {"passed": failure is None, "result": result,
                  "failure": diagnostic, "cleanup_errors": cleanup_errors}
        (evidence / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if failure is not None:
        raise failure
    return result


def report_path(value=None):
    if value:
        return Path(value)
    parent = Path(tempfile.gettempdir()).resolve()
    if parent.is_relative_to(deployment.ROOT.parent):
        raise deployment.DeploymentError(
            "Set TMPDIR to an existing writable directory outside the workspace and retry."
        )
    return parent / f"pyfinder-probe-{uuid4().hex}"


def main():
    parser = deployment.DeploymentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=deployment.ROOT / "deployment.env")
    parser.add_argument("--evidence", help="New absolute report directory. Defaults to temporary storage.")
    parser.add_argument("--calculation-fixture", type=Path,
                        help="Explicitly submit one synthetic native calculation from this JSON fixture")
    parser.add_argument("--event-id", help="Unused calculation ID in the form pyfinder-verification-..._t00000")
    parser.add_argument("--expect-native", choices=("SUCCESS", "FAILED"), default="SUCCESS",
                        help="Assert this native outcome; FAILED never means deployment readiness")
    arguments = parser.parse_args()
    if (arguments.calculation_fixture is None) != (arguments.event_id is None):
        parser.error("--calculation-fixture and --event-id must be supplied together")
    if arguments.calculation_fixture is None and arguments.expect_native != "SUCCESS":
        parser.error("--expect-native requires --calculation-fixture")
    expected_environment = deployment.ROOT.parent / ".venv"
    if Path(sys.prefix).resolve() != expected_environment.resolve():
        parser.error("Activate the existing .venv in the parent of this checkout; do not use system Python")
    deployment.progress("Checking the connection from PyFinder to ShakeMap..."
                        if arguments.calculation_fixture is None else
                        "Testing a synthetic calculation against the running ShakeMap service...")
    try:
        arguments.evidence = report_path(arguments.evidence)
        fixture = None
        if arguments.calculation_fixture is not None:
            try:
                contents = arguments.calculation_fixture.read_text()
            except (OSError, UnicodeError) as error:
                raise deployment.DeploymentError(
                    f"Cannot read calculation fixture {arguments.calculation_fixture} ({type(error).__name__}); "
                    "check this file's path, read permissions and UTF-8 encoding; no probe evidence was created"
                ) from error
            try:
                fixture = json.loads(contents)
            except ValueError as error:
                raise deployment.DeploymentError(
                    f"Calculation fixture {arguments.calculation_fixture} is not valid JSON; "
                    "correct the fixture before retrying; no probe evidence was created"
                ) from error
        verify(deployment.load_settings(arguments.config), arguments.evidence,
               fixture=fixture, event_id=arguments.event_id, expected_outcome=arguments.expect_native)
    except (deployment.DeploymentError, OSError, ValueError, subprocess.SubprocessError) as error:
        detail = str(error) if isinstance(error, deployment.DeploymentError) else type(error).__name__
        synthetic = arguments.calculation_fixture is not None
        label = "Synthetic calculation" if synthetic else "PyFinder connection check"
        deployment.failure(f"{label} failed. {detail}")
        deployment.next_step(
            "Review docs/verification.md and any saved summary.json and logs.",
            "Check the playback workspace and any submitted job before retrying.\n"
            "  Use a fresh --event-id and a new report folder." if synthetic else
            "Fix the problem and retry with a new report folder.",
        )
        return 1
    print("\n[OK] PyFinder reached ShakeMap and shared the input files.")
    print(f"Report saved in\n  {arguments.evidence}", flush=True)
    if arguments.calculation_fixture is None:
        print("No live processing or calculation ran. The temporary container was removed.",
              flush=True)
        deployment.next_step(
            "Keep PYFINDER_SHAKEMAP_ENABLED=false and PyFinder absent.",
            "These two conditions cause BLOCKED and a nonzero exit on first install.",
            "Review any other findings before starting live work.",
            "",
            "make check" if arguments.config == deployment.ROOT / "deployment.env" else
            "Run ./scripts/check-deployment.sh with --config and the same file.",
        )
    else:
        print(f"[OK] The synthetic calculation matched the expected outcome ({arguments.expect_native}).",
              flush=True)
        deployment.next_step(
            "Review the retained evidence. No production workflow ran.",
            "This test cannot establish deployment readiness.",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
