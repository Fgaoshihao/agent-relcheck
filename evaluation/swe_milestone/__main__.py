"""Preflight, run, or report a pair of full SWE-Milestone trials."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from . import adapter, metrics, offline, pilot


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "run", "report"], nargs="?", default="check")
    parser.add_argument("--harness", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--project", choices=adapter.PROJECTS, default="navidrome")
    parser.add_argument("--first-arm", choices=pilot.ARMS, default="baseline",
                        help="execution order only, both arms still run the complete task")
    parser.add_argument("--name")
    parser.add_argument("--model", help="required for a live run")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--agent-version")
    parser.add_argument("--retry-empty-setup", action="store_true",
                        help="use a new ID for setup failures with no agent or evaluation activity")
    parser.add_argument("--pull", action="store_true", help="download missing pinned project images")
    parser.add_argument("--timeout", type=int, default=18000, help="upstream Codex invocation timeout (seconds)")
    parser.add_argument("--verify-cache", action="store_true", help="also hash local OCI blobs during check")
    parser.add_argument("--use-host-login", action="store_true",
                        help="allow upstream to mount the host Codex login into agent containers")
    parser.add_argument("--rates", type=float, nargs=3, metavar=("INPUT", "CACHED", "OUTPUT"),
                        help="optional USD per million tokens")
    parser.add_argument("--output", type=Path)
    a = parser.parse_args(argv)
    if a.verify_cache and a.action != "check":
        parser.error("--verify-cache is for check only")
    if a.action == "run" and not a.model:
        parser.error("set --model explicitly for a live experiment")
    rates = dict(zip(("input", "cached_input", "output"), a.rates)) if a.rates else None
    if rates:
        metrics.validate_rates(rates)
    harness, data = a.harness.resolve(), a.data_root.resolve()
    sys.path.insert(0, str(harness))
    repo = data / adapter.PROJECTS[a.project]
    if a.name is None:
        a.name = "relcheck_nav" if a.project == "navidrome" else "relcheck_sklearn"
    if not a.name.replace("_", "").isalnum() or not a.name.isascii():
        parser.error("use letters, digits and underscores for --name")
    names = {arm: pilot.trial_name(repo, a.name, arm,
                                  retry=a.retry_empty_setup and a.action != "report")
             for arm in pilot.ARMS}
    task = pilot.inspect_task(harness, data, a.project)
    ids = list(task["classifications"])
    report = {"action": a.action, "task": task, "trials": names}

    def worker(arm, plan):
        return adapter.command(harness=harness, data_root=data, trial_name=names[arm], arm=arm, project=a.project,
                               model=a.model or "gpt-5.4", timeout=a.timeout, effort=a.effort,
                               agent_version=a.agent_version, plan=plan, use_host_login=a.use_host_login)

    def save():
        text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        if a.output:
            a.output.write_text(text + "\n", encoding="utf-8")
        else:
            print(text)

    if a.action != "report":
        report["planned_order"] = [a.first_arm] + [arm for arm in pilot.ARMS if arm != a.first_arm]
        for arm in pilot.ARMS:
            subprocess.run(worker(arm, True), stdout=subprocess.DEVNULL, check=True)
        report["plans_validated"] = list(pilot.ARMS)
        report["requested"] = {"model": a.model or "gpt-5.4", "effort": a.effort,
                               "agent_version": a.agent_version,
                               "timeout_seconds": a.timeout, "local_vm": os.getenv("RELCHECK_LOCAL_VM")}
        if a.verify_cache:
            images = pilot.required_images(harness, ids, a.project)
            _, _, report["verified_cache"] = offline.verify(harness.parent / "runtime/oci", images)
        report["docker"] = pilot.docker_preflight(harness, ids, a.project)
        if a.pull and report["docker"].get("missing_or_changed"):
            pilot.pull_images(harness, report["docker"]["missing_or_changed"])
            report["docker"] = pilot.docker_preflight(harness, ids, a.project)
        report["host_login_available"] = (Path.home()/".codex/auth.json").is_file()
        report["authentication"] = ("api" if os.getenv("UNIFIED_API_KEY") else
            "host_login" if a.use_host_login and (Path.home()/".codex/auth.json").is_file() else None)
        report["ready"] = report["docker"]["ready"] and bool(report["authentication"])
        if a.action == "check" or not report["ready"]:
            save()
            print(f"已核对两组完整的 {len(ids)} 个里程碑。未调用模型。", file=sys.stderr)
            if not report["docker"]["ready"]:
                if report["docker"].get("missing_or_changed"):
                    print("缺少官方镜像或摘要不符。加 --pull 可按官方摘要下载。", file=sys.stderr)
                else:
                    print("未找到可用的 Docker，无法启动官方隐藏测试。", file=sys.stderr)
            if not report["authentication"]:
                print("未启用模型凭据。可配置 UNIFIED_API_KEY，或显式选择 --use-host-login。", file=sys.stderr)
            return 0 if report["ready"] else 2

    report["arms"] = {}
    for arm in report.get("planned_order", pilot.ARMS):
        if a.action == "run":
            print(f"正在启动 {names[arm]}。", file=sys.stderr, flush=True)
        started = time.monotonic()
        code = subprocess.run(worker(arm, False)).returncode if a.action == "run" else None
        elapsed = time.monotonic() - started
        row = pilot.collect(repo, names[arm], ids, rates)
        report["arms"][arm] = row
        if a.action == "run":
            row["worker_exit_code"] = code
            row["worker_elapsed_seconds"] = round(elapsed, 3)
            if a.output:
                save()  # Keep the first arm available even if arm two is interrupted.
            label = "普通组" if arm == "baseline" else "RelCheck 组"
            usage = row.get("usage", {})
            if row.get("setup_error"):
                print(f"初始化失败，错误分类 {row['setup_error']['reason']}。", file=sys.stderr)
            print(f'{label} {row["status"]}，评分 {row["score"]}，'
                  f'完整通过 {row.get("official", {}).get("resolved", "未知")}/{len(ids)}，'
                  f'已记录 token {usage.get("total_tokens")}，工具调用 {usage.get("tool_calls")}',
                  file=sys.stderr, flush=True)
            if code or row["status"] != "complete":
                if not a.output:
                    save()
                print("本组未正常完成，已停止后续试验。", file=sys.stderr)
                return 1
    report["relcheck_minus_baseline"] = pilot.compare(report["arms"])
    save()
    if report["relcheck_minus_baseline"] is None:
        print("两组数据不完整或运行配置不一致，暂不计算差值。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"SWE-Milestone: {exc}")
