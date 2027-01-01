"""Guided commands with real temporary settings, isolated from Docker and the network."""

from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import workflow as w
finally:
    sys.path.pop(0)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = work / "pyfinder-deploy"
        root.mkdir()
        self.config = root / "deployment.env"
        self.runtime = root / "runtime"
        self.log = self.runtime / "pyfinder/logs/continuous/seismiclistener.log"
        template = "deployment.env.example"
        (root / template).write_bytes((SCRIPTS.parent / template).read_bytes())
        for repo, entry in (("pyfinder", "pyfinder"), ("shakemap-docker", "build-shakemap-docker.sh")):
            (work / repo / "scripts").mkdir(parents=True)
            (work / repo / "scripts" / entry).touch()
            (work / repo / "Dockerfile").touch()
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(os.environ, {"SHAKEMAP_URL": "http://service.test:9010"}, clear=True))
        self.enterContext(patch.object(w.d, "ROOT", root))
        self.enterContext(patch.object(w.d, "PYFINDER_RUNTIME", self.runtime))
        self.enterContext(patch.object(w.subprocess, "run", side_effect=AssertionError("Unexpected external command")))
        self.run_command = self.enterContext(patch.object(w.d, "run", side_effect=self.command))
        self.enterContext(patch.object(w.d, "inspect", return_value={"Id": "image"}))
        self.http = self.enterContext(patch.object(w.d, "get_json", side_effect=AssertionError))
        self.enterContext(patch.object(w.d, "require_shakemap", return_value="http://localhost:9010"))
        self.enterContext(patch.object(w.d, "preflight"))
        self.inventory = {}
        self.enterContext(patch.object(w.d, "check_ownership", side_effect=lambda: self.inventory.copy()))
        self.enterContext(patch.object(w.probe, "image_context", return_value=("image", "3.12.1")))
        self.probe = self.enterContext(patch.object(w.probe, "verify", return_value={"image_id": "image"}))
        self.enterContext(patch.object(w, "install_tools"))
        self.confirm = self.enterContext(patch.object(w, "confirm"))
        self.findings = [{"component": "pyfinder", "check": "queue", "status": "usable", "reason": "empty"},
                         {"component": "pyfinder", "check": "container", "status": "blocked"},
                         {"component": "pyfinder", "check": "source_settings", "status": "blocked"}]
        self.report = {"warnings": [], "findings": self.findings, "prestart": True,
                       "configurations": {"global": {"status": "usable"}}}
        self.enterContext(patch.object(w.check_deployment, "build_report", return_value=self.report))

    def command(self, args, **kwargs):
        if args[:3] == ["docker", "image", "ls"]:
            return "image"
        script = Path(args[0]).name
        if script == "finalize-shakemap.sh":
            self.inventory[w.SERVICE] = {"State": {"Running": True}, "Id": "service"}
            (self.runtime / "shakemap/data/inputs").mkdir(parents=True)
        if script == "pyfinder":
            self.assertEqual(kwargs["env"]["PYFINDER_SHAKEMAP_ENABLED"], "true")
            self.inventory[w.CALLER] = {"State": {"Running": True}, "Id": "caller", "Image": "image"}
            self.log.parent.mkdir(exist_ok=True)
            self.log.write_text("WebSocket connection established\n")

    def test_install_builds_offline_and_requires_separate_approval_for_live_work(self):
        os.environ.update(NO_CACHE="1", NO_DOWNLOAD="1", VS30_SOURCE="grid with spaces")
        w.install(self.config)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        original = self.config.read_bytes()
        self.assertEqual(set(self.inventory), {w.SERVICE})
        self.assertEqual(self.confirm.call_args.args[0], "INSTALL")
        self.assertEqual(self.probe.call_args.args[0]["PYFINDER_SHAKEMAP_ENABLED"], "false")
        commands = [call.args[0] for call in self.run_command.call_args_list]
        self.assertEqual(sum("--no-cache" in cmd for cmd in commands), 2)
        provision = next(cmd for cmd in commands if "--vs30-source" in cmd)
        self.assertIn("--no-download", provision)
        self.assertIn(str(Path("grid with spaces").absolute()), provision)
        self.confirm.side_effect = w.d.DeploymentError("declined")
        with self.assertRaises(w.d.DeploymentError):
            w.start(self.config)
        self.assertEqual(self.confirm.call_args.args[0], "START")
        self.assertEqual(self.config.read_bytes(), original)
        self.assertNotIn(w.CALLER, self.inventory)
        self.confirm.side_effect = None
        w.start(self.config)
        self.assertIn(w.CALLER, self.inventory)
        self.assertEqual(self.config.read_bytes(), original.replace(b"ENABLED=false", b"ENABLED=true"))
        self.run_command.reset_mock()
        with self.assertRaises(w.d.DeploymentError):
            w.install(self.config)
        w.start(self.config)
        self.run_command.assert_not_called()

    def test_unverified_queue_and_replacement_during_review_prevent_activation(self):
        w.install(self.config)
        original = self.config.read_bytes()
        self.findings.append({"component": "pyfinder", "check": "queue", "status": "unverified", "reason": "WAL"})
        self.confirm.reset_mock()
        with self.assertRaises(w.d.DeploymentError):
            w.start(self.config)
        self.confirm.assert_not_called()
        self.findings.pop()
        sidecar = self.runtime / "pyfinder/state/scheduled_queries.sqlite3-wal"
        self.confirm.side_effect = lambda *_: sidecar.touch()
        with self.assertRaises(w.d.DeploymentError):
            w.start(self.config)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertNotIn(w.CALLER, self.inventory)
        sidecar.unlink()
        self.confirm.side_effect = lambda *_: self.inventory.update({w.SERVICE: {"Id": "replacement"}})
        with self.assertRaises(w.d.DeploymentError):
            w.start(self.config)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertNotIn(w.CALLER, self.inventory)

    def test_restart_reuses_stopped_caller_and_preserves_settings(self):
        w.install(self.config)
        w.enable_caller(self.config)
        original = self.config.read_bytes()
        self.inventory[w.CALLER] = {"State": {"Running": False}, "Id": "caller", "Image": "image"}
        self.findings.pop()
        self.report["prestart"] = False
        self.probe.reset_mock()
        w.start(self.config)
        self.probe.assert_not_called()
        self.assertTrue(self.inventory[w.CALLER]["State"]["Running"])
        self.assertEqual(self.config.read_bytes(), original)

    def test_listener_rejects_old_or_subsequently_disconnected_sessions(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_text("WebSocket connection established\n")
        before = w.listener_position(self.log)
        for extra in ("", "WebSocket connection established\nConnection error\n"):
            with self.log.open("a") as log:
                log.write(extra)
            with (patch.object(w.time, "monotonic", side_effect=[0, 1, 46]),
                  patch.object(w.time, "sleep"), self.assertRaises(w.d.DeploymentError)):
                w.wait_for_listener(self.log, before)

    def test_stop_halts_submissions_even_if_shakemap_is_unhealthy(self):
        w.install(self.config)
        self.inventory[w.CALLER] = {"State": {"Running": True}, "Id": "caller"}
        self.run_command.reset_mock()
        w.d.require_shakemap.side_effect = w.d.DeploymentError("unavailable")
        with self.assertRaises(w.d.DeploymentError):
            w.stop(self.config)
        self.assertEqual([call.args[0][-1] for call in self.run_command.call_args_list], ["caller"])

    def test_stop_drains_jobs_and_keeps_service_on_unknown_or_busy_queue(self):
        w.install(self.config)
        busy = {"capacity": {"running": 1, "queued": 0}}
        for state in (busy, {}, {"capacity": {"running": False, "queued": 0}}):
            self.run_command.reset_mock()
            self.http.side_effect = [state]
            with self.assertRaises(w.d.DeploymentError):
                w.stop(self.config, timeout=0)
            self.run_command.assert_not_called()
        self.inventory[w.CALLER] = {"State": {"Running": True}, "Id": "caller"}
        self.run_command.side_effect = lambda *a, **kw: self.inventory[w.CALLER]["State"].update(Running=False)
        self.http.side_effect = [busy, {"capacity": {"running": 0, "queued": 0}}]
        with patch.object(w.time, "sleep"):
            w.stop(self.config)
        self.assertEqual([call.args[0][-1] for call in self.run_command.call_args_list], ["caller", "service"])
