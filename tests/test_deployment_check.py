"""Confined deployment diagnostics: no Docker, network or operator-state access."""

import importlib.util
import io
from contextlib import redirect_stderr, redirect_stdout
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name, path):
    specification = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


deployment = load("deployment_for_check_tests", SCRIPTS / "deployment.py")
checks = load("check_deployment_under_test", SCRIPTS / "check_deployment.py")


class CallerInterfaceTests(unittest.TestCase):
    def test_malformed_json_report_is_rejected_without_stderr_disclosure(self):
        for stdout in ("null", "[]", "{}"):
            result = __import__("subprocess").CompletedProcess([], 0, stdout, "private-password")
            with self.subTest(stdout=stdout), patch.object(checks.subprocess, "run", return_value=result), patch.object(deployment, "environment", return_value={}):
                with self.assertRaisesRegex(ValueError, "unsupported report"):
                    checks.caller_settings(deployment, {"PYFINDER_REPOSITORY": str(SCRIPTS.parent)})


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.runtime = self.root / "pyfinder-deploy/runtime"
        self.caller = self.root / "pyfinder"
        self.service = self.root / "shakemap"
        for path in (self.runtime, self.caller, self.service):
            path.mkdir(parents=True)
        self.config = self.runtime.parent / "deployment.env"
        self.settings = {
            "PYFINDER_REPOSITORY": str(self.caller), "SHAKEMAP_REPOSITORY": str(self.service),
            "SHAKEMAP_PORT": "9010",
            "SHAKEMAP_MAX_CONCURRENT": "10", "PYFINDER_SHAKEMAP_ENABLED": "true",
            "PYFINDER_SHAKEMAP_URL": "http://service.invalid:9010",
            "PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS": "30",
            "PYFINDER_SHAKEMAP_OVERWRITE": "true", "PYFINDER_ALERT_CONFIG": "",
        }
        self.write_settings()
        self.start(patch.object(deployment, "ROOT", self.runtime.parent))
        self.start(patch.object(deployment, "PYFINDER_RUNTIME", self.runtime))
        self.inventory = self.start(patch.object(deployment, "run", return_value="pyfinder-docker\nshakemap-docker\n"))
        self.inspection = self.start(patch.object(deployment, "inspect", side_effect=self.inspect))
        self.http = self.start(patch.object(deployment, "get_json", side_effect=self.get_json))
        self.caller_check = self.start(patch.object(checks, "caller_settings", return_value={
            "status": "ready",
            "checks": [],
            "settings": {
                "regional_configurations": {
                    "Italian area": {
                        "wkt": "italy.wkt",
                        "configuration": "italy",
                    },
                    "Swiss area": {
                        "wkt": "switzerland.wkt",
                        "configuration": "switzerland",
                    },
                },
            },
            "fallback": {},
        }))
        self.profile_status = {}
        self.typed_diagnostics = True

    def start(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def write_settings(self):
        self.config.write_text("".join(f"{key}={value}\n" for key, value in self.settings.items()))

    def inspect(self, resource, name):
        if resource == "image":
            return {"Id": name}
        component = "pyfinder" if name == "pyfinder-docker" else "shakemap"
        mounts = [{"Type": "bind", "Source": str(self.runtime), "Destination": "/runtime", "RW": True}]
        if component == "shakemap":
            mounts += [{"Type": "bind", "Source": str(self.runtime / "shakemap/data" / item),
                        "Destination": f"/runtime/shakemap/data/{item}", "RW": False}
                       for item in ("global", "regional", "test")]
        environment = self.settings | {"PYFINDER_SHAKEMAP_INPUT_DIRECTORY": "/runtime/shakemap/data/inputs"}
        entries = [f"{key}={value}" for key, value in environment.items()
                   if key in deployment.APPLICATION_KEYS or key == "PYFINDER_ALERT_CONFIG"]
        if self.settings["PYFINDER_SHAKEMAP_ENABLED"] == "true":
            entries.append(f"SHAKEMAP_SHARED_RUNTIME_ROOT={self.runtime}")
        if component == "shakemap":
            entries = ["RUNTIME_ROOT=/runtime", f"SHAKEMAP_SHARED_RUNTIME_ROOT={self.runtime}",
                       "SHAKEMAP_IMAGE_ID=shakemap-docker:latest", "SHAKEMAP_MAX_CONCURRENT=10"]
        return {"Image": "pyfinder:dev" if component == "pyfinder" else "shakemap-docker:latest",
                "State": {"Running": True}, "Mounts": mounts,
                "HostConfig": {"NetworkMode": "pyfinder-shakemap",
                               "PortBindings": {"9010/tcp": [{"HostIp": "127.0.0.1", "HostPort": "9010"}]}},
                "NetworkSettings": {"Networks": {"pyfinder-shakemap": {}},
                                    "Ports": {"9010/tcp": [{"HostIp": "127.0.0.1", "HostPort": "9010"}]}},
                "Config": {"Env": entries}}

    def get_json(self, url):
        if url.endswith("/healthz"):
            return {"ready": True}
        if url.endswith("/config"):
            return {"shared_service_root": str(self.runtime / "shakemap"),
                    "identity": {"deployment": {"image_id": "shakemap-docker:latest"}},
                    "maximum_running": 10}
        name = url.split("/")[-2]
        return {"configuration": name, "scope": "static", "native_execution": "not_run",
                "status": self.profile_status.get(name, "NO_KNOWN_BLOCKERS"),
                "capabilities": {"native_configuration_diagnostics": self.typed_diagnostics},
                "findings": [{"status": "OK", "config_file": f"/runtime/{name}/model.conf",
                              "key": "vs30file", "resolved_path": f"/data/{name}/vs30.grd",
                              "reason": "Static check", "corrective_action": "Review configured file"}]}

    def report(self):
        return checks.build_report(deployment, self.config)

    def human_check(self, expected_code):
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as error:
            code = checks.check(deployment, self.config)
        self.assertEqual(code, expected_code)
        self.assertEqual(error.getvalue(), "")
        return output.getvalue()

    def prepare_first_install(self):
        self.inventory.return_value = "shakemap-docker\n"
        self.settings["PYFINDER_SHAKEMAP_ENABLED"] = "false"
        self.write_settings()
        caller = self.caller_check.return_value
        caller["status"] = "blocked"
        caller["settings"]["enabled"] = False
        caller["checks"] = [
            {"name": "caller_settings", "status": "blocked", "reason": "Test-owned reason"}
        ]
        return caller

    def test_prestart_findings_remain_blocked_and_do_not_change_json(self):
        self.prepare_first_install()
        text = self.human_check(1)
        self.assertIn("BLOCKED", text)
        self.assertIn("pyfinder-docker", text)
        self.assertIn("PYFINDER_SHAKEMAP_ENABLED=false", text)
        self.assertNotIn("[ERROR]", text)
        _, heading, next_step = text.partition("NEXT STEP")
        self.assertTrue(heading)
        self.assertIn("make start", [line.strip() for line in next_step.splitlines()])
        self.assertTrue(all(len(line) <= 80 for line in text.splitlines()))

        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as error:
            self.assertEqual(checks.check(deployment, self.config, json_output=True), 1)
        self.assertEqual(error.getvalue(), "")
        self.assertEqual(json.loads(output.getvalue()), self.report())

    def test_check_with_alternate_settings_avoids_starting_the_default_installation(self):
        self.config = self.root / "another.env"
        self.prepare_first_install()
        text = self.human_check(1)
        self.assertIn("--config", text)
        self.assertNotIn("make start", [line.strip() for line in text.splitlines()])
        self.inventory.return_value = ""
        text = self.human_check(1)
        self.assertIn("[ERROR] ShakeMap container", text)
        self.assertNotIn("make finalize", text)
        self.assertNotIn("make start", text)
        for finding in self.report()["findings"]:
            self.assertNotRegex(finding["corrective_action"], r"\bmake (install|start|check|finalize)\b")

    def test_first_install_summarizes_successful_routes_but_identifies_failures(self):
        self.prepare_first_install()
        self.profile_status["italy"] = "BLOCKED"
        text = self.human_check(1)
        self.assertIn("Italian area (italy.wkt) -> italy", text)
        self.assertNotIn("switzerland.wkt", text)
        self.assertIn("[OK] global", text)
        self.assertIn("switzerland", self.report()["configurations"])

    def test_invalid_or_incomplete_caller_report_never_counts_as_planned_disable(self):
        caller = self.prepare_first_install()
        caller["checks"][0]["reason"] = "ShakeMap integration is disabled"
        for settings in ({}, {"enabled": False}, caller["settings"] | {"enabled": "false"}):
            with self.subTest(settings=settings):
                caller["settings"] = settings
                text = self.human_check(1)
                self.assertIn("[ERROR] PyFinder source settings", text)
                self.assertIn(caller["checks"][0]["reason"], text)
                self.assertNotIn("make start", [line.strip() for line in text.splitlines()])

    def test_stopped_caller_and_unavailable_inventory_are_not_absence(self):
        self.prepare_first_install()
        self.inventory.return_value = "pyfinder-docker\nshakemap-docker\n"
        self.inspection.side_effect = lambda resource, name: (
            self.inspect(resource, name) | {"State": {"Running": False}}
            if name == "pyfinder-docker" else self.inspect(resource, name)
        )
        text = self.human_check(1)
        self.assertIn("[ERROR] PyFinder container", text)
        self.assertIn("docs/installation-and-operations.md", text)
        self.assertNotIn("make start", [line.strip() for line in text.splitlines()])
        self.inventory.side_effect = deployment.DeploymentError("unavailable")
        text = self.human_check(1)
        self.assertIn("[UNVERIFIED] Deployment docker", text)
        self.assertNotIn("make start", [line.strip() for line in text.splitlines()])

    def test_unavailable_service_blocks_live_handoff_even_before_first_start(self):
        self.prepare_first_install()
        self.http.side_effect = deployment.DeploymentError("unavailable")
        text = self.human_check(1)
        self.assertIn("[UNVERIFIED] ShakeMap service health", text)
        self.assertNotIn("make start", [line.strip() for line in text.splitlines()])
        self.assertIn("make check", [line.strip() for line in text.splitlines()])

    def test_healthy_service_still_requires_the_shared_host_runtime(self):
        def mismatched_service(resource, name):
            record = self.inspect(resource, name)
            if name == "shakemap-docker":
                record["Config"]["Env"][1] = "SHAKEMAP_SHARED_RUNTIME_ROOT=/runtime"
            return record

        self.inspection.side_effect = mismatched_service
        self.http.side_effect = lambda url: (
            self.get_json(url) | {"shared_service_root": "/runtime/shakemap"}
            if url.endswith("/config") else self.get_json(url)
        )
        report = self.report()
        self.assertEqual(report["status"], "blocked")
        service = {item["check"]: item["status"] for item in report["findings"]
                   if item["component"] == "shakemap"}
        self.assertEqual(service["service_health"], "usable")
        self.assertEqual(service["wiring"], "blocked")
        self.assertEqual(service["service_configuration"], "blocked")

    def test_every_mapped_region_contributes_to_capability(self):
        self.profile_status.update(italy="BLOCKED", switzerland="INCOMPLETE")
        report = self.report()
        self.assertEqual(report["status"], "unverified")
        self.assertEqual(report["configurations"]["italy"]["status"], "blocked")
        self.assertEqual(report["configurations"]["switzerland"]["status"], "unverified")
        self.assertEqual(report["configurations"]["global"]["findings"][0]["resolved_path"], "/data/global/vs30.grd")

    def test_incomplete_setup_accumulates_missing_settings_and_containers(self):
        self.config.write_text("SHAKEMAP_PORT=9010\n")
        self.inventory.return_value = ""
        report = self.report()
        self.assertEqual(report["status"], "blocked")
        missing = {item.get("key") for item in report["findings"] if item["check"] == "setting"}
        self.assertTrue({"PYFINDER_REPOSITORY", "SHAKEMAP_REPOSITORY"}.issubset(missing))
        self.assertEqual(len([item for item in report["findings"] if item["check"] == "container"]), 2)
        self.assertEqual(set(report["configurations"]), {"global"})
        self.caller_check.assert_not_called()

        self.write_settings()
        with patch.object(Path, "resolve", side_effect=PermissionError("private-filesystem-detail")):
            report = self.report()
        self.assertEqual(report["status"], "blocked")
        path_errors = [item for item in report["findings"] if item["check"] in {"setting", "runtime"}]
        self.assertEqual({item.get("key", item["check"]) for item in path_errors},
                         {"PYFINDER_REPOSITORY", "SHAKEMAP_REPOSITORY", "runtime"})
        self.assertTrue(all("PermissionError" in item["reason"] for item in path_errors))
        self.assertNotIn("private-filesystem-detail", json.dumps(report))

    def test_invalid_settings_encoding_preserves_accumulated_json_without_contents(self):
        self.config.write_bytes(b"private-setting-content=\xff\n")
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as error:
            code = checks.check(deployment, self.config, json_output=True)
        report = json.loads(output.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "blocked")
        finding = next(item for item in report["findings"] if item["check"] == "settings")
        self.assertIn(str(self.config), finding["reason"])
        self.assertIn("UTF-8", finding["reason"])
        self.assertTrue(any(item["check"] == "queue" for item in report["findings"]))
        self.assertTrue(any(item["check"] == "image" for item in report["findings"]))
        self.assertNotIn("private-setting-content", output.getvalue() + error.getvalue())
        self.assertEqual(error.getvalue(), "")

    def test_blocked_caller_validation_preserves_actionable_reason_without_catalog(self):
        self.caller_check.return_value = {
            "status": "blocked", "settings": {},
            "checks": [{"name": "caller_settings", "status": "blocked",
                        "reason": "shakemap.regional-configurations must be a nonempty mapping"}],
        }
        report = self.report()
        self.assertEqual(report["status"], "blocked")
        caller = next(item for item in report["findings"] if item["check"] == "source_settings")
        self.assertEqual(caller["status"], "blocked")
        self.assertIn("nonempty mapping", checks.format_report(report))
        self.assertEqual(report["regional_configurations"], {})

    def test_old_flat_catalog_is_unknown_without_crashing_or_losing_blocked_reason(self):
        for status, expected in (("ready", "unverified"), ("blocked", "blocked")):
            with self.subTest(status=status):
                self.caller_check.return_value = {
                    "status": status,
                    "settings": {"regional_configurations": {"ch": "switzerland"}},
                    "checks": [{"reason": "Caller integration is disabled"}],
                }
                report = self.report()
                self.assertEqual(report["status"], expected)
                self.assertEqual(report["regional_configurations"], {})
                if status == "blocked":
                    self.assertIn("Caller integration is disabled", checks.format_report(report))

    def test_shared_profile_regions_are_assessed_once_and_shown_by_label(self):
        catalog = {
            "CH + IT + Germany": {"wkt": "shared.wkt", "configuration": "combined"},
            "Another separate area": {"wkt": "separate.wkt", "configuration": "combined"},
        }
        self.caller_check.return_value["settings"]["regional_configurations"] = catalog
        report = self.report()
        self.assertEqual(report["status"], "usable")
        self.assertEqual(set(report["configurations"]), {"global", "combined"})
        calls = [call.args[0] for call in self.http.call_args_list]
        self.assertEqual(sum(url.endswith("/combined/check") for url in calls), 1)
        self.assertIn("CH + IT + Germany (shared.wkt) -> combined", checks.format_report(report))

    def test_obsolete_settings_warn_without_changing_required_assessment(self):
        self.config.write_text(
            self.config.read_text()
            + "PYFINDER_SHAKEMAP_CONFIGURATION=private-obsolete-value\n"
        )
        source_warning = "Test-owned warning for shakemap.configuration"
        self.caller_check.return_value["warnings"] = [source_warning]
        with patch.dict("os.environ", {
            "PYFINDER_SHAKEMAP_CONFIGURATION": "private-obsolete-value",
        }):
            report = self.report()
        self.assertEqual(report["status"], "usable")
        self.assertEqual(len(report["warnings"]), 3)
        text = checks.format_report(report)
        self.assertIn(source_warning, text)
        for origin in ("saved", "environment"):
            warnings = [
                warning for warning in report["warnings"]
                if origin in warning.lower()
                and "PYFINDER_SHAKEMAP_CONFIGURATION" in warning
            ]
            self.assertEqual(len(warnings), 1)
            self.assertIn(warnings[0], " ".join(text.split()))
        self.assertNotIn("private-obsolete-value", json.dumps(report) + text)
        with patch.object(checks, "build_report", return_value=report):
            with redirect_stdout(io.StringIO()) as output:
                code = checks.check(deployment, self.config, json_output=True)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["warnings"], report["warnings"])
        self.assertFalse(any(item["check"] == "setting" for item in report["findings"]))
        self.assertTrue(any(item["check"] == "queue" for item in report["findings"]))
        self.assertTrue(any(item["check"] == "image" for item in report["findings"]))
        self.assertTrue(all(item["status"] == "usable" for item in report["findings"]
                            if item["check"] in {"wiring", "source_settings", "email_policy"}))
        self.caller_check.assert_called_once()
        self.http.assert_called()

    def test_old_service_endpoint_is_unverified_without_host_fallback(self):
        def old(url):
            if url.endswith("/healthz"):
                return {"ready": True}
            raise deployment.DeploymentError("HTTP unavailable")
        self.http.side_effect = old
        report = self.report()
        self.assertEqual(report["status"], "unverified")
        self.assertTrue(all(item["status"] == "unverified" for item in report["configurations"].values()))

    def test_regional_recovery_remains_conditional_and_installed_caller_unknown(self):
        self.profile_status["italy"] = "BLOCKED"
        report = self.report()
        self.assertEqual(report["status"], "unverified")
        self.assertTrue(report["recovery"]["requested_configuration_first"])
        self.assertTrue(report["recovery"]["requires_confirmed_eligible_failure"])
        self.assertEqual(report["recovery"]["installed_caller_behavior"], "unverified")
        self.assertIn("conditional", report["recovery"]["profiles"]["italy"])

    def test_blocked_global_cannot_support_regional_recovery(self):
        self.profile_status.update({"italy": "BLOCKED", "global": "BLOCKED"})
        self.assertEqual(self.report()["status"], "blocked")

    def test_bad_settings_and_component_errors_do_not_echo_secrets(self):
        self.settings["PYFINDER_SHAKEMAP_URL"] = "http://secret-user:secret-password@example.invalid"
        self.write_settings()
        report = json.dumps(self.report())
        self.assertNotIn("secret-user", report)
        self.assertNotIn("secret-password", report)
        self.assertIn("PYFINDER_SHAKEMAP_URL", report)
        self.caller_check.assert_not_called()

    def test_queue_is_read_only_and_requires_explicit_backlog_decision(self):
        self.prepare_first_install()
        path = self.runtime / "pyfinder/state/scheduled_queries.sqlite3"
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE event_tracker(status TEXT, next_query_time TEXT)")
            connection.execute("INSERT INTO event_tracker VALUES ('pending','2000-01-01T00:00:00Z')")
        original = path.read_bytes()
        report = self.report()
        item = next(item for item in report["findings"] if item["check"] == "queue")
        self.assertEqual(item["overdue_pending"], 1)
        self.assertEqual(item["status"], "blocked")
        text = self.human_check(1)
        self.assertIn("[ERROR] PyFinder queue", text)
        self.assertIn("Overdue pending: 1", text)
        self.assertIn("pending=1", text)
        self.assertNotIn("make start", [line.strip() for line in text.splitlines()])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_future_pending_work_is_visible_before_first_start(self):
        self.prepare_first_install()
        path = self.runtime / "pyfinder/state/scheduled_queries.sqlite3"
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE event_tracker(status TEXT, next_query_time TEXT)")
            connection.execute("INSERT INTO event_tracker VALUES ('pending','2999-01-01T00:00:00Z')")
        text = self.human_check(1)
        self.assertIn("pending=1", text)
        self.assertNotIn("[ERROR] PyFinder queue", text)

    def test_report_only_invokes_read_only_boundaries(self):
        before = sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*"))
        self.report()
        self.assertEqual(before, sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*")))
        command = self.inventory.call_args.args[0]
        self.assertEqual(command[:4], ["docker", "container", "ls", "--all"])
        self.assertTrue(all(call.args[0] in {"container", "image"} for call in self.inspection.call_args_list))
        self.assertTrue(all(call.args[0].endswith(("/healthz", "/config", "/check")) for call in self.http.call_args_list))

    def test_malformed_health_is_unknown_not_blocked(self):
        original = self.get_json
        for health in ({}, {"ready": "true"}, None, []):
            with self.subTest(health=health):
                self.http.side_effect = lambda url: health if url.endswith("/healthz") else original(url)
                item = next(item for item in self.report()["findings"] if item["check"] == "service_health")
                self.assertEqual(item["status"], "unverified")

    def test_malformed_profile_capabilities_are_unknown(self):
        for capabilities in (None, []):
            response = self.get_json("http://service/configurations/global/check")
            response["capabilities"] = capabilities
            with self.subTest(capabilities=capabilities), patch.object(deployment, "get_json", return_value=response):
                with self.assertRaises(ValueError):
                    checks.profile_report(deployment, "http://service", "global")

    def test_dangling_queue_symlink_is_not_an_empty_installation(self):
        path = self.runtime / "queue.sqlite3"
        path.symlink_to(self.runtime / "missing.sqlite3")
        self.assertEqual(checks.backlog(path, caller_running=False)["status"], "blocked")

    def test_orphaned_queue_sidecars_prevent_first_start_guidance(self):
        self.prepare_first_install()
        state = self.runtime / "pyfinder/state"
        state.mkdir(parents=True)
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix), patch.object(checks.sqlite3, "connect") as connect:
                sidecar = state / ("scheduled_queries.sqlite3" + suffix)
                sidecar.write_bytes(b"retained data")
                text = self.human_check(1)
                self.assertIn("[UNVERIFIED] PyFinder queue", text)
                self.assertNotIn("make start", [line.strip() for line in text.splitlines()])
                self.assertEqual(list(state.iterdir()), [sidecar])
                self.assertEqual(sidecar.read_bytes(), b"retained data")
                connect.assert_not_called()
                sidecar.unlink()

    def test_active_or_sidecar_queue_is_never_opened(self):
        path = self.runtime / "pyfinder/state/scheduled_queries.sqlite3"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"closed database placeholder")
        with patch.object(checks.sqlite3, "connect") as connect:
            next_step = self.human_check(2).split("NEXT STEP")[-1]
            self.assertIn("make verify", next_step)
            self.assertNotIn("make check", next_step)
            for running in (True, None):
                self.assertEqual(checks.backlog(path, caller_running=running)["status"], "unverified")
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = Path(str(path) + suffix)
                sidecar.touch()
                self.assertEqual(checks.backlog(path, caller_running=False)["status"], "unverified")
                sidecar.unlink()
            connect.assert_not_called()

    def test_default_text_has_actions_and_no_routine_image_hashes(self):
        self.inventory.return_value = "shakemap-docker\n"
        report = self.report()
        blocked = next(item for item in report["findings"] if item["status"] == "blocked")
        blocked["corrective_action"] = "Test-owned operator recovery action"
        text = checks.format_report(report)
        self.assertRegex(text.splitlines()[0], r"\bBLOCKED\b")
        self.assertIn(blocked["corrective_action"], text)
        self.assertIn("[OK] global", text)
        self.assertIn("Swiss area (switzerland.wkt) -> switzerland", text)
        self.assertNotIn("image_id", text)
        self.assertNotIn("eligible_failure_codes", text)

    def test_profile_text_retains_actionable_locations_and_conditional_recovery(self):
        report = self.report()
        report["configurations"]["italy"]["status"] = "blocked"
        report["configurations"]["italy"]["findings"] = [{
            "status": "BROKEN", "reason": "Missing module", "config_file": "/profiles/italy/model.conf",
            "section": ["modeling", "gmpe"], "key": "module", "reference": "regional.Model",
            "resolved_path": "/modules/regional.py", "corrective_action": "Install the configured module",
        }]
        # The report supplies the qualification; its wording may change safely.
        explanation = "Test-owned qualification: fallback requires confirmed eligible failure"
        report["recovery"]["explanation"] = explanation
        text = checks.format_report(report)
        self.assertIn("runtime/shakemap/data/regional/", text)
        self.assertIn("docs/data-preparation.md#regional-file-checklist", text)
        for value in ("/profiles/italy/model.conf", "modeling / gmpe", "regional.Model",
                      "/modules/regional.py", "Install the configured module", explanation):
            self.assertIn(value, text)

    def test_repeated_endpoint_findings_are_grouped(self):
        self.http.side_effect = deployment.DeploymentError("unavailable")
        report = self.report()
        reason = "Test-owned repeated endpoint finding"
        for profile in report["configurations"].values():
            profile["findings"][0]["reason"] = reason
        text = checks.format_report(report)
        self.assertEqual(text.count(reason), 1)
        self.assertIn("global, italy, switzerland", text)

    def test_json_option_preserves_full_structured_report_and_exit_status(self):
        report = self.report()
        with patch.object(checks, "build_report", return_value=report):
            with redirect_stdout(io.StringIO()) as output:
                code = checks.check(deployment, self.config, json_output=True)
        self.assertEqual(json.loads(output.getvalue()), report)
        self.assertEqual(code, 0)

    def test_json_cli_flag_is_forwarded_only_for_check(self):
        with (
            patch.object(sys, "argv", ["deployment.py", "check", "--json"]),
            patch.object(deployment, "dispatch", return_value=0) as dispatch,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()) as error,
        ):
            self.assertEqual(deployment.main(), 0)
            self.assertTrue(dispatch.call_args.args[0].json)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(error.getvalue(), "")
        with patch.object(sys, "argv", ["deployment.py", "start", "--json"]), patch.object(deployment, "dispatch") as dispatch, redirect_stdout(io.StringIO()), patch.object(sys, "stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                deployment.main()
            self.assertEqual(error.exception.code, 2)
            dispatch.assert_not_called()

    def test_exit_codes_are_explicit(self):
        for status, code in (("usable", 0), ("degraded", 0), ("blocked", 1), ("unverified", 2)):
            with self.subTest(status=status), patch.object(checks, "build_report", return_value={"status": status}), patch("builtins.print"):
                self.assertEqual(checks.check(deployment, self.config), code)


if __name__ == "__main__":
    unittest.main()
