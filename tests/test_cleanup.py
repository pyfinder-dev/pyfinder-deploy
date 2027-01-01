"""Host-only lifecycle tests with simulated Docker and temporary runtime trees."""

from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch


def load(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


deployment = load("deployment")
cleanup = load("cleanup")
CALLER = "pyfinder-docker"
SERVICE = "shakemap-docker"


class CleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runtime = Path(temporary.name).resolve() / "runtime"
        self.runtime.mkdir()
        self.state = self.runtime / "pyfinder/state"
        self.service = self.runtime / "shakemap/.service"
        self.containers, self.images, self.tags = {}, {}, {}
        self.removed = []
        self.messages = []
        self.changes = "A /private-filename\n"
        for obj, key, value in (
            (deployment, "ROOT", self.runtime.parent),
            (deployment, "PYFINDER_RUNTIME", self.runtime),
            (deployment, "run", self.docker),
            (deployment, "progress", self.messages.append),
            (sys.stdin, "isatty", lambda: True),
            (sys.stderr, "isatty", lambda: True),
        ):
            replacement = patch.object(obj, key, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        confirmation = patch("builtins.input", return_value=cleanup.CONFIRM)
        self.answer = confirmation.start()
        self.addCleanup(confirmation.stop)

    def add_container(self, name):
        caller = name == CALLER
        tag = "pyfinder:dev" if caller else "shakemap-docker:latest"
        image_id = "sha256:" + ("a" if caller else "b") * 64
        self.tags[tag] = image_id
        config = {
            "User": "1000:1000" if caller else "sysop",
            "Entrypoint": ["/usr/local/bin/pyfinder-entrypoint" if caller else "/app/entrypoint.sh"],
            "Cmd": ["continuous"] if caller else None,
            "Labels": ({"org.opencontainers.image.base.name": "ghcr.io/sceylan/finder-base:gmt5"}
                       if caller else {"org.usgs.shakemap.release": "v1.0.0"}),
        }
        self.images[image_id] = {"Id": image_id, "Config": config, "RepoTags": [tag]}
        mounts = [{"Source": str(self.runtime), "Destination": "/runtime", "Type": "bind", "RW": True}]
        if not caller:
            for dataset in ("global", "regional", "test"):
                source = self.runtime / "shakemap/data" / dataset
                source.mkdir(parents=True, exist_ok=True)
                mounts.append({"Source": str(source),
                               "Destination": "/runtime/shakemap/data/" + dataset, "Type": "bind", "RW": False})
        item = {
            "Id": ("c" if caller else "d") * 64, "Image": image_id, "Name": "/" + name,
            "Config": dict(config, Image=tag), "Mounts": mounts,
            "State": {"Status": "exited", "Running": False, "Restarting": False, "Paused": False, "Dead": False},
        }
        self.containers[name] = item
        return item

    def docker(self, command, *, cwd, capture, timeout):
        """Accept only inventory reads and ID-only removals without volume or force options."""
        self.assertEqual(command[0], "docker")
        self.assertEqual(cwd, self.runtime.parent)
        self.assertTrue(capture)
        kind, action, *args = command[1:]
        if action == "ls":
            if kind == "image":
                return self.tags.get(args[-1], "")
            query = args[args.index("--filter") + 1]
            if query.startswith("ancestor="):
                return "\n".join(name for name, item in self.containers.items()
                                 if item["Image"] == query.removeprefix("ancestor="))
            return "\n".join(name for name in self.containers if name in (CALLER, SERVICE))
        if action == "inspect":
            name, = args
            if kind == "container":
                return json.dumps([self.containers[name]])
            return json.dumps([self.images[self.tags.get(name, name)]])
        if action == "diff":
            self.assertIn(args, [[item["Id"]] for item in self.containers.values()])
            return self.changes
        self.assertEqual(action, "rm")
        self.removed.append(command)
        if kind == "container":
            name, = [name for name, item in self.containers.items() if args == [item["Id"]]]
            del self.containers[name]
        else:
            tag, = [tag for tag, image_id in self.tags.items() if args == ["--no-prune", image_id]]
            del self.tags[tag]
        return ""

    def test_cold_build_and_empty_cleanup_need_no_confirmation(self):
        self.assertEqual(cleanup.check_ownership(deployment), {})
        cleanup.clean(deployment)
        self.answer.assert_not_called()
        self.assertEqual(self.removed, [])

    def test_matching_rebuild_allows_existing_container_and_keeps_retargeted_tag(self):
        caller = self.add_container(CALLER)
        newer = "sha256:" + "e" * 64
        self.images[newer] = dict(self.images[caller["Image"]], Id=newer)
        self.tags["pyfinder:dev"] = newer
        self.assertEqual(cleanup.check_ownership(deployment), {CALLER: caller})
        cleanup.clean(deployment)
        self.assertFalse(self.containers)
        self.assertEqual(self.tags, {"pyfinder:dev": newer})

    def test_foreign_mount_or_changed_image_blocks_build_and_cleanup(self):
        for change in (
            lambda item: item["Mounts"][0].update(Source="/different/deployment"),
            lambda item: item["Mounts"][1].update(RW=True),
            lambda item: item["Mounts"].append(dict(item["Mounts"][0])),
            lambda item: item["Config"].update(Image="foreign:latest"),
            lambda item: item["Config"].update(Entrypoint=["python"]),
            lambda item: item.update(Id="abc"),
        ):
            with self.subTest(change=change):
                self.add_container(CALLER)
                change(self.add_container(SERVICE))
                for action in (cleanup.check_ownership, cleanup.clean):
                    with self.assertRaises(deployment.DeploymentError):
                        action(deployment)
                self.assertEqual(self.removed, [])

    def test_orphan_tag_cannot_authorize_removal_or_cover_a_foreign_image(self):
        item = self.add_container(SERVICE)
        self.containers.clear()
        self.assertEqual(cleanup.check_ownership(deployment), {})
        self.images[item["Image"]]["Config"]["Labels"] = {}
        with self.assertRaises(deployment.DeploymentError):
            cleanup.check_ownership(deployment)
        cleanup.clean(deployment)
        self.assertEqual(self.removed, [])
        self.answer.assert_not_called()

    def test_uncertain_state_stops_before_confirmation(self):
        self.add_container(CALLER)
        for delta in ({"Running": True}, {"Restarting": True}, {"Paused": True},
                      {"Dead": True}, {"Status": "removing"}, {"Running": None}):
            with self.subTest(delta=delta):
                self.add_container(SERVICE)["State"].update(delta)
                with self.assertRaises(deployment.DeploymentError):
                    cleanup.clean(deployment)
                self.answer.assert_not_called()
                self.assertEqual(self.removed, [])

    def test_no_piped_confirmation_or_implicit_yes(self):
        self.add_container(CALLER)
        self.add_container(SERVICE)
        for stream in (sys.stdin, sys.stderr):
            with patch.object(stream, "isatty", return_value=False):
                cleanup.clean(deployment)
            self.answer.assert_not_called()
        preview = "\n".join(self.messages)
        for reference in (CALLER, SERVICE, "pyfinder:dev", "shakemap-docker:latest"):
            self.assertIn(reference, preview)
        self.assertNotIn("private-filename", preview)
        self.answer.side_effect = ["yes", "", EOFError(), KeyboardInterrupt()]
        for _ in range(4):
            cleanup.clean(deployment)
        self.assertEqual(self.removed, [])

    def test_replacement_during_review_is_never_deleted(self):
        item = self.add_container(CALLER)
        self.answer.side_effect = lambda: item.update(Id="f" * 64) or cleanup.CONFIRM
        with self.assertRaises(deployment.DeploymentError):
            cleanup.clean(deployment)
        self.assertEqual(self.removed, [])

    def test_changed_writable_layer_or_new_service_work_invalidates_confirmation(self):
        self.add_container(CALLER)
        self.answer.side_effect = lambda: setattr(self, "changes", "C /new\n") or cleanup.CONFIRM
        with self.assertRaises(deployment.DeploymentError):
            cleanup.clean(deployment)
        self.answer.side_effect = lambda: self.write_status("events", "RUNNING") or cleanup.CONFIRM
        with self.assertRaises(deployment.DeploymentError):
            cleanup.clean(deployment)
        self.assertEqual(self.removed, [])

    def test_retag_after_container_removal_aborts_remaining_steps(self):
        self.add_container(SERVICE)

        def race(command, **kwargs):
            result = self.docker(command, **kwargs)
            if command[1:3] == ["container", "rm"]:
                self.tags.clear()
            return result

        with patch.object(deployment, "run", race), self.assertRaises(deployment.DeploymentError):
            cleanup.clean(deployment)
        self.assertEqual(len(self.removed), 1)

    def test_preserve_other_tags_and_images_used_by_unrelated_containers(self):
        caller = self.add_container(CALLER)
        service = self.add_container(SERVICE)
        self.images[caller["Image"]]["RepoTags"].append("other:dev")
        self.containers["other"] = {"Image": service["Image"], "Id": "1" * 64}
        cleanup.clean(deployment)
        self.assertEqual(set(self.containers), {"other"})
        self.assertEqual(set(self.tags), {"pyfinder:dev", "shakemap-docker:latest"})

    def test_missing_tag_and_foreign_digest_never_prevent_verified_container_removal(self):
        self.add_container(CALLER)
        service = self.add_container(SERVICE)
        del self.tags["pyfinder:dev"]
        self.images[service["Image"]]["RepoDigests"] = ["other@sha256:" + "3" * 64]
        cleanup.clean(deployment)
        self.assertFalse(self.containers)
        self.assertEqual(self.tags, {"shakemap-docker:latest": service["Image"]})
        self.assertEqual(len(self.removed), 2)

    def test_failed_inventory_and_diff_do_not_mean_absent_or_empty(self):
        self.add_container(CALLER)
        for read in (["container", "ls"], ["container", "diff"], ["image", "ls"], ["image", "inspect"]):
            def unavailable(command, **kwargs):
                if command[1:3] == read:
                    raise deployment.DeploymentError("Docker unavailable")
                return self.docker(command, **kwargs)

            with self.subTest(read=read), patch.object(deployment, "run", unavailable):
                with self.assertRaises(deployment.DeploymentError):
                    cleanup.clean(deployment)
                self.answer.assert_not_called()
                self.assertEqual(self.removed, [])

    def database(self, *, playback=False):
        directory = self.state / "playbacks/example" if playback else self.state
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "scheduled_queries.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE event_tracker(status TEXT, next_query_time TEXT)")
        return path

    def write_status(self, tree, state):
        directory = self.service / tree / ("00000000000000000001" if tree == "queue" else "test-event")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "status.json").write_text(json.dumps({
            "schema_version": 1, "event_id": "test-event", "status": state,
            "internal_sequence": 1 if tree == "queue" else 2,
            "timestamps": dict.fromkeys(("submitted_at", "started_at", "completed_at"), "2026-01-01T12:00:00Z"),
            "failure": {"reason": "calculation failed"} if state == "FAILED" else None,
        }))

    def test_proven_targets_removed_without_touching_state_or_future_schedule(self):
        caller = self.add_container(CALLER)
        service = self.add_container(SERVICE)
        path = self.database()
        with closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO event_tracker VALUES ('pending', '2999-01-01')")
            db.commit()
        self.write_status("events", "SUCCESS")
        marker = self.runtime / "shakemap/data/inputs/.pyfinder-locks/event.lock"
        marker.parent.mkdir(parents=True)
        marker.touch()
        before = {p: p.read_bytes() for p in self.runtime.rglob("*") if p.is_file()}
        cleanup.clean(deployment)
        self.answer.assert_called_once()
        for item in (caller, service):
            self.assertIn(["docker", "container", "rm", item["Id"]], self.removed)
            self.assertIn(["docker", "image", "rm", "--no-prune", item["Image"]], self.removed)
        self.assertEqual(before, {p: p.read_bytes() for p in self.runtime.rglob("*") if p.is_file()})

    def test_unresolved_work_survives_even_an_empty_scheduler(self):
        self.add_container(CALLER)
        path = self.database(playback=True)
        for sql in (
            "INSERT INTO event_tracker VALUES ('processing', '1999-01-01')",
            "INSERT INTO event_tracker VALUES ('pending', '1999-01-01')",
            "CREATE TABLE alert_deliveries AS SELECT 'SENDING' AS state",
            "CREATE TABLE shakemap_scheduled_attempts AS SELECT 0 AS finalized",
            "CREATE TABLE shakemap_evidence_holds AS SELECT 1 AS attempt_id",
            "CREATE TABLE shakemap_submissions AS SELECT 'UNCERTAIN' AS submission_state, "
            "NULL AS observation_json, NULL AS last_error",
        ):
            with self.subTest(sql=sql):
                before = path.read_bytes()
                with closing(sqlite3.connect(path)) as db:
                    db.execute(sql)
                    db.commit()
                with self.assertRaises(deployment.DeploymentError):
                    cleanup.clean(deployment)
                self.assertEqual(self.removed, [])
                path.write_bytes(before)

    def test_claim_created_during_final_docker_scan_blocks_first_removal(self):
        self.add_container(CALLER)
        marker = self.runtime / "shakemap/data/inputs/.pyfinder-locks/event.lock"
        marker.parent.mkdir(parents=True)

        def inspect(command, **kwargs):
            if self.answer.called and command[1:3] == ["container", "diff"]:
                marker.write_text('{"execution_id":"pending","database_path":"state"}')
            return self.docker(command, **kwargs)

        with patch.object(deployment, "run", inspect), self.assertRaises(deployment.DeploymentError):
            cleanup.clean(deployment)
        self.assertTrue(marker.exists())
        self.assertEqual(self.removed, [])

    def test_sidecars_or_redirected_state_block_without_opening_sqlite(self):
        self.add_container(CALLER)
        self.state.mkdir(parents=True)
        sidecar = self.state / "scheduled_queries.sqlite3-wal"
        sidecar.write_bytes(b"saved work")
        with patch.object(sqlite3, "connect", side_effect=AssertionError):
            with self.assertRaises(deployment.DeploymentError):
                cleanup.clean(deployment)
            self.assertEqual(sidecar.read_bytes(), b"saved work")
            sidecar.unlink()
            (self.state / "scheduled_queries.sqlite3").symlink_to(sidecar)
            with self.assertRaises(deployment.DeploymentError):
                cleanup.clean(deployment)
        self.assertEqual(self.removed, [])

    def test_service_queue_and_current_job_must_both_be_terminal_and_readable(self):
        self.add_container(SERVICE)
        for tree in ("queue", "events"):
            for state in ("QUEUED", "RUNNING", "unknown"):
                with self.subTest(tree=tree, state=state):
                    self.write_status(tree, state)
                    with self.assertRaises(deployment.DeploymentError):
                        cleanup.clean(deployment)
                    self.assertEqual(self.removed, [])
            self.write_status(tree, "FAILED")
        path = self.service / "events/test-event/status.json"
        record = json.loads(path.read_text())
        for value in ("broken", json.dumps(record | {"failure": None}),
                      json.dumps(record | {"timestamps": {"completed_at": None}})):
            path.write_text(value)
            with self.assertRaises(deployment.DeploymentError):
                cleanup.clean(deployment)
        self.assertEqual(self.removed, [])
