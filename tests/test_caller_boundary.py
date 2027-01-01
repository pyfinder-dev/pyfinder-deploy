"""Offline finite-caller tests; Docker and operational data are never used."""

import ast
from copy import deepcopy
import importlib
import io
from contextlib import redirect_stderr, redirect_stdout
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import verify_caller_boundary as probe
finally:
    sys.path.pop(0)


IMAGE_ID = "sha256:" + "a" * 64
SERVICE_IMAGE_ID = "sha256:" + "b" * 64
CONTAINER_ID = "b" * 64


class CallerBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.runtime = self.root / "runtime"
        self.inputs = self.runtime / "shakemap/data/inputs"
        self.inputs.mkdir(parents=True)
        self.source = self.root / "source"
        # An installed-image check does not need checkout Python files. Keeping
        # this directory empty catches accidental reads of local application code.
        self.source.mkdir()
        runtime_patch = patch.object(probe.deployment, "PYFINDER_RUNTIME", self.runtime)
        runtime_patch.start()
        self.addCleanup(runtime_patch.stop)
        service = patch.object(probe.deployment, "require_shakemap_container", return_value=SERVICE_IMAGE_ID)
        self.service_check = service.start()
        self.addCleanup(service.stop)
        self.settings = {
            "PYFINDER_REPOSITORY": str(self.source),
            "SHAKEMAP_PORT": "9010", "SHAKEMAP_MAX_CONCURRENT": "3",
            "PYFINDER_SHAKEMAP_ENABLED": "false",
            "PYFINDER_SHAKEMAP_URL": "http://service.test:9010",
            "PYFINDER_SHAKEMAP_REQUEST_TIMEOUT_SECONDS": "30",
            "PYFINDER_SHAKEMAP_OVERWRITE": "true",
        }
        self.evidence = self.root / "evidence"
        self.calls = []
        self.exists = False
        self.owner = probe.OWNER
        self.behavior = "success"
        self.calculation = {"classification": "NATIVE_TERMINAL", "outcome": "SUCCESS"}
        self.image = {
            "Id": IMAGE_ID, "Os": "linux", "Architecture": "amd64",
            "Config": {
                "User": "1000:1000",
                "Entrypoint": ["/usr/local/bin/pyfinder-entrypoint"],
                "Cmd": ["continuous"],
                "Labels": {"org.opencontainers.image.base.name": probe.BASE,
                           "io.pyfinder.python.version": "3.12.13"},
            },
        }

    def command(self, arguments, **options):
        """Simulate only the exact Docker calls this bounded probe may use."""
        self.calls.append((arguments, options))
        result = lambda text="", code=0: SimpleNamespace(stdout=text, stderr="", returncode=code)
        if arguments[1:3] == ["container", "ls"]:
            return result(probe.CONTAINER if self.exists else "")
        if arguments[1:3] == ["image", "inspect"]:
            return result(json.dumps([self.image]))
        if arguments[1:3] == ["container", "inspect"]:
            return result(f"{CONTAINER_ID}|{self.owner}")
        if arguments[1:3] == ["container", "rm"]:
            self.assertEqual(arguments[-1], CONTAINER_ID)
            self.exists = False
            return result()
        self.assertEqual(arguments[1], "run")
        cid = Path(arguments[arguments.index("--cidfile") + 1])
        cid.write_text(CONTAINER_ID)
        # Read context as literal AST data, never execute the container script.
        tree = ast.parse(options["input"])
        assignment, = (
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "context"
        )
        self.assertIsInstance(assignment.value, ast.Call)
        self.assertEqual(ast.unparse(assignment.value.func), "json.loads")
        self.assertFalse(assignment.value.keywords)
        argument, = assignment.value.args
        context = json.loads(ast.literal_eval(argument))
        self.context = context
        self.assertEqual((self.inputs / context["host_marker"]).read_text(), context["nonce"])
        (self.inputs / context["caller_marker"]).write_text(context["nonce"])
        if self.behavior == "timeout":
            self.exists = True
            raise subprocess.TimeoutExpired(arguments, options["timeout"])
        if self.behavior == "failure":
            return result("finite failure", 9)
        returned = {"installed_modules": {
            name: "/installed/site-packages/pyfinder/" + name.replace(".", "/") + ".py"
            for name in context["modules"]
        }}
        returned["service"] = {
            "shared_service_root": str(self.runtime / "shakemap"),
            "image_id": IMAGE_ID if self.behavior == "other-service" else SERVICE_IMAGE_ID,
            "maximum_running": 3,
        }
        if "calculation_fixture" in context:
            returned["calculation"] = self.calculation
        return result("PYFINDER_CALLER_PROBE=" + json.dumps(returned))

    def verify(self):
        with patch.object(probe, "command", side_effect=self.command):
            return probe.verify(self.settings, self.evidence)

    def run_cli(self, *options):
        with (
            patch.object(sys, "argv", ["verify-caller", "--evidence", str(self.evidence), *options]),
            patch.object(probe.deployment, "load_settings", return_value=self.settings),
            patch.object(probe, "command", side_effect=self.command),
            redirect_stderr(io.StringIO()) as error,
            redirect_stdout(io.StringIO()) as output,
        ):
            code = probe.main()
        return code, output.getvalue(), error.getvalue()

    def test_verified_connection_hands_off_to_check_only(self):
        code, output, guidance = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("[OK]", output)
        self.assertIn(str(self.evidence), output)
        self.assertIn("BLOCKED", guidance)
        self.assertIn("make check", [line.strip() for line in guidance.splitlines()])
        self.assertNotIn("make start", output + guidance)

    def test_failed_connection_reports_recovery_without_success_handoff(self):
        self.behavior = "failure"
        code, output, guidance = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("[ERROR]", guidance)
        self.assertIn("summary.json", guidance)
        self.assertIn(str(self.evidence), guidance)
        self.assertNotIn("[OK]", output + guidance)
        self.assertNotIn("make check", output + guidance)

    def test_alternate_settings_are_kept_for_the_next_check(self):
        code, _, guidance = self.run_cli("--config", str(self.root / "another.env"))
        self.assertEqual(code, 0)
        self.assertIn("--config", guidance)
        self.assertNotIn("make check", guidance)

    def test_success_pins_image_and_checks_real_shared_marker_without_source_mount(self):
        self.assertEqual(list(self.source.iterdir()), [])
        result = self.verify()
        self.assertEqual(list(self.source.iterdir()), [])
        arguments, options = next(call for call in self.calls if call[0][1] == "run")
        self.assertEqual(arguments[-3:], [IMAGE_ID, "-I", "-"])
        self.assertEqual(arguments[arguments.index("--name") + 1], "pyfinder-docker")
        self.assertEqual(arguments[arguments.index("--network") + 1], "pyfinder-shakemap")
        self.assertEqual(arguments[arguments.index("--user") + 1], "1000:1000")
        self.assertEqual(arguments[arguments.index("--entrypoint") + 1], probe.PYTHON)
        self.assertEqual(arguments.count("--mount"), 1)
        self.assertEqual(arguments[arguments.index("--mount") + 1],
                         f"type=bind,source={self.runtime},target=/runtime")
        self.service_check.assert_called_once_with(self.settings)
        self.assertEqual(self.context["service"]["shared_service_root"], str(self.runtime / "shakemap"))
        self.assertEqual(options["env"]["PYFINDER_SHAKEMAP_INPUT_DIRECTORY"], "/runtime/shakemap/data/inputs")
        self.assertNotIn(str(self.source), arguments)
        self.assertEqual(options["timeout"], 120)
        self.assertEqual(options["env"]["PYFINDER_SHAKEMAP_ENABLED"], "false")
        self.assertEqual(set(result["installed_modules"]), set(probe.MODULES))
        self.assertTrue(result["host_shared_bytes_verified"])
        self.assertEqual(list(self.inputs.iterdir()), [])
        self.assertTrue(json.loads((self.evidence / "summary.json").read_text())["passed"])
        self.assertEqual(self.evidence.stat().st_mode & 0o777, 0o700)

    def test_shared_markers_do_not_excuse_a_different_service_image(self):
        self.behavior = "other-service"
        with self.assertRaises(probe.deployment.DeploymentError):
            self.verify()
        self.assertFalse(json.loads((self.evidence / "summary.json").read_text())["passed"])
        self.assertEqual(list(self.inputs.iterdir()), [])

    def installed_origins(self, package, names, modules):
        # Execute the actual small import guard embedded in the container probe,
        # with imported modules supplied by a confined test double.
        function = next(node for node in ast.parse(probe.CONTAINER_PROBE).body
                        if isinstance(node, ast.FunctionDef) and node.name == "installed_module_origins")
        namespace = {"Path": Path, "importlib": importlib}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "container-probe", "exec"), namespace)
        with patch.object(importlib, "import_module", side_effect=modules):
            return namespace["installed_module_origins"](package, names)

    def test_import_guard_accepts_installed_modules_and_reports_origins(self):
        package = self.root / "site-packages/pyfinder"
        source = package / "cli.py"
        result = self.installed_origins(package, ["cli"], [SimpleNamespace(__file__=str(source))])
        self.assertEqual(result, {"cli": str(source)})

    def test_import_guard_rejects_source_overlay_and_escaped_module(self):
        package = self.root / "site-packages/pyfinder"
        with self.assertRaisesRegex(AssertionError, "not normally installed"):
            self.installed_origins(self.source / "pyfinder", ["cli"], [])
        with self.assertRaisesRegex(AssertionError, "outside installed package"):
            self.installed_origins(package, ["cli"], [SimpleNamespace(__file__=str(self.source / "cli.py"))])

    def test_missing_installed_capability_fails_without_checkout_fallback(self):
        package = self.root / "site-packages/pyfinder"
        with self.assertRaises(ModuleNotFoundError):
            self.installed_origins(package, ["cli"], ModuleNotFoundError("missing installed module"))

    def test_canonical_collision_never_launches_or_creates_evidence(self):
        self.exists = True
        with self.assertRaisesRegex(probe.deployment.DeploymentError, "exists"):
            self.verify()
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.evidence.exists())
        self.assertEqual(list(self.inputs.iterdir()), [])

    def test_invalid_image_identity_or_command_is_rejected(self):
        original = deepcopy(self.image)
        for defect in ("id", "entrypoint", "base"):
            self.image = deepcopy(original)
            if defect == "id":
                self.image["Id"] = "mutable-tag"
            elif defect == "entrypoint":
                self.image["Config"]["Entrypoint"] = ["unsafe"]
            else:
                self.image["Config"]["Labels"]["org.opencontainers.image.base.name"] = "other-base"
            with self.subTest(defect=defect), self.assertRaises(probe.deployment.DeploymentError):
                self.verify()
            self.assertFalse(self.evidence.exists())
            self.assertFalse(any(call[0][1] == "run" for call in self.calls))

    def test_timeout_removes_only_owned_container_and_probe_markers(self):
        self.behavior = "timeout"
        with self.assertRaises(subprocess.TimeoutExpired):
            self.verify()
        removals = [call[0] for call in self.calls if call[0][1:3] == ["container", "rm"]]
        self.assertEqual(removals, [["docker", "container", "rm", "--force", CONTAINER_ID]])
        self.assertEqual(list(self.inputs.iterdir()), [])
        self.assertFalse(json.loads((self.evidence / "summary.json").read_text())["passed"])

    def test_timeout_never_removes_a_container_with_changed_owner(self):
        self.behavior = "timeout"
        self.owner = "another-owner"
        with self.assertRaises(subprocess.TimeoutExpired) as error:
            self.verify()
        self.assertFalse(any(call[0][1:3] == ["container", "rm"] for call in self.calls))
        self.assertTrue(self.exists)
        self.assertIn("ownership differs", " ".join(error.exception.__notes__))
        report = json.loads((self.evidence / "summary.json").read_text())
        self.assertEqual(report["failure"]["type"], "TimeoutExpired")
        self.assertIn("120 second", report["failure"]["phase"])
        self.assertIn("ownership differs", report["cleanup_errors"][0])

    def test_failed_finite_process_is_not_reported_as_success(self):
        self.behavior = "failure"
        with self.assertRaisesRegex(probe.deployment.DeploymentError, "exited 9"):
            self.verify()
        self.assertEqual(list(self.inputs.iterdir()), [])
        self.assertFalse(json.loads((self.evidence / "summary.json").read_text())["passed"])

    def test_existing_marker_is_preserved_even_if_its_contents_match(self):
        nonce = "c" * 32
        marker = self.inputs / (".pyfinder-boundary-" + nonce + "-host")
        marker.write_text(nonce)
        with patch.object(probe, "uuid4", return_value=SimpleNamespace(hex=nonce)):
            with self.assertRaises(FileExistsError):
                self.verify()
        self.assertEqual(marker.read_text(), nonce)
        self.assertFalse(any(call[0][1] == "run" for call in self.calls))

    def test_changed_marker_cleanup_is_refused(self):
        marker = self.inputs / "changed"
        marker.write_text("unrelated data")
        with self.assertRaisesRegex(probe.deployment.DeploymentError, "ownership changed"):
            probe.cleanup_marker(marker, "our nonce")
        self.assertEqual(marker.read_text(), "unrelated data")

    def test_evidence_cannot_reuse_or_write_into_runtime(self):
        for target in (self.runtime / "evidence", self.root):
            self.evidence = target
            with self.subTest(target=target), self.assertRaises(probe.deployment.DeploymentError):
                self.verify()
        self.assertEqual(self.calls, [])

    def test_missing_evidence_parent_names_required_directory_before_probe(self):
        self.evidence = self.root / "missing-parent/evidence"
        with self.assertRaises(probe.deployment.DeploymentError) as error:
            self.verify()
        self.assertIn(str(self.evidence.parent), str(error.exception))
        self.assertIn("no probe evidence was created", str(error.exception))
        self.assertEqual(self.calls, [])
        self.assertFalse(self.evidence.parent.exists())

    def test_unreadable_or_malformed_fixture_fails_before_evidence_or_container(self):
        fixture = self.root / "fixture.json"
        for contents in (None, b"not-json-private-content", b"\xff"):
            if contents is not None:
                fixture.write_bytes(contents)
            with (
                self.subTest(contents=contents),
                patch.object(sys, "argv", ["verify-caller", "--evidence", str(self.evidence),
                                          "--calculation-fixture", str(fixture),
                                          "--event-id", "pyfinder-verification-example_t00000"]),
                patch.object(probe, "verify") as verify,
                redirect_stderr(io.StringIO()) as error,
                redirect_stdout(io.StringIO()) as output,
            ):
                code = probe.main()
            self.assertEqual(code, 1)
            self.assertIn(str(fixture), error.getvalue())
            self.assertNotIn("not-json-private-content", error.getvalue())
            self.assertNotIn("Traceback", error.getvalue())
            self.assertEqual(output.getvalue(), "")
            verify.assert_not_called()
            self.assertFalse(self.evidence.exists())

    def prepare_native(self):
        from test_calculation_fixture import FIXTURE, EVENT_ID
        (self.runtime / "pyfinder/playbacks").mkdir(parents=True)
        return deepcopy(FIXTURE), EVENT_ID

    def test_explicit_native_mode_reuses_single_mount_and_preserves_expected_failure(self):
        fixture, event_id = self.prepare_native()
        fixture["configuration"] = "france"
        self.calculation["outcome"] = "FAILED"
        with patch.object(probe, "command", side_effect=self.command):
            result = probe.verify(self.settings, self.evidence, fixture=fixture,
                                  event_id=event_id, expected_outcome="FAILED")
        arguments, options = next(call for call in self.calls if call[0][1] == "run")
        self.assertEqual(options["timeout"], 780)
        self.assertEqual(arguments.count("--mount"), 1)
        self.assertEqual(self.context["calculation_fixture"]["configuration"], "france")
        self.assertEqual(self.context["calculation_workspace"],
                         f"/runtime/pyfinder/playbacks/{event_id}/shakemap-verification")
        self.assertEqual(result["calculation"]["outcome"], "FAILED")
        self.assertEqual(len(result["installed_modules"]), len(probe.MODULES) + 2)

    def test_matched_synthetic_failure_does_not_prompt_live_startup(self):
        fixture, event_id = self.prepare_native()
        path = self.root / "fixture.json"
        path.write_text(json.dumps(fixture))
        self.calculation["outcome"] = "FAILED"
        code, output, guidance = self.run_cli(
            "--calculation-fixture", str(path), "--event-id", event_id, "--expect-native", "FAILED"
        )
        self.assertEqual(code, 0)
        self.assertIn("FAILED", output)
        self.assertNotIn("make check", output + guidance)
        self.assertNotIn("make start", output + guidance)

    def test_mismatched_calculation_outcome_requires_review_and_a_new_id(self):
        fixture, event_id = self.prepare_native()
        path = self.root / "fixture.json"
        path.write_text(json.dumps(fixture))
        self.calculation["outcome"] = "FAILED"
        code, output, guidance = self.run_cli(
            "--calculation-fixture", str(path), "--event-id", event_id
        )
        self.assertEqual(code, 1)
        self.assertIn("--event-id", guidance)
        self.assertNotIn("[OK]", output + guidance)
        self.assertTrue((self.evidence / "summary.json").is_file())

    def test_harness_failure_never_passes_expected_native_failure(self):
        fixture, event_id = self.prepare_native()
        self.calculation = {"classification": "HARNESS_FAILED", "outcome": "FAILED"}
        with patch.object(probe, "command", side_effect=self.command):
            with self.assertRaisesRegex(probe.deployment.DeploymentError, "validated terminal evidence"):
                probe.verify(self.settings, self.evidence, fixture=fixture,
                             event_id=event_id, expected_outcome="FAILED")
        report = json.loads((self.evidence / "summary.json").read_text())
        self.assertFalse(report["passed"])
        self.assertEqual(report["result"]["calculation"]["outcome"], "FAILED")

    def test_existing_native_workspace_is_refused_before_docker(self):
        fixture, event_id = self.prepare_native()
        existing = self.runtime / "pyfinder/playbacks" / event_id
        existing.mkdir()
        with patch.object(probe, "command", side_effect=self.command):
            with self.assertRaisesRegex(probe.deployment.DeploymentError, "workspace already exists"):
                probe.verify(self.settings, self.evidence, fixture=fixture, event_id=event_id)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.evidence.exists())

    def test_enabled_settings_are_rejected_without_docker_calls(self):
        self.settings["PYFINDER_SHAKEMAP_ENABLED"] = "true"
        with self.assertRaisesRegex(probe.deployment.DeploymentError, "disabled"):
            self.verify()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
