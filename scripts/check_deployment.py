"""Read-only deployment diagnostics, composed from component-owned checks."""

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import textwrap
from urllib.parse import quote


def aggregate(statuses):
    """Unknown required evidence cannot turn an otherwise quiet check green."""
    for status in ("blocked", "unverified", "degraded"):
        if status in statuses:
            return status
    return "usable"


def caller_settings(deployment, settings):
    """Ask PyFinder to validate its own settings, without application startup."""
    root = Path(settings["PYFINDER_REPOSITORY"])
    command = [sys.executable, "-B", "-m", "pyfinder.services.shakemap_settings", "--check",
               "--input-directory", str(deployment.PYFINDER_RUNTIME / "shakemap/data/inputs")]
    result = subprocess.run(command, cwd=root, env=deployment.environment(settings),
                            text=True, capture_output=True, check=False, timeout=20)
    # Component stderr may contain incidental import or dependency diagnostics.
    # Do not repeat it: only the documented, deliberately sanitized JSON crosses
    # this boundary, and a missing/newer interface remains explicitly unknown.
    if result.returncode not in (0, 1):
        raise ValueError("caller checker unavailable")
    report = json.loads(result.stdout)
    if not isinstance(report, dict) or report.get("status") not in {"ready", "blocked"}:
        raise ValueError("caller checker returned an unsupported report")
    return report


def backlog(path, *, caller_running):
    """Inspect a closed queue without creating SQLite journal/lock files.

    An active owner or WAL can contain newer data than the main database. Leave
    that state unknown rather than use immutable mode to report a stale count.
    """
    if path.is_symlink():
        return {"status": "blocked", "reason": "Operational database path is a symlink; inspect its intended location"}
    # A partial restore can leave only SQLite sidecars. Never describe that
    # state as a fresh installation or suggest starting with an empty queue.
    sidecars = (Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))
    has_sidecars = any(item.is_symlink() or item.exists() for item in sidecars)
    if not path.exists():
        if has_sidecars:
            return {"status": "unverified", "reason": "SQLite sidecars remain without the scheduler database. "
                    "Preserve the files and check the restore before starting PyFinder."}
        return {"status": "usable", "reason": (
            "PyFinder will start with an empty queue." if caller_running is False else
            "No scheduler database found. Check PyFinder's status and the mounted state folder."
        )}
    if caller_running is True:
        return {"status": "unverified", "reason": "PyFinder is running. This check skips the active database."}
    if caller_running is not False or has_sidecars:
        return {"status": "unverified", "reason": "The database may have an active writer or unsaved changes."}
    if path.is_symlink() or not path.is_file():
        return {"status": "blocked", "reason": "Operational database path is not a regular, non-symlink file"}
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True) as connection:
            counts = dict(connection.execute("SELECT status, COUNT(*) FROM event_tracker GROUP BY status"))
            due = connection.execute(
                "SELECT COUNT(*) FROM event_tracker WHERE status='pending' "
                "AND julianday(next_query_time)<=julianday('now')"
            ).fetchone()[0]
    except sqlite3.Error:
        return {"status": "unverified", "reason": "Existing operational database schema could not be inspected read-only"}
    return {
        "status": "blocked" if due else "usable",
        "reason": ("Review overdue work before starting PyFinder. It will resume at startup."
                   if due else "No pending work is overdue."),
        "counts": counts,
        "overdue_pending": due,
    }


def profile_report(deployment, base_url, name):
    """Read static findings from the installed service, never the host profile."""
    report = deployment.get_json(base_url + "/configurations/" + quote(name, safe="") + "/check")
    if (not isinstance(report, dict) or report.get("configuration") != name
            or report.get("scope") != "static"
            or report.get("status") not in {"NO_KNOWN_BLOCKERS", "BLOCKED", "INCOMPLETE"}
            or not isinstance(report.get("findings"), list)
            or not isinstance(report.get("capabilities"), dict)):
        raise ValueError("unsupported configuration-check response")
    # Retain the component's actionable fields, not arbitrary API material. This
    # preserves exact files/keys/paths without dumping environment or private data.
    fields = {"status", "code", "configuration", "config_file", "section", "key", "reference",
              "resolved_path", "reason", "corrective_action", "evidence"}
    return {
        "configuration": name,
        "status": {"NO_KNOWN_BLOCKERS": "usable", "BLOCKED": "blocked", "INCOMPLETE": "unverified"}[report["status"]],
        "scope": "static",
        "native_execution": "not_run",
        "capabilities": {"native_configuration_diagnostics": report.get("capabilities", {}).get("native_configuration_diagnostics") is True},
        "findings": [{key: value for key, value in finding.items() if key in fields}
                     for finding in report["findings"] if isinstance(finding, dict)],
    }


def build_report(deployment, config_path, *, for_display=False):
    """Collect independent installation facts; never repair or activate them."""
    findings = []
    profiles = {}
    warnings = []
    states = {}
    default_config = config_path == deployment.ROOT / "deployment.env"
    setup = ("For a first installation, run make install." if default_config else
             "Keep using --config with this file. See scripts/README.md#alternate-settings.")

    def add(component, name, status, reason, action, **details):
        findings.append({"component": component, "check": name, "status": status,
                         "reason": reason, "corrective_action": action, **details})

    settings_parsed = True
    try:
        settings = deployment.read_settings(
            config_path,
            warning_handler=warnings.append,
        )
    except deployment.DeploymentError as error:
        settings_parsed = False
        settings = {}
        add(
            "deployment",
            "settings",
            "blocked",
            str(error),
            f"Compare existing settings with deployment.env.example. {setup}",
            config_file=str(config_path),
        )

    # A parser refusal says the settings are unknown, not absent. Keep its
    # actionable migration error without manufacturing a missing-key list from
    # an empty fallback dictionary. Independent Docker and queue reads continue.
    problems = deployment.settings_problems(settings) if settings_parsed else []
    invalid = (
        {key for key, _reason in problems}
        if settings_parsed else
        deployment.KEYS | deployment.OPTIONAL_KEYS
    )

    for key, reason in problems:
        add(
            "deployment",
            "setting",
            "blocked",
            reason,
            "Correct this setting; no value was applied",
            config_file=str(config_path),
            key=key,
        )

    # The shared directory comes from the deployment checkout, so a missing
    # or redirected directory is a filesystem problem, not an editable setting.
    try:
        deployment.service_runtime()
    except deployment.DeploymentError as error:
        invalid.add("runtime")
        add("deployment", "runtime", "blocked", str(error),
            f"Inspect runtime/ in this checkout. {setup}",
            resolved_path=str(deployment.PYFINDER_RUNTIME))

    # A failed Docker connection is not proof that either canonical container
    # or image is absent. Settings and service diagnostics still continue.
    caller_running = None
    service_image_id = None
    try:
        names = deployment.run(["docker", "container", "ls", "--all", "--format", "{{.Names}}"],
                               cwd=deployment.ROOT, capture=True).splitlines()
    except deployment.DeploymentError:
        names = None
        add("deployment", "docker", "unverified", "Docker inventory is unavailable",
            "Restore Docker access and repeat this check.")
    if names is not None:
        for component, image_name, container_name in (("pyfinder", "pyfinder:dev", "pyfinder-docker"),
                                                      ("shakemap", "shakemap-docker:latest", "shakemap-docker")):
            try:
                image = deployment.inspect("image", image_name)
                if component == "shakemap":
                    service_image_id = image.get("Id")
                add(component, "image", "usable", "Canonical image can be inspected; source freshness is not inferred",
                    "Rebuild deliberately when deploying source changes", image=image_name, image_id=image.get("Id"))
            except deployment.DeploymentError:
                image = None
                add(component, "image", "unverified", "Canonical image could not be inspected",
                    "Check Docker access and the image tag. Before rebuilding, follow the upgrade guide.",
                    image=image_name)
            if container_name not in names:
                states[component] = "absent"
                if component == "pyfinder":
                    caller_running = False
                add(component, "container", "blocked", "Canonical container is absent",
                    ("Before first startup, check the image and connection with integration disabled."
                     if component == "pyfinder" else
                     "Check for a previously finalized service before rebuilding. "
                     "See docs/installation-and-operations.md#retry-an-installation."),
                    container=container_name)
                continue
            try:
                container = deployment.inspect("container", container_name)
                state = container.get("State", {}).get("Running")
                running = state is True
                if isinstance(state, bool):
                    states[component] = "running" if running else "stopped"
                if component == "pyfinder":
                    caller_running = running
                if running:
                    action = "No action needed."
                elif component == "pyfinder":
                    action = (
                        "Expected before a restart. Review any overdue work before starting PyFinder. "
                        "For upgrades, preserve the container files first. See docs/installation-and-operations.md."
                    )
                else:
                    action = (
                        "Restart only a compatible, finalized service. If finalization failed, "
                        "see docs/installation-and-operations.md#retry-an-installation."
                    )
                add(component, "container", "usable" if running else "blocked",
                    "Canonical container is running" if running else "Canonical container is stopped",
                    action, container=container_name)
                if image is not None and not invalid:
                    wiring = deployment.container_problems(settings, component, image, container)
                    add(component, "wiring", "blocked" if wiring else "usable",
                        "; ".join(wiring) if wiring else "Image, mounts and required environment settings match",
                        "Reconcile the reported settings without deleting mounted data")
                elif invalid:
                    add(component, "wiring", "unverified", "Incomplete settings prevent a wiring comparison",
                        "Correct the settings and repeat this check.")
            except deployment.DeploymentError:
                add(component, "container", "unverified", "Canonical container inspection failed",
                    "Restore Docker access and repeat this check.", container=container_name)

    queue_path = deployment.PYFINDER_RUNTIME / "pyfinder/state/scheduled_queries.sqlite3"
    queue = backlog(queue_path, caller_running=caller_running)
    add("pyfinder", "queue", queue.pop("status"), queue.pop("reason"),
        "Keep the database and its sidecar files intact. Review pending work while PyFinder is stopped.",
        resolved_path=str(queue_path), **queue)

    catalog = {}
    prestart = False
    if not invalid:
        try:
            caller = caller_settings(deployment, settings)
            warnings.extend(caller.get("warnings", []))
            catalog = caller.get("settings", {}).get("regional_configurations", {})
            supported_catalog = isinstance(catalog, dict) and all(
                isinstance(region, dict)
                and isinstance(region.get("configuration"), str)
                and isinstance(region.get("wkt"), str)
                for region in catalog.values()
            )
            if caller["status"] == "ready" and (
                not supported_catalog or not catalog
            ):
                raise ValueError("caller routing catalog unavailable")

            # A blocked caller report is authoritative even when validation
            # stopped before it could describe routing. Preserve its corrective
            # finding instead of calling a working checker "unavailable".
            if not supported_catalog:
                catalog = {}

            # Only the inventory distinguishes an absent caller from a stopped
            # one. PyFinder returns a populated settings record after validation.
            # Never infer either fact from a blocked status or diagnostic prose.
            if for_display and names is not None and "pyfinder-docker" not in names:
                checks = caller.get("checks")
                prestart = (
                    settings["PYFINDER_SHAKEMAP_ENABLED"] == "false"
                    and caller["status"] == "blocked"
                    and caller.get("settings", {}).get("enabled") is False
                    and bool(catalog)
                    and isinstance(checks, list) and len(checks) == 1
                    and isinstance(checks[0], dict)
                    and checks[0].get("name") == "caller_settings"
                    and checks[0].get("status") == "blocked"
                )

            add(
                "pyfinder",
                "source_settings",
                "usable" if caller["status"] == "ready" else "blocked",
                (
                    "PyFinder source settings pass static checks"
                    if caller["status"] == "ready" else
                    "PyFinder settings are incomplete or disabled"
                ),
                "Disabled integration is expected during installation checks. Correct any other settings errors. "
                "Review the queue and email policy before enabling live processing.",
                scope="source_configuration",
                component_report=caller,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            catalog = {}
            add("pyfinder", "source_settings", "unverified", "The component settings checker is unavailable",
                "Confirm PYFINDER_REPOSITORY points to the intended checkout and activate the project Python environment; "
                "use compatible PyFinder/deployment versions, then repeat this check.")
    else:
        add("pyfinder", "source_settings", "unverified", "Invalid deployment settings prevent component validation",
            "Correct the reported settings before checking application configuration")

    email = settings.get("PYFINDER_ALERT_CONFIG")
    add(
        "pyfinder",
        "email_policy",
        "usable" if email == "" else "unverified",
        (
            "Email policy is unknown because deployment settings could not be parsed"
            if not settings_parsed else
            "Email is explicitly disabled"
            if email == "" else
            "Email is configured or uses implicit discovery; delivery was not tested"
        ),
        "Set PYFINDER_ALERT_CONFIG empty to disable, or explicitly configure and separately verify delivery",
        config_file=str(config_path),
        key="PYFINDER_ALERT_CONFIG",
    )

    requested = list(dict.fromkeys(
        region["configuration"]
        for region in catalog.values()
    ))
    if "SHAKEMAP_PORT" not in invalid:
        base_url = "http://127.0.0.1:" + settings["SHAKEMAP_PORT"]
        try:
            health = deployment.get_json(base_url + "/healthz")
            ready = health.get("ready") if isinstance(health, dict) else None
            status = "usable" if ready is True else "blocked" if ready is False else "unverified"
            reason = ("Service reports ready" if ready is True else "Service reports not ready"
                      if ready is False else "Service returned no supported readiness value")
            add("shakemap", "service_health", status, reason,
                "Inspect service diagnostics; use explicit finalization only when intended")
        except deployment.DeploymentError:
            add("shakemap", "service_health", "unverified", "Service health could not be read",
                "Inspect the service endpoint and canonical container; no service was started")
        try:
            configuration = deployment.get_json(base_url + "/config")
            maximum = None if "SHAKEMAP_MAX_CONCURRENT" in invalid else settings["SHAKEMAP_MAX_CONCURRENT"]
            differences = deployment.service_configuration_problems(configuration, service_image_id, maximum)
            if differences:
                status, reason = "blocked", "ShakeMap /config differs for " + ", ".join(differences)
            elif service_image_id and maximum:
                status, reason = "usable", "Service image, shared host directory and concurrency match"
            else:
                status, reason = "unverified", "Missing host settings or image identity prevent a full comparison"
            add("shakemap", "service_configuration", status, reason,
                "Check the published port, image and host runtime used by the service",
                resolved_path=str(deployment.PYFINDER_RUNTIME / "shakemap"))
        except deployment.DeploymentError:
            add("shakemap", "service_configuration", "unverified", "ShakeMap /config could not be read",
                "Inspect the service endpoint and verify its shared_service_root before starting PyFinder")
        for name in dict.fromkeys(["global", *requested]):
            try:
                profiles[name] = profile_report(deployment, base_url, name)
            except (deployment.DeploymentError, ValueError, TypeError):
                profiles[name] = {"configuration": name, "status": "unverified", "scope": "static",
                                  "native_execution": "not_run", "findings": [{
                                      "status": "UNKNOWN", "reason": "Installed service configuration-check endpoint is unavailable or unsupported",
                                      "corrective_action": (
                                          "Ensure the canonical service is running and reachable; "
                                          "update it only if the running service lacks this endpoint, "
                                          "then repeat this check. No native execution was performed."
                                      )}]}
    else:
        add("shakemap", "configuration_checks", "unverified", "A valid service port is required for installed checks",
            "Correct SHAKEMAP_PORT; no host-profile substitution was used")

    recovery = {}
    if not catalog:
        add(
            "shakemap",
            "regional_routing",
            "unverified",
            "Caller routing catalog is unavailable",
            "Use compatible PyFinder and deployment versions; no profile was selected",
        )

    # Assess every configured profile separately. Keep a possible global
    # recovery visibly conditional rather than turning static checks green.
    for name in dict.fromkeys(["global", *requested]):
        profile = profiles.get(name, {"status": "unverified"})
        status = profile["status"]
        recovery[name] = "not_needed" if name == "global" else "unverified"
        if name != "global" and status == "blocked":
            global_profile = profiles.get("global", {})
            classification = profile.get("capabilities", {}).get(
                "native_configuration_diagnostics"
            ) is True

            if global_profile.get("status") == "usable" and classification:
                # A usable global static profile is only a possible recovery:
                # the installed caller must still attempt the region first.
                status = "unverified"
                recovery[name] = "conditional_on_installed_caller"
            else:
                status = (
                    "blocked"
                    if global_profile.get("status") == "blocked" else
                    "unverified"
                )

        add(
            "shakemap",
            "routing_configuration",
            status,
            "Static capability for configured routing; no event or native execution was selected",
            "Review profile findings; do not silently skip a regional request",
            configuration=name,
            recovery=recovery[name],
        )

    report = {
        "scope": "read_only_static", "status": aggregate([item["status"] for item in findings]),
        "findings": findings,
        "warnings": warnings,
        "configurations": profiles,
        "regional_configurations": catalog,
        "recovery": {
            "profiles": recovery, "requested_configuration_first": True,
            "requires_confirmed_eligible_failure": True,
            "explanation": "PyFinder must submit the requested region first. Only its confirmed eligible failure may lead to a second global request. Global static checks do not prove native success.",
            "installed_caller_behavior": "unverified",
        },
        "limits": ["No native/provider/SMTP execution, container changes, data provisioning or queue changes occurred",
                   "Source settings and static service findings do not prove installed caller behavior or scientific coverage",
                   "Every configured routing profile and global contributes to this static assessment"],
    }
    if for_display:
        report["prestart"] = prestart
        report["container_states"] = states
    return report


def format_report(report, *, default_config=True):
    """Keep routine operator output readable; structured details remain opt-in."""
    findings = report.get("findings", [])
    lines = [f"Read-only deployment check: {report['status'].upper()}"]

    def detail_line(message):
        # Keep file names, setting keys and URLs intact even on a narrow terminal.
        lines.append(textwrap.fill(message, width=80, initial_indent="  ",
                                   subsequent_indent="  ", break_long_words=False,
                                   break_on_hyphens=False))

    def marker(status):
        return {"usable": "[OK]", "blocked": "[ERROR]"}.get(status, f"[{status.upper()}]")

    def action_line(action):
        detail_line("Action: " + action)

    def queue_counts(item):
        if "overdue_pending" in item:
            detail_line(f"Overdue pending: {item['overdue_pending']}")
        if item.get("counts"):
            detail_line("Queue counts: " + ", ".join(
                f"{name}={count}" for name, count in sorted(item["counts"].items())
            ))
            if item["counts"].get("processing"):
                detail_line("[WARNING] Review 'processing' jobs. Startup marks abandoned jobs as failed.")

    prestart = report.get("prestart", False)
    if prestart:
        lines.extend((
            "\nEXPECTED BEFORE FIRST START",
            "  The pyfinder-docker container is absent.",
            "  PYFINDER_SHAKEMAP_ENABLED=false keeps integration disabled.",
            "  These two conditions cause BLOCKED and a nonzero exit.",
        ))

    # Compatibility warnings include both ignored and translated settings.
    if report.get("warnings"):
        lines.append("\nSETTINGS WARNINGS")
        for warning in report["warnings"]:
            detail_line(warning)

    # Show the reason and next action together. Component validation can explain
    # a failure more precisely than the deployment-level summary.
    issues = [item for item in findings if item["status"] != "usable"
              and item["check"] != "routing_configuration"
              and not (prestart and item["component"] == "pyfinder"
                       and item["check"] in {"container", "source_settings"})]
    if issues:
        lines.append("\nREQUIRES ATTENTION")
    labels = {"pyfinder": "PyFinder", "shakemap": "ShakeMap", "deployment": "Deployment"}
    for item in issues:
        label = f"{labels[item['component']]} {item['check'].replace('_', ' ')}"
        lines.append(f"{marker(item['status'])} {label}")
        detail_line(item["reason"])
        for detail in item.get("component_report", {}).get("checks") or []:
            if isinstance(detail, dict) and detail.get("reason"):
                detail_line(detail["reason"])
        location = [str(item[key]) for key in ("config_file", "key", "resolved_path") if item.get(key)]
        if location:
            detail_line("Location: " + " | ".join(location))
        if item["check"] == "queue":
            queue_counts(item)
        if item["check"] == "source_settings" and item["status"] == "blocked":
            detail_line("Review PyFinder settings and correct any errors before startup.")
        else:
            action_line(item["corrective_action"])

    lines.append("")
    for component, label in labels.items():
        passed = [item["check"].replace("_", " ") for item in findings
                  if item["component"] == component and item["status"] == "usable"
                  and item["check"] not in {"routing_configuration", "queue"}]
        if passed:
            lines.append(textwrap.fill(f"[OK] {label}: " + ", ".join(passed),
                                       width=80, subsequent_indent="  "))
    # A queue can have pending work even when nothing is overdue yet.
    for item in findings:
        if item["check"] == "queue" and item["status"] == "usable":
            lines.append("[OK] PyFinder queue")
            detail_line(item["reason"])
            queue_counts(item)

    profiles = report.get("configurations", {})
    catalog = report.get("regional_configurations", {})
    lines.append("\nSTATIC PROFILE CHECKS")
    if "global" in profiles:
        lines.append(f"{marker(profiles['global']['status'])} global")
    # On first install, keep successful routes out of the way. The full
    # mapping remains available in JSON, including shared profiles.
    passed_routes = 0
    for label, region in sorted(catalog.items()):
        name = region["configuration"]
        status = profiles.get(name, {}).get("status", "unverified")
        if prestart and status == "usable":
            passed_routes += 1
            continue
        lines.append(textwrap.fill(f"{marker(status)} {label} ({region['wkt']}) -> {name}",
                                   width=80, subsequent_indent="  ", break_long_words=False,
                                   break_on_hyphens=False))
    if passed_routes:
        lines.append(f"[OK] Regional routes passing static checks: {passed_routes}")
    if not catalog:
        lines.append("[UNVERIFIED] No regional routing information.")
    if not profiles:
        lines.append("[UNVERIFIED] No installed configuration diagnostics available.")
    # An unreachable service tells us nothing about the installed files.
    if any(name != "global" and "capabilities" in profile and profile["status"] != "usable"
           for name, profile in profiles.items()):
        lines.extend((
            "  Bundled regional files are examples. Supply compatible profiles for the",
            "  routes you use and test them with representative events.",
            "  Edit runtime/shakemap/data/regional/<profile>/ on the host.",
            "  Use /runtime/ paths inside those files.",
            "  See docs/data-preparation.md#regional-file-checklist.",
        ))

    # The same missing endpoint can affect every profile. Group identical
    # findings once while preserving all affected names and their statuses.
    groups = []
    for name, profile in profiles.items():
        details = [finding for finding in profile.get("findings", []) if finding.get("status") != "OK"]
        for names, existing in groups:
            if details == existing:
                names.append(name)
                break
        else:
            groups.append(([name], details))
    for names, details in groups:
        for detail in details:
            detail_line(f"{', '.join(names)}: {detail.get('reason', 'Static finding requires review')}")
            for key, label in (("config_file", "File"), ("section", "Section"), ("key", "Key"),
                               ("reference", "Reference"), ("resolved_path", "Resolved path")):
                if detail.get(key):
                    value = detail[key]
                    if isinstance(value, list):
                        value = " / ".join(str(part) for part in value)
                    detail_line(f"{label}: {value}")
            if detail.get("corrective_action"):
                action_line(detail["corrective_action"])

    lines.append("\nLIMITS")
    if prestart:
        detail_line("Static checks do not test a calculation or prove regional coverage. "
                    "PyFinder tries a matching route first. Global recovery is not guaranteed.")
    else:
        recovery = report.get("recovery", {})
        detail_line(recovery.get("explanation", "Recovery has not been assessed."))
        lines.extend((
            "  Recovery by the installed caller remains unverified.",
            "  All configured profiles and global count toward this assessment.",
            "  These checks cannot confirm installed code freshness or scientific coverage.",
        ))
    lines.extend((
        "  No calculations, provider requests, email or runtime changes occurred.",
        "",
        "Full report in JSON",
        "  ./scripts/check-deployment.sh --json" if default_config else
        "  Add --json to the same command with --config.",
        "",
        "NEXT STEP",
    ))
    states = report.get("container_states", {})
    caller, service = states.get("pyfinder"), states.get("shakemap")
    if not default_config:
        lines.extend((
            "  Keep using --config with this file. Make targets read deployment.env.",
            "  See scripts/README.md#alternate-settings.",
        ))
    elif ((service == "absent" and caller in {"running", "stopped"})
          or (service == "stopped" and caller == "running")):
        lines.extend((
            "  PyFinder exists. If ShakeMap was finalized and its settings and image",
            "  still match, restore the service with the command below. Otherwise see",
            "  docs/installation-and-operations.md#retry-an-installation.",
            "",
            "  make start COMPONENT=shakemap",
        ))
    elif caller == service == "running":
        lines.extend((
            "  Both containers are running. Review the findings above, check the",
            "  mounts and settings, then inspect the current EMSC listener log.",
            "",
            "  make verify",
        ))
    elif "stopped" in (caller, service):
        lines.extend((
            "  Stopped containers are expected during a planned shutdown.",
            "  For a restart or a failed installation, see",
            "  docs/installation-and-operations.md#retry-an-installation.",
        ))
    elif caller == service == "absent":
        lines.extend((
            "  For a new installation, run make install.",
            "  For recovery, see docs/installation-and-operations.md#retry-an-installation.",
        ))
    elif prestart and not issues and profiles.get("global", {}).get("status") == "usable":
        lines.extend((
            "  Review the findings for the configurations you plan to use.",
            "  The guided start checks the image and connection, then asks before",
            "  enabling live processing and resuming scheduled work.",
            "",
            "  make start",
        ))
    elif caller == "absent" and service == "running" and not prestart:
        lines.extend((
            "  Check the findings before replacing or starting PyFinder.",
            "  See docs/installation-and-operations.md#retry-an-installation.",
        ))
    elif report["status"] != "usable":
        lines.extend((
            "  Review the findings before starting or resuming PyFinder.",
            "  See docs/verification.md#before-activation.",
            "  After correcting any problems, repeat the check.",
            "",
            "  make check",
        ))
    else:
        lines.extend((
            "  With both containers running, check their images, mounts and settings.",
            "  make verify",
        ))
    return "\n".join(lines)


def check(deployment, config_path, *, json_output=False):
    """Print the operator report; reserve success for known usable capabilities."""
    if not json_output:
        print("Checking settings, containers, service and queue...", flush=True)
    report = build_report(deployment, config_path, for_display=not json_output)
    if json_output:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        if report.get("prestart"):
            print(deployment.stage_header(4))
        print(format_report(report, default_config=config_path == deployment.ROOT / "deployment.env"))
    return {"usable": 0, "degraded": 0, "blocked": 1, "unverified": 2}[report["status"]]
