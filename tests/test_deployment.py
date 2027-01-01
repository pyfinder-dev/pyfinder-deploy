"""Host-only checks: temporary files and fake components, never operator state."""

import argparse
import importlib.util
import io
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "deployment", Path(__file__).resolve().parents[1] / "scripts/deployment.py")
deployment = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deployment)


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve() / "pyfinder-deploy"
        self.root.mkdir()
        self.pyfinder = self.root.parent / "source pyfinder"
        self.shakemap = self.root.parent / "source shakemap"
        self.runtime = self.root / "runtime"
        runtime_patch = patch.object(deployment, "PYFINDER_RUNTIME", self.runtime)
        runtime_patch.start()
        self.addCleanup(runtime_patch.stop)
        for path in (self.pyfinder, self.shakemap, self.runtime):
            path.mkdir()
        for path in (self.pyfinder, self.shakemap):
            (path / "scripts").mkdir()
        self.config = self.root / "deployment.env"
        self.settings = {
            "PYFINDER_REPOSITORY": str(self.pyfinder),
            "SHAKEMAP_REPOSITORY": str(self.shakemap),
            "SHAKEMAP_PORT": "9010",
            "SHAKEMAP_MAX_CONCURRENT": "10",
            "PYFINDER_SHAKEMAP_ENABLED": "false",
            "PYFINDER_SHAKEMAP_URL": "",
            "PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS": "30",
            "PYFINDER_SHAKEMAP_OVERWRITE": "true",
        }
        self.write_config()

    def write_config(self):
        self.config.write_text("".join(f"{key}={value}\n" for key, value in self.settings.items()))

    def arguments(self, action, component=None, **options):
        return argparse.Namespace(action=action, component=component, config=self.config,
                                  live=options.get("live", False), data_action=options.get("data_action"))

    def command(self, *arguments):
        """Run the CLI against this test's checkout and collect both streams."""
        with (
            patch.object(deployment, "ROOT", self.root),
            patch.object(sys, "argv", ["deployment.py", *arguments]),
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()) as error,
        ):
            try:
                code = deployment.main()
            except SystemExit as exc:
                code = exc.code
        return 0 if code is None else code, output.getvalue(), error.getvalue()

    def configure_service(self):
        (self.runtime / "shakemap/data/inputs").mkdir(parents=True, exist_ok=True)

    def scheduler_database(self):
        """Build shared temporary state without importing application startup."""
        path = self.runtime / "pyfinder/state/scheduled_queries.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path)
        self.addCleanup(connection.close)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE event_tracker (event_id TEXT, service TEXT, "
            "current_delay_time REAL, status TEXT, next_query_time TEXT, "
            "PRIMARY KEY (event_id, service, current_delay_time))"
        )
        connection.executemany(
            "INSERT INTO event_tracker VALUES (?, 'RRSM', 0, ?, '2000-01-01')",
            [(status, status) for status in ("pending", "processing", "completed", "failed")],
        )
        for table in (
            "alert_deliveries", "alert_evidence", "shakemap_submissions",
            "shakemap_scheduled_attempts", "shakemap_global_fallbacks",
            "shakemap_evidence_holds",
        ):
            connection.execute(f"CREATE TABLE {table} (retained TEXT)")
            connection.execute(f"INSERT INTO {table} VALUES ('preserved')")
        connection.commit()
        return path, connection

    def test_reset_clears_only_scheduler_rows_in_shared_wal_database(self):
        path, connection = self.scheduler_database()
        preserved_files = []
        for relative in (
            "pyfinder/logs/process.log", "pyfinder/state/alert-evidence/evidence.json",
            "pyfinder/state/playbacks/one/scheduled_queries.sqlite3",
            "pyfinder/config/email.json", "shakemap/data/regional/model.conf",
            "shakemap/products/event/current/grid.xml",
        ):
            item = self.runtime / relative
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_bytes(b"preserved bytes")
            preserved_files.append(item)
        self.assertTrue(Path(str(path) + "-wal").is_file())
        before = self.config.read_bytes()

        with (
            patch.object(deployment, "run", return_value=""),
            patch.object(deployment, "inspect") as inspect,
        ):
            deployment.reset_scheduler()
            inspect.assert_not_called()

        self.assertEqual(connection.execute("SELECT COUNT(*) FROM event_tracker").fetchone()[0], 0)
        for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            if table != "event_tracker":
                self.assertEqual(connection.execute(f"SELECT * FROM {table}").fetchall(), [("preserved",)])
        self.assertEqual(self.config.read_bytes(), before)
        for item in preserved_files:
            self.assertEqual(item.read_bytes(), b"preserved bytes")

    def test_reset_accepts_confirmed_stopped_caller(self):
        _path, connection = self.scheduler_database()
        state = {"State": {"Running": False, "Restarting": False, "Status": "exited"}}
        with (
            patch.object(deployment, "run", return_value="pyfinder-docker\n"),
            patch.object(deployment, "inspect", return_value=state),
        ):
            deployment.reset_scheduler()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM event_tracker").fetchone()[0], 0)

    def test_reset_refuses_running_or_unknown_caller_before_opening_database(self):
        path, connection = self.scheduler_database()
        # A common-parser component flag must not retarget this fixed-scope
        # operation, or accidentally authorize a reset of the wrong component.
        with patch.object(deployment, "reset_scheduler") as reset:
            for component, message in (("shakemap", "omit --component"), (None, "omit --config")):
                with self.subTest(component=component), self.assertRaisesRegex(deployment.DeploymentError, message):
                    deployment.dispatch(self.arguments("reset", component))
            reset.assert_not_called()

        cases = (
            {"State": {"Running": True, "Restarting": False, "Status": "running"}},
            {"State": {"Running": False, "Restarting": True, "Status": "restarting"}},
            {"State": {}},
        )
        for state in cases:
            with (
                self.subTest(state=state),
                patch.object(deployment, "run", return_value="pyfinder-docker\n"),
                patch.object(deployment, "inspect", return_value=state),
                patch.object(deployment.sqlite3, "connect") as connect,
            ):
                with self.assertRaises(deployment.DeploymentError):
                    deployment.reset_scheduler()
                connect.assert_not_called()
        with (
            patch.object(deployment, "run", side_effect=deployment.DeploymentError("Docker unavailable")),
            patch.object(deployment.sqlite3, "connect") as connect,
        ):
            with self.assertRaises(deployment.DeploymentError):
                deployment.reset_scheduler()
            connect.assert_not_called()
        self.assertTrue(path.is_file())
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM event_tracker").fetchone()[0], 4)

    def test_reset_refuses_redirected_database_or_sidecars(self):
        state = self.runtime / "pyfinder/state"
        state.mkdir(parents=True)
        database = state / "scheduled_queries.sqlite3"
        retained = self.root / "retained"
        retained.write_bytes(b"operator bytes")
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = Path(str(database) + suffix)
            path.symlink_to(retained)
            with (
                self.subTest(suffix=suffix),
                patch.object(deployment, "run", return_value=""),
                patch.object(deployment.sqlite3, "connect") as connect,
            ):
                with self.assertRaises(deployment.DeploymentError):
                    deployment.reset_scheduler()
                connect.assert_not_called()
            self.assertEqual(retained.read_bytes(), b"operator bytes")
            path.unlink()

    def test_reset_refuses_busy_writer_and_preserves_pending_rows(self):
        _path, connection = self.scheduler_database()
        connection.execute("BEGIN IMMEDIATE")
        try:
            with patch.object(deployment, "run", return_value=""):
                with self.assertRaisesRegex(deployment.DeploymentError, "busy"):
                    deployment.reset_scheduler()
        finally:
            connection.rollback()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM event_tracker").fetchone()[0], 4)

    def test_reset_refuses_trigger_that_could_delete_unrelated_state(self):
        _path, connection = self.scheduler_database()
        connection.execute(
            "CREATE TRIGGER unexpected_delete AFTER DELETE ON event_tracker "
            "BEGIN DELETE FROM alert_deliveries; END"
        )
        connection.commit()
        with patch.object(deployment, "run", return_value=""):
            with self.assertRaisesRegex(deployment.DeploymentError, "schema"):
                deployment.reset_scheduler()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM event_tracker").fetchone()[0], 4)
        self.assertEqual(connection.execute("SELECT * FROM alert_deliveries").fetchall(), [("preserved",)])

    def test_reset_shell_refuses_exported_component_before_python(self):
        # The fake interpreter only records arguments. Even the accepted branch
        # cannot import deployment code or touch an operator database.
        fake_environment = self.root / "fake-tools"
        fake_bin = fake_environment / "bin"
        fake_bin.mkdir(parents=True)
        record = self.root / "python-arguments"
        python = fake_bin / "python"
        python.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$RESET_TEST_RECORD"\n')
        python.chmod(0o755)
        environment = {
            **os.environ,
            "VIRTUAL_ENV": str(fake_environment),
            "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"],
            "RESET_TEST_RECORD": str(record),
            "COMPONENT": "",
        }
        helper = deployment.ROOT / "scripts/reset-deployment.sh"
        accepted = subprocess.run(
            ["bash", str(helper)], env=environment, capture_output=True, text=True,
        )
        self.assertEqual(accepted.returncode, 0)
        self.assertEqual(record.read_text().splitlines()[-1], "reset")
        record.unlink()

        environment["COMPONENT"] = "shakemap"
        refused = subprocess.run(
            ["bash", str(helper)], env=environment, capture_output=True, text=True,
        )
        self.assertEqual(refused.returncode, 2)
        self.assertFalse(record.exists())

    def test_reset_missing_database_creates_no_runtime_state(self):
        before = sorted(self.runtime.rglob("*"))
        with (
            patch.object(deployment, "run", return_value=""),
            patch.object(deployment.sqlite3, "connect") as connect,
        ):
            deployment.reset_scheduler()
            connect.assert_not_called()
        self.assertEqual(sorted(self.runtime.rglob("*")), before)

    def test_literal_repository_paths_and_consolidated_runtime_are_supported(self):
        self.assertEqual(deployment.load_settings(self.config), self.settings)

    def test_saved_automatic_input_is_translated_without_changing_the_file(self):
        original = self.config.read_text()
        for value in ("/home/sysop/runtime/shakemap/data/inputs", "/runtime/shakemap/data/inputs",
                      "/home/sysop/runtime/shakemap/data/inputs/",
                      "/home/sysop/runtime/shakemap/data/inputs/."):
            with self.subTest(value=value):
                saved = original + f"PYFINDER_SHAKEMAP_INPUT_DIRECTORY={value}\n"
                self.config.write_text(saved)
                settings = deployment.load_settings(self.config)
                self.assertEqual(deployment.environment(settings)["PYFINDER_SHAKEMAP_INPUT_DIRECTORY"],
                                 "/runtime/shakemap/data/inputs")
                self.assertEqual(self.config.read_text(), saved)
        for suffix in ("/other", "/../inputs"):
            self.config.write_text(original + "PYFINDER_SHAKEMAP_INPUT_DIRECTORY="
                                   + "/home/sysop/runtime/shakemap/data/inputs" + suffix + "\n")
            with self.subTest(suffix=suffix), self.assertRaises(deployment.DeploymentError):
                deployment.load_settings(self.config)

    def test_shell_injection_is_refused_without_execution(self):
        marker = self.root / "injected"
        for value in (f"$(touch {marker})", f"`touch {marker}`", "global;touch BAD", "global | cat"):
            with self.subTest(value=value):
                self.settings["PYFINDER_SHAKEMAP_URL"] = value
                self.write_config()
                with self.assertRaises(deployment.DeploymentError):
                    deployment.load_settings(self.config)
                self.assertFalse(marker.exists())

    def test_obsolete_saved_and_exported_selector_warn_without_changing_settings(self):
        marker = self.root / "must-not-be-created"
        self.config.write_text(
            self.config.read_text()
            + "PYFINDER_SHAKEMAP_CONFIGURATION=private-obsolete-value\n"
            + f"PYFINDER_SHAKEMAP_CONFIGURATION=$(touch {marker})\n"
        )
        warnings = []
        with patch.dict(os.environ, {
            "PYFINDER_SHAKEMAP_CONFIGURATION": "private-obsolete-value",
        }):
            settings = deployment.read_settings(
                self.config,
                warning_handler=warnings.append,
            )
            self.assertEqual(settings, self.settings)
            self.assertNotIn(
                "PYFINDER_SHAKEMAP_CONFIGURATION",
                deployment.environment(settings),
            )
        self.assertEqual(len(warnings), 2)
        self.assertIn("Environment", warnings[0])
        self.assertIn("Saved", warnings[1])
        self.assertNotIn("private-obsolete-value", " ".join(warnings))
        self.assertFalse(marker.exists())

        with patch("sys.stderr") as stderr:
            self.assertEqual(deployment.load_settings(self.config), self.settings)
        self.assertTrue(stderr.write.called)

        self.config.write_text(
            self.config.read_text().replace("SHAKEMAP_PORT=9010", "SHAKEMAP_PORT=invalid")
        )
        with patch("sys.stderr"), self.assertRaisesRegex(
            deployment.DeploymentError, "SHAKEMAP_PORT",
        ):
            deployment.load_settings(self.config)

    def test_unknown_duplicate_and_missing_keys_are_rejected(self):
        original = self.config.read_text()
        for text in (original + "UNKNOWN=x\n", original + "SHAKEMAP_PORT=9000\n",
                     original.replace("SHAKEMAP_PORT=9010\n", "")):
            self.config.write_text(text)
            with self.assertRaises(deployment.DeploymentError):
                deployment.load_settings(self.config)

    def test_credentials_are_rejected_without_echoing_them(self):
        self.settings["PYFINDER_SHAKEMAP_URL"] = "http://private-user:private-secret@example.test"
        self.write_config()
        with self.assertRaises(deployment.DeploymentError) as caught:
            deployment.load_settings(self.config)
        self.assertNotIn("private-user", str(caught.exception))
        self.assertNotIn("private-secret", str(caught.exception))

    def test_client_rejected_urls_fail_before_any_helper(self):
        for url in ("http://@host", "http://host:0", "http://host\\path", "http://host/\x7f"):
            self.settings["PYFINDER_SHAKEMAP_URL"] = url
            self.write_config()
            with self.subTest(url=url), patch.object(deployment, "run") as run:
                with self.assertRaises(deployment.DeploymentError):
                    deployment.dispatch(self.arguments("build", "shakemap"))
                run.assert_not_called()

    def test_setup_honors_alternate_configuration_destination(self):
        example = self.root / "deployment.env.example"
        example.write_text("example contents")
        alternate = self.root / "alternate.env"
        runtime = self.root / "runtime"
        with (
            patch.object(deployment, "ROOT", self.root),
            patch.object(deployment, "PYFINDER_RUNTIME", runtime),
            redirect_stderr(io.StringIO()) as output,
        ):
            deployment.setup(alternate)
        self.assertEqual(alternate.read_text(), "example contents")
        self.assertEqual(alternate.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.config.read_text().splitlines()[0],
                         "PYFINDER_REPOSITORY=" + str(self.pyfinder))
        self.assertIn(str(alternate), output.getvalue())
        self.assertNotIn("make build", output.getvalue())

    def test_setup_shows_manual_configuration_before_any_build(self):
        template = (deployment.ROOT / "deployment.env.example").read_bytes()
        (self.root / "deployment.env.example").write_bytes(template)
        self.config.unlink()
        # Running setup again before completing the fields must still explain
        # how to get the values. Neither invocation should run Docker.
        with patch.object(deployment, "run") as run:
            for attempt in range(2):
                with self.subTest(attempt=attempt):
                    code, output, steps = self.command("setup")
                    self.assertEqual(code, 0)
                    self.assertEqual(output, "")
                    connection = steps
                    for setting in ("PYFINDER_REPOSITORY", "SHAKEMAP_REPOSITORY",
                                    "PYFINDER_SHAKEMAP_URL", "PYFINDER_SHAKEMAP_ENABLED=false"):
                        self.assertIn(setting, connection)
                    lines = [line.strip() for line in connection.splitlines()]
                    self.assertIn("(cd ../pyfinder && pwd -P)", lines)
                    self.assertIn("(cd ../shakemap-docker && pwd -P)", lines)
                    self.assertIn("http://shakemap-docker:9010", connection)
                    self.assertIn("make install", lines)
                    self.assertEqual(self.config.read_bytes(), template)
            run.assert_not_called()

    def test_setup_preserves_enabled_settings_without_echoing_values_or_suggesting_first_build(self):
        self.settings.update(PYFINDER_SHAKEMAP_ENABLED="true", PYFINDER_SHAKEMAP_URL="http://service.test")
        self.write_config()
        before = self.config.read_bytes()
        code, output, steps = self.command("setup")
        self.assertEqual(code, 0)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertNotIn("service.test", output + steps)
        self.assertNotIn("make build", output + steps)
        self.assertNotIn("make install", output + steps)
        self.assertIn("docs/installation-and-operations.md", steps)

    def test_setup_filesystem_failures_are_actionable_without_tracebacks_or_repair(self):
        original = self.config.read_bytes()
        for method in ("is_symlink", "mkdir"):
            with (
                self.subTest(method=method),
                patch.object(Path, method, side_effect=PermissionError("private-error-detail")),
                patch.object(sys, "argv", ["deployment.py", "setup", "--config", str(self.config)]),
                redirect_stderr(io.StringIO()) as error,
                redirect_stdout(io.StringIO()),
            ):
                code = deployment.main()
            self.assertEqual(code, 1)
            self.assertIn(str(self.runtime), error.getvalue())
            self.assertIn("PermissionError", error.getvalue())
            self.assertNotIn("Traceback", error.getvalue())
            self.assertNotIn("private-error-detail", error.getvalue())
            self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_command_failures_name_executable_and_directory_without_private_arguments(self):
        missing = self.root / "missing-helper"
        cases = ((missing, self.root), (Path("/bin/sh"), self.root / "missing-directory"))
        for executable, directory in cases:
            with self.subTest(executable=executable), self.assertRaises(deployment.DeploymentError) as error:
                deployment.run([str(executable), "private-argument"], cwd=directory)
            self.assertIn(str(executable), str(error.exception))
            self.assertIn(str(directory), str(error.exception))
            self.assertNotIn("private-argument", str(error.exception))

        with self.assertRaises(deployment.DeploymentError) as error:
            deployment.run(["/bin/sh", "-c", "printf private-stderr >&2; exit 17"],
                           cwd=self.root, capture=True)
        self.assertIn("17", str(error.exception))
        self.assertNotIn("private-stderr", str(error.exception))

    def test_component_data_stays_on_stdout_and_failure_does_not_advance(self):
        for failure in (False, True):
            payload = json.dumps({"pinned_integrity_valid": not failure})

            def operation(*args, **kwargs):
                print(payload)
                print("child log", file=sys.stderr)
                if failure:
                    raise deployment.DeploymentError("safe failure")

            with self.subTest(failure=failure), patch.object(deployment, "run", side_effect=operation):
                code, output, steps = self.command("data", "--component", "shakemap", "--data-action", "validate")
                self.assertEqual(output, payload + "\n")
                self.assertEqual(code, 1 if failure else 0)
                header, result = steps.split("child log")
                self.assertNotIn("[OK]", header)
                self.assertEqual("[ERROR]" in result, failure)
                self.assertEqual("[OK]" in result, not failure)
                self.assertEqual("NEXT STEP" in result, not failure)
                self.assertEqual("make finalize COMPONENT=shakemap" in result, not failure)

    def test_installation_commands_point_to_the_next_action_without_executing_it(self):
        for arguments, executable, next_command in (
            (("build", "--component", "pyfinder"),
             "docker", "make build COMPONENT=shakemap"),
            (("build", "--component", "shakemap"),
             "build-shakemap-docker.sh", "make data"),
            (("data", "--component", "shakemap", "--data-action", "provision"),
             "manage-shakemap-data.sh", "make finalize COMPONENT=shakemap"),
            (("finalize", "--component", "shakemap"),
             "finalize-shakemap.sh", "make verify-image"),
            (("verify", "--live", "--component", "pyfinder"), "verify-pyfinder-image.sh",
             'make verify-caller'),
        ):
            with (self.subTest(arguments=arguments), patch.object(deployment, "check_ownership", return_value={}),
                  patch.object(deployment, "run", return_value="image-id") as run):
                code, output, steps = self.command(*arguments)
                self.assertEqual(code, 0)
                self.assertEqual(output, "")
                result, next_action = steps.split("NEXT STEP")
                self.assertIn("[OK]", result)
                self.assertIn(next_command, [line.strip() for line in next_action.splitlines()])
                self.assertNotIn("PYFINDER_SHAKEMAP_ENABLED=true", steps)
                # Finalization also makes a read-only local image query.
                actions = [call.args[0] for call in run.call_args_list
                           if call.args[0][:3] != ["docker", "image", "ls"]]
                self.assertEqual([Path(command[0]).name for command in actions], [executable])

    def test_alternate_settings_never_suggest_finalizing_with_the_default_file(self):
        alternate = self.root / "alternate.env"
        self.config.rename(alternate)
        with patch.object(deployment, "run") as run:
            code, _, steps = self.command("data", "--component", "shakemap", "--data-action",
                                          "validate", "--config", str(alternate))
        self.assertEqual(code, 0)
        run.assert_called_once()
        self.assertIn("--config", steps)
        self.assertNotIn("make finalize", steps)

    def test_finalization_never_recommends_a_rebuild_just_because_docker_is_unreachable(self):
        for status, command in ((1, "docker info"), (0, "make build COMPONENT=shakemap")):
            completed = subprocess.CompletedProcess([], status, stdout="")
            with self.subTest(status=status), patch.object(subprocess, "run", return_value=completed) as run:
                code, output, steps = self.command("finalize", "--component", "shakemap")
                self.assertEqual(code, 1)
                self.assertEqual(output, "")
                self.assertIn("[ERROR]", steps)
                self.assertNotIn("[OK]", steps)
                self.assertNotIn("make verify-image", steps)
                self.assertIn(command, [line.strip() for line in steps.splitlines()])
                self.assertEqual("make build" in steps, status == 0)
                run.assert_called_once()

    def test_unset_make_selectors_report_the_required_choice_before_loading_configuration(self):
        for arguments, option in (
            (("build", "--component", ""), "COMPONENT"),
            (("build", "--component", "invalid", "--component", "pyfinder"), "COMPONENT"),
            (("finalize", "--component", ""), "COMPONENT=shakemap"),
            (("data", "--component", "shakemap", "--data-action", ""), "DATA_ACTION"),
        ):
            with self.subTest(arguments=arguments), patch.object(deployment, "read_settings") as read:
                code, output, error = self.command(*arguments)
                read.assert_not_called()
                self.assertEqual(code, 2)
                self.assertEqual(output, "")
                self.assertIn("[ERROR]", error)
                self.assertIn(option, error)
                self.assertNotIn("[OK]", error)

    def test_unactivated_wrapper_explains_activation_before_any_workflow(self):
        environment = {**os.environ, "VIRTUAL_ENV": ""}
        result = subprocess.run(
            ["bash", str(deployment.ROOT / "scripts/setup-deployment.sh")],
            env=environment, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("source ", result.stderr)
        self.assertIn(".venv/bin/activate", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_portable_template_requires_paths_and_preserves_completed_setup(self):
        # Exercise the shipped template in a new temporary deployment, not the
        # operator checkout. Setup must work before its required paths are set.
        template = (deployment.ROOT / "deployment.env.example").read_text()
        (self.root / "deployment.env.example").write_text(template)
        destination = self.root / "first-setup.env"
        with patch.object(deployment, "ROOT", self.root):
            deployment.setup(destination)
            self.assertEqual(destination.read_text(), template)
            with self.assertRaisesRegex(deployment.DeploymentError, "PYFINDER_REPOSITORY"):
                deployment.load_settings(destination)

            completed = template
            for key in ("PYFINDER_REPOSITORY", "SHAKEMAP_REPOSITORY"):
                completed = completed.replace(key + "=\n", key + "=" + self.settings[key] + "\n")
            completed = completed.replace("PYFINDER_SHAKEMAP_URL=\n", "PYFINDER_SHAKEMAP_URL=http://service.example:9010\n")
            destination.write_text(completed)
            loaded = deployment.load_settings(destination)
            self.assertEqual(deployment.service_arguments(loaded)[:2], ["--runtime-root", str(self.runtime)])
            self.assertEqual(loaded["PYFINDER_SHAKEMAP_ENABLED"], "false")
            self.assertEqual(loaded["PYFINDER_ALERT_CONFIG"], "")

            deployment.setup(destination)
            self.assertEqual(destination.read_text(), completed)
            self.assertEqual(deployment.load_settings(destination), loaded)

    def test_invalid_scalars_are_rejected(self):
        for key, value in (("SHAKEMAP_PORT", "65536"), ("SHAKEMAP_MAX_CONCURRENT", "0"),
                           ("PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS", "nan"),
                           ("PYFINDER_SHAKEMAP_ENABLED", "yes"),
                           ("PYFINDER_SHAKEMAP_INPUT_DIRECTORY", "/wrong")):
            with self.subTest(key=key), patch.dict(self.settings, {key: value}):
                self.write_config()
                with self.assertRaises(deployment.DeploymentError):
                    deployment.load_settings(self.config)

    def test_unconfigured_operations_have_no_command_side_effects(self):
        self.runtime.rename(self.root / "unavailable-runtime")
        for action, component in (("start", "pyfinder"), ("start", "shakemap"),
                                  ("finalize", "shakemap"), ("verify", None)):
            with self.subTest(action=action, component=component), patch.object(deployment, "run") as run:
                with self.assertRaises(deployment.DeploymentError):
                    deployment.dispatch(self.arguments(action, component))
                run.assert_not_called()

    def test_mutating_component_selection_is_explicit(self):
        with patch.object(deployment, "run") as run:
            for action in ("build", "data", "finalize", "start", "stop"):
                with self.assertRaises(deployment.DeploymentError):
                    deployment.dispatch(self.arguments(action))
            run.assert_not_called()

    def test_component_helper_gets_owner_cwd_and_exact_flags(self):
        self.configure_service()
        recorder = self.root / "record"
        script = self.shakemap / "scripts/start-shakemap-docker.sh"
        script.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "$@" > "$RECORD_FILE"\n')
        script.chmod(0o755)
        with patch.dict(os.environ, {"RECORD_FILE": str(recorder)}):
            deployment.dispatch(self.arguments("start", "shakemap"))
        self.assertEqual(recorder.read_text().splitlines(),
                         [str(self.shakemap), "--runtime-root", str(self.runtime),
                          "--port", "9010", "--max-concurrent", "10"])

    def test_component_failure_propagates(self):
        script = self.shakemap / "scripts/build-shakemap-docker.sh"
        script.write_text("#!/bin/sh\nexit 17\n")
        script.chmod(0o755)
        with patch.object(deployment, "check_ownership", return_value={}), self.assertRaisesRegex(deployment.DeploymentError, "17"):
            deployment.dispatch(self.arguments("build", "shakemap"))

    def test_setup_preserves_local_configuration_and_runtime_contents(self):
        local = self.root / "deployment.env"
        existing = local.read_text()
        runtime = self.root / "runtime"
        state = runtime / "pyfinder/state"
        state.mkdir(parents=True)
        marker = state / "existing.sqlite"
        marker.write_bytes(b"existing operator bytes")

        # Setup owns only missing caller directories. Consolidated service data
        # and historical payloads must remain exactly as the operator left them.
        sibling_markers = []
        for name in ("shakemap/data/inputs", "install-dtgeo"):
            directory = runtime / name
            directory.mkdir(parents=True)
            sibling = directory / "retained"
            sibling.write_bytes(b"retained sibling bytes")
            sibling_markers.append(sibling)

        with patch.object(deployment, "ROOT", self.root), patch.object(deployment, "PYFINDER_RUNTIME", runtime):
            deployment.setup()
            deployment.setup()
        self.assertEqual(local.read_text(), existing)
        self.assertEqual(marker.read_bytes(), b"existing operator bytes")
        for sibling in sibling_markers:
            self.assertEqual(sibling.read_bytes(), b"retained sibling bytes")
        self.assertTrue((runtime / "pyfinder/runs").is_dir())

    def test_setup_refuses_symlink_without_modifying_target(self):
        runtime = self.root / "runtime-alias"
        runtime.symlink_to(self.runtime, target_is_directory=True)
        with patch.object(deployment, "ROOT", self.root), patch.object(deployment, "PYFINDER_RUNTIME", runtime):
            with self.assertRaises(deployment.DeploymentError):
                deployment.setup()
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_wrong_checkout_and_redirected_launcher_fail_before_setup_or_start(self):
        other = self.root.parent / "other checkout"
        other_source = other / "pyfinder"
        (other_source / "scripts").mkdir(parents=True)
        (other_source / "scripts/pyfinder").touch()
        launcher = self.pyfinder / "scripts/pyfinder"
        launcher.symlink_to(other_source / "scripts/pyfinder")
        self.settings.update(PYFINDER_SHAKEMAP_ENABLED="true", PYFINDER_SHAKEMAP_URL="http://service.test")
        for checkout in (other_source, self.pyfinder):
            self.settings["PYFINDER_REPOSITORY"] = str(checkout)
            self.write_config()
            before = self.config.read_bytes()
            for action, component in (("setup", None), ("start", "pyfinder"), ("start", "shakemap")):
                with (self.subTest(checkout=checkout, action=action, component=component),
                      patch.object(deployment, "run") as run,
                      patch.object(deployment, "get_json") as http,
                      self.assertRaisesRegex(deployment.DeploymentError, "launcher")):
                    deployment.dispatch(self.arguments(action, component))
                run.assert_not_called()
                http.assert_not_called()
                self.assertEqual(self.config.read_bytes(), before)
                self.assertEqual(list(self.runtime.iterdir()), [])
                self.assertFalse((other / "pyfinder-deploy").exists())

    def test_fresh_setup_refuses_renamed_deployment_before_initialization(self):
        alternate = self.root.parent / "other-deployment"
        alternate.mkdir()
        with (patch.object(deployment, "ROOT", alternate),
              patch.object(deployment, "PYFINDER_RUNTIME", alternate / "runtime"),
              self.assertRaises(deployment.DeploymentError)):
            deployment.setup()
        self.assertEqual(list(alternate.iterdir()), [])

    def test_status_and_stop_work_with_stale_paths(self):
        self.settings.update(PYFINDER_SHAKEMAP_INPUT_DIRECTORY="/old-inputs",
                             SHAKEMAP_RUNTIME_ROOT="/old-runtime",
                             PYFINDER_ALERT_CONFIG="/home/sysop/runtime/pyfinder/missing.json")
        self.write_config()
        self.runtime.rmdir()
        preserved = self.root / "previous-runtime"
        preserved.mkdir()
        self.runtime.symlink_to(preserved, target_is_directory=True)
        with patch.object(deployment, "run") as run:
            deployment.dispatch(self.arguments("status"))
            deployment.dispatch(self.arguments("stop", "pyfinder"))
            deployment.dispatch(self.arguments("stop", "shakemap"))
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands[0][:3], ["docker", "container", "ls"])
        self.assertEqual(commands[1], [str(self.pyfinder / "scripts/pyfinder"), "stop"])
        self.assertEqual(commands[2], [str(self.shakemap / "scripts/stop-shakemap-docker.sh")])
        self.assertTrue(self.runtime.is_symlink())
        self.assertEqual(list(preserved.iterdir()), [])

    def test_make_data_only_stages_replacements_when_explicitly_requested(self):
        # Exercise Make and the launcher, stopping at the grid helper before any download.
        (self.root / "scripts").mkdir()
        for name in ("Makefile", "scripts/deploy", "scripts/deployment.py"):
            shutil.copy(deployment.ROOT / name, self.root / name)
        helper = self.shakemap / "scripts/manage-shakemap-data.sh"
        helper.write_text('#!/bin/sh\nprintf "%s\\n" "$1"\n')
        helper.chmod(0o755)
        env = {"PATH": f"{sys.prefix}/bin:{os.environ['PATH']}", "VIRTUAL_ENV": sys.prefix}
        for options, expected in (([], "provision"), (["DATA_ACTION=stage"], "stage")):
            result = subprocess.run(["make", "data", *options], cwd=self.root, env=env,
                                    capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), expected)
        result = subprocess.run(["make", "data"], cwd=self.root, env={**env, "DATA_ACTION": "stage"},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_script_data_action_is_explicit_and_forwarded(self):
        self.configure_service()
        with patch.object(deployment, "helper") as helper:
            with self.assertRaises(deployment.DeploymentError):
                deployment.dispatch(self.arguments("data", "shakemap"))
            helper.assert_not_called()
            deployment.dispatch(self.arguments("data", "shakemap", data_action="validate"))
            self.assertEqual(helper.call_args.args[3], ["validate", "--runtime", str(self.runtime)])

    def test_read_only_verify_never_delegates_native_verification(self):
        with patch.object(deployment, "preflight") as preflight, patch.object(deployment, "helper") as helper:
            deployment.dispatch(self.arguments("verify"))
            preflight.assert_called_once()
            helper.assert_not_called()

    def test_live_verification_requires_explicit_component(self):
        with patch.object(deployment, "helper") as helper:
            with self.assertRaises(deployment.DeploymentError):
                deployment.dispatch(self.arguments("verify", live=True))
            helper.assert_not_called()
            deployment.dispatch(self.arguments("verify", "pyfinder", live=True))
            self.assertEqual(helper.call_args.args[2], "verify-pyfinder-image.sh")

    def test_enabled_start_uses_existing_single_bind_launcher(self):
        self.configure_service()
        self.settings.update(
            PYFINDER_SHAKEMAP_ENABLED="true",
            PYFINDER_SHAKEMAP_URL="http://service.test:9010",
        )
        self.write_config()
        with (patch.object(deployment, "inspect", side_effect=self.preflight_records()),
              patch.object(deployment, "run", return_value=json.dumps(
                  self.service_response("http://127.0.0.1:9010/config"))) as run,
              patch.object(deployment, "get_json", side_effect=self.service_response) as http,
              patch.object(deployment, "helper") as helper):
            code, output, steps = self.command("start", "--component", "pyfinder")
            self.assertEqual(code, 0)
            self.assertEqual(output, "")
            self.assertIn("make verify", [line.strip() for line in steps.splitlines()])
            self.assertEqual(run.call_args.args[0][:3], ["docker", "exec", "caller-id"])
            helper.assert_called_once_with(
                self.settings, "pyfinder", "pyfinder", ["continuous"]
            )
        self.assertEqual([call.args[0] for call in http.call_args_list],
                         ["http://127.0.0.1:9010/healthz", "http://127.0.0.1:9010/config"])

    def test_caller_start_requires_the_running_service_and_same_host_runtime(self):
        self.settings.update(PYFINDER_SHAKEMAP_ENABLED="true", PYFINDER_SHAKEMAP_URL="http://service.test")
        self.write_config()
        for defect in (
            "stopped", "old-target", "container-env", "host-env", "not-ready", "different-root",
            "missing-root", "image-id", "maximum", "binding", "published", "exposed", "unrelated",
        ):
            records = self.preflight_records()[:3]
            health = {"ready": True}
            config = self.service_response("http://127.0.0.1:9010/config")
            if defect == "stopped":
                records[1]["State"]["Running"] = False
            elif defect == "old-target":
                records[1]["Mounts"][0]["Destination"] = "/home/sysop/runtime"
            elif defect == "container-env":
                records[1]["Config"]["Env"][0] = "RUNTIME_ROOT=/home/sysop/runtime"
            elif defect == "host-env":
                records[1]["Config"]["Env"][1] = "SHAKEMAP_SHARED_RUNTIME_ROOT=/runtime"
            elif defect == "binding":
                records[1]["HostConfig"]["PortBindings"]["9010/tcp"][0]["HostPort"] = "19010"
            elif defect == "published":
                records[1]["NetworkSettings"]["Ports"]["9010/tcp"][0]["HostPort"] = "19010"
            elif defect == "exposed":
                records[1]["NetworkSettings"]["Ports"]["9010/tcp"][0]["HostIp"] = "0.0.0.0"
            elif defect == "unrelated":
                records[2]["Containers"]["other-id"] = {"Name": "other"}
            elif defect == "image-id":
                config["identity"]["deployment"]["image_id"] = "other-service"
            elif defect == "maximum":
                config["maximum_running"] = 1
            elif defect == "not-ready":
                health["ready"] = False
            elif defect == "different-root":
                config["shared_service_root"] = "/runtime/shakemap"
            else:
                del config["shared_service_root"]
            with (self.subTest(defect=defect),
                  patch.object(deployment, "inspect", side_effect=records),
                  patch.object(deployment, "get_json", side_effect=[health, config]),
                  patch.object(deployment, "helper") as helper,
                  self.assertRaises(deployment.DeploymentError)):
                deployment.dispatch(self.arguments("start", "pyfinder"))
            helper.assert_not_called()

    def test_disabled_caller_start_is_refused_before_commands(self):
        self.configure_service()
        with patch.object(deployment, "run") as run:
            with self.assertRaisesRegex(deployment.DeploymentError, "PYFINDER_SHAKEMAP_ENABLED"):
                deployment.dispatch(self.arguments("start", "pyfinder"))
            run.assert_not_called()

    def test_invalid_host_paths_are_rejected_before_any_component_command(self):
        external = self.root / "old-development-runtime"
        external.mkdir()
        self.settings["SHAKEMAP_RUNTIME_ROOT"] = str(external)
        self.write_config()
        with patch.object(deployment, "run") as run:
            with self.assertRaisesRegex(deployment.DeploymentError, "SHAKEMAP_RUNTIME_ROOT"):
                deployment.dispatch(self.arguments("start", "shakemap"))
            run.assert_not_called()
        self.assertEqual(list(external.iterdir()), [])

        del self.settings["SHAKEMAP_RUNTIME_ROOT"]
        self.write_config()
        with (
            patch.object(Path, "resolve", side_effect=PermissionError("private-filesystem-detail")),
            patch.object(deployment, "run") as run,
            self.assertRaises(deployment.DeploymentError) as error,
        ):
            deployment.dispatch(self.arguments("start", "shakemap"))
        self.assertIn(str(self.pyfinder), str(error.exception))
        self.assertIn("PermissionError", str(error.exception))
        self.assertNotIn("private-filesystem-detail", str(error.exception))
        run.assert_not_called()

    def test_environment_has_only_reviewed_adapter_settings(self):
        self.configure_service()
        with patch.dict(os.environ, {"PYFINDER_SHAKEMAP_ENABLED": "true",
                                     "SHAKEMAP_SHARED_RUNTIME_ROOT": "/ambient",
                                     "PYFINDER_SHAKEMAP_INPUT_HOST_DIRECTORY": "/unreviewed"}):
            environment = deployment.environment(self.settings)
        self.assertEqual(environment["PYFINDER_SHAKEMAP_ENABLED"], "false")
        self.assertEqual(environment["SHAKEMAP_SHARED_RUNTIME_ROOT"], str(self.runtime))
        self.assertNotIn("PYFINDER_SHAKEMAP_INPUT_HOST_DIRECTORY", environment)

    def test_optional_email_path_preserves_legacy_or_explicit_disabled_selection(self):
        self.assertNotIn("PYFINDER_ALERT_CONFIG", deployment.load_settings(self.config))
        with patch.dict(os.environ, {"PYFINDER_ALERT_CONFIG": "/ambient/private"}):
            self.assertNotIn("PYFINDER_ALERT_CONFIG", deployment.environment(self.settings))
        self.settings["PYFINDER_ALERT_CONFIG"] = ""
        self.write_config()
        loaded = deployment.load_settings(self.config)
        self.assertEqual(deployment.environment(loaded)["PYFINDER_ALERT_CONFIG"], "")

    def test_email_path_uses_existing_parent_mount_without_reading_secrets(self):
        target = self.runtime / "pyfinder/config/email.json"
        target.parent.mkdir(parents=True)
        target.write_text("deliberately not parsed by deployment")
        for root in ("/runtime", "/home/sysop/runtime"):
            self.settings["PYFINDER_ALERT_CONFIG"] = root + "/pyfinder/config/email.json"
            self.write_config()
            original = self.config.read_bytes()
            loaded = deployment.load_settings(self.config)
            self.assertEqual(deployment.environment(loaded)["PYFINDER_ALERT_CONFIG"],
                             "/runtime/pyfinder/config/email.json")
            self.assertEqual(self.config.read_bytes(), original)
        (target.parent / "alias.json").symlink_to(target)
        for value in ("relative.json", "/outside/email.json", "/home/sysop/runtime/pyfinder/../secret",
                      "/home/sysop/runtime/pyfinder/missing.json", "/home/sysop/runtime/pyfinder/config/alias.json",
                      "/runtime/pyfinder/config/alias.json", "/runtime/pyfinder/../secret"):
            self.settings["PYFINDER_ALERT_CONFIG"] = value
            self.write_config()
            with self.assertRaises(deployment.DeploymentError):
                deployment.load_settings(self.config)

    def test_read_only_http_json(self):
        paths = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ready": true}')

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            result = deployment.get_json(f"http://127.0.0.1:{server.server_port}/healthz")
        finally:
            server.shutdown()
            worker.join()
            server.server_close()
        self.assertEqual(result, {"ready": True})
        self.assertEqual(paths, ["/healthz"])

    def preflight_records(self):
        """Describe exact consolidated mounts without contacting Docker."""
        self.configure_service()
        for name in ("state", "logs", "runs", "playbacks"):
            (self.runtime / "pyfinder" / name).mkdir(parents=True, exist_ok=True)

        parent = {"Type": "bind", "Source": str(self.runtime),
                  "Destination": "/runtime", "RW": True}
        port = self.settings["SHAKEMAP_PORT"]
        maximum = self.settings["SHAKEMAP_MAX_CONCURRENT"]
        service = {
            "Id": "service-id",
            "Image": "image-id",
            "Mounts": [parent.copy()],
            "State": {"Running": True},
            "Config": {"Env": ["RUNTIME_ROOT=/runtime", f"SHAKEMAP_SHARED_RUNTIME_ROOT={self.runtime}",
                               "SHAKEMAP_IMAGE_ID=image-id", f"SHAKEMAP_MAX_CONCURRENT={maximum}"]},
            "HostConfig": {"NetworkMode": "pyfinder-shakemap",
                           "PortBindings": {"9010/tcp": [{"HostIp": "127.0.0.1", "HostPort": port}]}},
            "NetworkSettings": {"Networks": {"pyfinder-shakemap": {}},
                                "Ports": {"9010/tcp": [{"HostIp": "127.0.0.1", "HostPort": port}]}},
        }
        for name in ("global", "regional", "test"):
            service["Mounts"].append({
                "Type": "bind", "Source": str(self.runtime / "shakemap/data" / name),
                "Destination": f"/runtime/shakemap/data/{name}", "RW": False,
            })
        caller_settings = self.settings | {"PYFINDER_SHAKEMAP_INPUT_DIRECTORY": deployment.INPUT_TARGET}
        caller = {
            "Id": "caller-id",
            "HostConfig": {"NetworkMode": "pyfinder-shakemap"},
            "NetworkSettings": {"Networks": {"pyfinder-shakemap": {}}},
            "Image": "image-id",
            "Mounts": [parent.copy()],
            "State": {"Running": True},
            "Config": {
                "Env": [f"{key}={caller_settings[key]}" for key in deployment.APPLICATION_KEYS],
            },
        }
        if self.settings["PYFINDER_SHAKEMAP_ENABLED"] == "true":
            caller["Config"]["Env"].append(f"SHAKEMAP_SHARED_RUNTIME_ROOT={self.runtime}")
        bridge = {"Driver": "bridge", "Internal": False, "Labels": {"pyfinder-shakemap": "true"},
                  "Containers": {"service-id": {"Name": "shakemap-docker"},
                                 "caller-id": {"Name": "pyfinder-docker"}}}
        return [{"Id": "image-id"}, service, bridge, {"Id": "image-id"}, caller]

    def service_response(self, url):
        endpoint = "http://127.0.0.1:" + self.settings["SHAKEMAP_PORT"]
        return {
            endpoint + "/healthz": {"ready": True},
            endpoint + "/config": {
                "shared_service_root": str(self.runtime / "shakemap"),
                "identity": {"deployment": {"image_id": "image-id"}},
                "maximum_running": int(self.settings["SHAKEMAP_MAX_CONCURRENT"]),
            },
            endpoint + "/configurations": {"configurations": ["global"]},
        }[url]

    def check_preflight(self, records):
        with patch.object(deployment, "get_json", side_effect=self.service_response), \
                patch.object(deployment, "inspect", side_effect=records), \
                patch.object(deployment, "helper") as helper:
            try:
                deployment.preflight(self.settings)
            finally:
                helper.assert_not_called()

    def test_preflight_accepts_enabled_caller_with_only_common_parent_bind(self):
        self.settings["PYFINDER_SHAKEMAP_ENABLED"] = "true"
        self.write_config()
        with (
            patch.object(deployment, "inspect", side_effect=self.preflight_records()),
            patch.object(deployment, "get_json", side_effect=self.service_response) as http,
            patch.object(deployment, "run", return_value=json.dumps(
                self.service_response("http://127.0.0.1:9010/config"))) as run,
        ):
            code, output, steps = self.command("verify")
            self.assertEqual(code, 0)
            self.assertEqual(output, "")
            self.assertIn("tail -n 50 runtime/pyfinder/logs/continuous/seismiclistener.log",
                          [line.strip() for line in steps.splitlines()])
            self.assertEqual([call.args[0] for call in http.call_args_list],
                             ["http://127.0.0.1:9010/" + path for path in ("healthz", "config", "configurations")])
            self.assertEqual(run.call_args.args[0][:3], ["docker", "exec", "caller-id"])

    def test_host_health_cannot_mask_wrong_service_inside_pyfinder(self):
        self.settings["PYFINDER_SHAKEMAP_ENABLED"] = "true"
        response = self.service_response("http://127.0.0.1:9010/config")
        response["identity"]["deployment"]["image_id"] = "unrelated"
        with patch.object(deployment, "run", return_value=json.dumps(response)), self.assertRaises(deployment.DeploymentError):
            self.check_preflight(self.preflight_records())

    def test_old_public_binding_can_only_be_used_for_draining(self):
        records = self.preflight_records()[:2]
        service = records[1]
        service["HostConfig"]["NetworkMode"] = "default"
        service["HostConfig"]["PortBindings"]["9010/tcp"][0]["HostIp"] = ""
        service["NetworkSettings"]["Networks"] = {"bridge": {}}
        service["NetworkSettings"]["Ports"]["9010/tcp"][0]["HostIp"] = "0.0.0.0"
        with (patch.object(deployment, "inspect", side_effect=records * 2),
              patch.object(deployment, "get_json", side_effect=self.service_response)):
            with self.assertRaises(deployment.DeploymentError):
                deployment.require_shakemap(self.settings)
            self.assertEqual(deployment.require_shakemap(self.settings, for_stop=True)[0],
                             "http://127.0.0.1:9010")

    def test_preflight_uses_configured_host_port_and_concurrency(self):
        self.settings.update(SHAKEMAP_PORT="19010", SHAKEMAP_MAX_CONCURRENT="2")
        self.check_preflight(self.preflight_records())

    def test_preflight_rejects_wrong_source_extra_bind_or_writable_service_data(self):
        for defect in ("source", "old-target", "extra-input", "service-data-rw", "missing-overlay"):
            records = self.preflight_records()
            service, caller = records[1], records[4]
            if defect == "source":
                caller["Mounts"][0]["Source"] = str(self.root / "old-runtime")
            elif defect == "old-target":
                caller["Mounts"][0]["Destination"] = "/home/sysop/runtime"
            elif defect == "extra-input":
                caller["Mounts"].append({
                    "Type": "bind", "Source": str(self.runtime / "shakemap/data/inputs"),
                    "Destination": deployment.INPUT_TARGET, "RW": True,
                })
            elif defect == "service-data-rw":
                service["Mounts"][1]["RW"] = True
            else:
                service["Mounts"].pop()
            with self.subTest(defect=defect), self.assertRaisesRegex(
                deployment.DeploymentError, "mounts"
            ):
                self.check_preflight(records)

    def test_preflight_rejects_stopped_containers_without_lifecycle_mutation(self):
        # A healthy HTTP response can outlive or come from another container.
        # Require the inspected canonical owner itself to be running as well.
        for index, name in ((1, "shakemap-docker"), (4, "pyfinder-docker")):
            records = self.preflight_records()
            records[index]["State"]["Running"] = False
            with self.subTest(container=name), patch.object(deployment, "run") as run:
                with self.assertRaisesRegex(
                    deployment.DeploymentError, name + ": canonical container is not running"
                ):
                    self.check_preflight(records)
                run.assert_not_called()

    def test_preflight_refuses_stale_image_without_lifecycle_mutation(self):
        records = self.preflight_records()
        records[4]["Image"] = "old-image"
        with self.assertRaisesRegex(deployment.DeploymentError, "stale image"):
            self.check_preflight(records)


if __name__ == "__main__":
    unittest.main()
