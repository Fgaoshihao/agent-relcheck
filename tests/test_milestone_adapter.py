import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from evaluation.swe_milestone import adapter


class AdapterTests(unittest.TestCase):
    def config(self, arm="baseline", **kwargs):
        return adapter.command(harness="upstream", data_root="data", trial_name=f"pair_{arm}_001",
                               arm=arm, model="model-6.2", timeout=600, **kwargs)[2:]

    def test_trial_arguments_do_not_change_task_or_expose_keys(self):
        with patch.dict(os.environ, {"UNIFIED_API_KEY": "do-not-log"}):
            for arm in ("baseline", "relcheck"):
                argv = self.config(arm)
                self.assertEqual(adapter._args(argv).arm, arm)
                for invalid in ("--milestones", "--force", "--unprotected", "do-not-log"):
                    self.assertNotIn(invalid, argv)

    def test_host_credentials_require_explicit_opt_in(self):
        blank = {"UNIFIED_API_KEY": "", "UNIFIED_BASE_URL": ""}
        with patch.dict(os.environ, blank), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(adapter._args(self.config(plan=True)).plan)
            with self.assertRaises(SystemExit):
                adapter._args(self.config())
            with patch.object(Path, "is_file", return_value=True):
                self.assertTrue(adapter._args(self.config(use_host_login=True)).use_host_login)
                os.environ["UNIFIED_BASE_URL"] = "https://custom.invalid"
                with self.assertRaises(SystemExit):
                    adapter._args(self.config(use_host_login=True))

    def test_reject_shell_and_trial_escape(self):
        for key, bad in (("--model", "abc ; echo bad"), ("--trial-name", "../other_001")):
            argv = self.config(plan=True)
            argv[argv.index(key) + 1] = bad
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                adapter._args(argv)

    @unittest.skipUnless(os.name == "posix" and sys.version_info >= (3, 11), "Linux worker bootstrap")
    def test_real_tool_installs_offline_in_fresh_agent_directory(self):
        payload = adapter._payload()
        files = json.loads(payload)
        self.assertIn("relcheck/__main__.py", files)
        self.assertIn(".agents/skills/relcheck/SKILL.md", files)
        self.assertTrue(all(name.startswith((".agents/skills/relcheck/", "relcheck/")) for name in files))
        with tempfile.TemporaryDirectory() as work:
            env = {"HOME": work, "PATH": str(Path(sys.executable).parent) + ":" + os.defpath}
            install = [sys.executable, "-I", "-c", adapter._INSTALL]
            probe = subprocess.check_output(install, input=payload, cwd=work, env=env)
            repeated = subprocess.check_output(install, input=payload, cwd=work, env=env)
            self.assertEqual(probe, repeated)
            env.update(json.loads(probe))
            self.assertNotIn("PATH", json.loads(probe))
            cli = str(Path(work) / ".relcheck-tool/bin/relcheck")
            env.pop("PYTHONPATH", None)
            help_text = subprocess.check_output([cli, "verify", "--help"], cwd=work, env=env)
            self.assertIn(b"--staged", help_text)
            events = Path(work) / "events.jsonl"
            env["RELCHECK_EVENTS"] = str(events)
            rows = subprocess.check_output([cli, "list", "--json"], cwd=work, env=env)
            self.assertEqual(json.loads(rows), [])
            self.assertEqual(json.loads(events.read_text())["action"], "list")
            self.assertFalse((Path(work) / "relations.toml").exists())
            self.assertFalse((Path(work) / ".relcheck").exists())
            skill = Path(work) / ".agents/skills/relcheck/SKILL.md"
            skill.write_text("local conflict")
            self.assertNotEqual(subprocess.run(install, input=payload, cwd=work, env=env,
                                               stderr=subprocess.PIPE).returncode, 0)
            self.assertEqual(skill.read_text(), "local conflict")

    def test_treatment_preserves_runner_and_collects_before_cleanup(self):
        calls = []

        class Native:
            container_name = "agent"

            def _get_exec_env_vars(self):
                return ["-e", "EXISTING=1"]

            def generate_prompt(self):
                return "Original queue instructions"

        class Trial:
            agent_runner = object()
            orchestrator = SimpleNamespace(container_name="agent", trial_root="trial")

            def cleanup(self):
                calls.append("cleanup")

        worker = SimpleNamespace(E2EAgentRunner=Native, E2ETrialRunner=Trial)
        with patch.object(adapter, "_install", return_value=["-e", "TOOL=1"]) as install:
            adapter._treatment(worker, b"code")
            runner = worker.E2EAgentRunner()
            self.assertEqual(runner.generate_prompt(), Native().generate_prompt() + adapter.HINT)
            self.assertEqual(runner._get_exec_env_vars(), ["-e", "EXISTING=1", "-e", "TOOL=1"])
            install.assert_called_once_with("agent", b"code")
        with patch.object(adapter, "_collect", side_effect=lambda *_: calls.append("collect")):
            worker.E2ETrialRunner().cleanup()
        self.assertEqual(calls, ["collect", "cleanup"])

    def test_treatment_leaves_all_official_recovery_messages_unchanged(self):
        class Native:
            container_name = "guest"

            def send_recover_message(self, has_new_tasks=True, timeout_ms=None):
                message = "queue update" if has_new_tasks else "missing tag"
                return self.resume_session("same-thread", message, timeout_ms=timeout_ms)

            def resume_session(self, session_id, message, timeout_ms=None):
                return session_id, message, timeout_ms

        worker = SimpleNamespace(E2EAgentRunner=Native, E2ETrialRunner=object)
        with patch.object(adapter, "_install", return_value=[]):
            adapter._treatment(worker, b"code")
            runner = worker.E2EAgentRunner()
        for new_work in (True, False, True):
            self.assertEqual(runner.send_recover_message(new_work, 120),
                             Native().send_recover_message(new_work, 120))
        self.assertEqual(runner.resume_session("id", "other"), ("id", "other", None))

    def test_resume_identity_covers_initial_hint_and_tool_payload(self):
        original = adapter._tool_digest(b"payload")
        self.assertNotEqual(original, adapter._tool_digest(b"changed"))
        with patch.object(adapter, "HINT", "changed"):
            self.assertNotEqual(original, adapter._tool_digest(b"payload"))

    @unittest.skipUnless(os.name == "posix" and sys.version_info >= (3, 11), "Linux worker bootstrap")
    def test_guided_flow_detects_drift_in_a_fresh_offline_repository(self):
        from evaluation.swe_milestone import pilot

        with tempfile.TemporaryDirectory() as work:
            repo = Path(work) / "repo"
            repo.mkdir()
            events = Path(work) / "events.jsonl"
            env = {"HOME": work, "PATH": str(Path(sys.executable).parent) + ":" + os.defpath,
                   "RELCHECK_EVENTS": str(events)}
            subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
            for name in ("producer.txt", "consumer.txt"):
                (repo / name).write_text("v1")
            subprocess.run([sys.executable, "-I", "-c", adapter._INSTALL], cwd=repo, env=env,
                           check=True, input=adapter._payload(), capture_output=True)

            def run(*args, code=0):
                call = subprocess.run([str(Path(work) / ".relcheck-tool/bin/relcheck"), *args],
                                      cwd=repo, env=env, capture_output=True, text=True)
                self.assertEqual(call.returncode, code, call.stderr + call.stdout)
                return call.stdout

            self.assertEqual(json.loads(run("list", "--json")), [])
            self.assertEqual(pilot.tool_stats(events)["check_invocations"], 0)
            run("init", "--no-hook", "--no-discover", "--no-llm")
            run("create", "producer.txt", "consumer.txt", "cmp producer.txt consumer.txt",
                "--type", "executable")
            edge = json.loads(run("list", "--json"))[0]["id"]
            run("verify", "--edge", edge, "--brief")
            # Once registered, let RelCheck select checks without supplying edge IDs.
            (repo / "unrelated.txt").write_text("v2")
            self.assertEqual(json.loads(run("check", "--json")), [])
            (repo / "producer.txt").write_text("v2")
            failure = json.loads(run("check", "--json", code=1))
            self.assertEqual(["graph:" + item["edge"] for item in failure], [edge])
            (repo / "consumer.txt").write_text("v2")
            fixed = json.loads(run("check", "--json"))
            self.assertEqual(["graph:" + item["edge"] for item in fixed], [edge])
            self.assertEqual(json.loads(run("check", "--json")), [])
            stats = pilot.tool_stats(events)
            self.assertEqual(stats["successful_mutations"]["create"], 1)
            self.assertEqual(stats["check_invocations"], 5)
            self.assertEqual(sum(stats["checks"].values()), 3)
            self.assertEqual(stats["nonzero_exits"], 1)
            self.assertFalse((repo / ".git/hooks/pre-commit").exists())

    def test_only_explicit_host_login_can_mount_auth_and_never_config(self):
        for allow in (True, False):
            class Framework:
                def get_container_mounts(self):
                    return ["-v", "scratch:/cache", "-v", "host:/tmp/host-codex/auth.json:ro",
                            "-v", "host:/tmp/host-codex/config.toml:ro"]
            worker = SimpleNamespace(E2EAgentRunner=type("Runner", (), {}))
            adapter._limit_credentials(worker, Framework, allow)
            self.assertFalse(worker.E2EAgentRunner()._refresh_codex_credentials())
            expected = ["-v", "scratch:/cache"]
            if allow:
                expected.extend(["-v", "host:/tmp/host-codex/auth.json:ro"])
            self.assertEqual(Framework().get_container_mounts(), expected)

    def test_vm_login_is_local_and_removed_before_cleanup(self):
        calls = []

        class Framework:
            def get_container_mounts(self):
                return ["-v", "a:/tmp/host-codex/auth.json:ro",
                        "-v", "b:/tmp/host-codex/config.toml:ro"]

        class Runner:
            container_name = "guest"
            def _copy_host_file_to_container(self, path, target):
                calls.append([path.name, target])
                return True

        class Trial:
            orchestrator = SimpleNamespace(container_name="guest")
            def cleanup(self):
                calls.append("done")

        worker = SimpleNamespace(E2EAgentRunner=Runner, E2ETrialRunner=Trial)
        adapter._limit_credentials(worker, Framework, True, private_vm=True)
        self.assertEqual(Framework().get_container_mounts(), [])
        with patch.object(adapter.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd)):
            worker.E2EAgentRunner()
            worker.E2ETrialRunner().cleanup()
        target = "/home/fakeroot/.codex/auth.json"
        self.assertEqual(calls[0], ["auth.json", target])
        self.assertEqual(calls[1][-3:], ["test", "-r", target])
        self.assertEqual(calls[2][-3:], ["rm", "-f", target])
        self.assertEqual(calls[3], "done")

    def test_vm_keeps_queue_isolated_and_matches_test_workers_to_quota(self):
        class Setup:
            def __init__(self, name):
                self.container_name = name
                self.e2e_workspace_path = "shared-path"
            def get_agent_mounts(self):
                return ["-v", "other:/other"]

        module = SimpleNamespace(ContainerSetup=Setup, PatchEvaluator=SimpleNamespace)
        adapter._mac_runtime(module)
        self.assertEqual(module.PatchEvaluator(docker_cpus=16).docker_cpus, 4)
        self.assertEqual(module.PatchEvaluator(docker_cpus=2).docker_cpus, 2)
        for arm in ("baseline", "relcheck"):
            setup = module.ContainerSetup(arm)
            self.assertIsNone(setup.e2e_workspace_path)
            self.assertEqual(setup.get_agent_mounts(), ["-v", "other:/other", "-v",
                                                       arm + "-queue:/e2e_workspace"])

    def test_compatibility_probe_has_no_network_or_credentials(self):
        with patch.object(adapter.subprocess, "run") as run:
            adapter.probe()
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        self.assertNotIn("-v", argv)
        self.assertIn("list", argv[-1])
        self.assertEqual(run.call_args.kwargs["input"], adapter._payload())

    def test_cli_staging_checks_integrity_and_effective_version(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "cli.tgz"
            archive.write_bytes(b"wrong")
            with patch.object(adapter.subprocess, "run") as run:
                with self.assertRaises(ValueError):
                    adapter._stage_cli("dummy", archive)
                run.assert_not_called()
                with patch.object(adapter, "_check_cli"), patch.object(
                        adapter.subprocess, "check_output", return_value="codex-cli 0.177.40") as version:
                    with self.assertRaises(RuntimeError):
                        adapter._stage_cli("dummy", archive)
                    version.return_value = f"codex-cli {adapter.LOCAL_CLI_VERSION}"
                    with contextlib.redirect_stdout(io.StringIO()):
                        adapter._stage_cli("dummy", archive)
                    self.assertEqual(run.call_args.args[0][:4], ["docker", "exec", "-i", "dummy"])

    def test_tls_probe_retries_only_pinned_endpoint_and_fails_closed(self):
        calls = []
        class Setup:
            def _verify_sni_tunnel(self):
                calls.append(1)
                raise RuntimeError(error)

        module = SimpleNamespace(ContainerSetup=Setup, PatchEvaluator=SimpleNamespace)
        adapter._mac_runtime(module)
        setup = module.ContainerSetup()
        error = "SNI tunnel verification failed: pinned endpoint chatgpt.com did not complete"
        with patch.object(adapter.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(RuntimeError):
                setup._verify_sni_tunnel()
            self.assertEqual(len(calls), 3)
            error = "SNI tunnel verification failed: disallowed request unexpectedly succeeded"
            with self.assertRaises(RuntimeError):
                setup._verify_sni_tunnel()
            self.assertEqual(len(calls), 4)

    def test_setup_log_does_not_include_error_text(self):
        issue = RuntimeError("SNI tunnel verification failed: pinned endpoint secret-value")
        summary = adapter._setup_error(issue)
        self.assertEqual(summary["reason"], "model_tls_unreachable")
        self.assertNotIn("secret-value", json.dumps(summary))

    def test_resume_rejects_a_shortened_selection(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            trial = repo / "trial"
            trial.mkdir()
            name = "selected_milestone_ids.txt"
            full = "milestone_001\nmilestone_002\n"
            (repo / name).write_text(full)
            (trial / name).write_text(full.splitlines()[0])
            with patch.object(adapter.subprocess, "check_output", return_value=full):
                self.assertEqual(adapter._check_selection(repo, trial, False), full.splitlines())
                with self.assertRaises(SystemExit):
                    adapter._check_selection(repo, trial, True)

    def test_missing_container_log_is_not_a_zero_usage_log(self):
        with tempfile.TemporaryDirectory() as dest, patch.object(adapter.subprocess, "run") as run:
            file = Path(dest) / "relcheck-events.jsonl"
            run.return_value = subprocess.CompletedProcess([], 1, stdout=b"")
            with contextlib.redirect_stderr(io.StringIO()):
                adapter._collect("agent", Path(dest))
            self.assertFalse(file.exists())
            run.return_value = subprocess.CompletedProcess([], 0, stdout=b'{"elapsed_ms": 5}\n')
            adapter._collect("agent", Path(dest))
            self.assertEqual(json.loads(file.read_text()), {"elapsed_ms": 5})


if __name__ == "__main__":
    unittest.main()


def test_prompt_staging_and_verification_do_not_relax_auth_or_log_permissions(tmp_path):
    import stat
    from unittest.mock import Mock
    import pytest

    original = tmp_path / "private.txt"
    original.write_bytes(b"verbatim\n")
    original.chmod(0o600)
    original_mode = stat.S_IMODE(original.stat().st_mode)
    for name in ("agent_prompt.txt", "resume_message.txt"):
        cmd = ["docker", "cp", str(original), "guest:/tmp/" + name]

        def copy(argv, check):
            assert check and argv[-1] == cmd[-1]
            staged = Path(argv[2])
            assert staged != original and staged.read_bytes() == original.read_bytes()
            assert stat.S_IMODE(staged.stat().st_mode) == 0o444
            # Windows reports synthetic directory mode bits, not its ACL.
            if os.name == "posix":
                assert stat.S_IMODE(staged.parent.stat().st_mode) & 0o077 == 0

        with patch.object(adapter.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout=b"verbatim\n")
            adapter._copy_prompt(copy, cmd, "guest")
            assert run.call_args.args[0][-4:] == ["fakeroot", "guest", "cat", "/tmp/" + name]
            run.return_value = subprocess.CompletedProcess([], 0, stdout=b"")
            with pytest.raises(RuntimeError):
                adapter._copy_prompt(copy, cmd, "guest")
        assert stat.S_IMODE(original.stat().st_mode) == original_mode
        assert original.read_bytes() == b"verbatim\n"
    copy = Mock()
    cmd = ["docker", "cp", str(original), "guest:/home/fakeroot/.codex/auth.json"]
    adapter._copy_prompt(copy, cmd, "guest")
    copy.assert_called_once_with(cmd, check=True)
