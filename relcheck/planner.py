"""Suggest optional work before the agent writes a check. Never gate verification."""

from collections import defaultdict, deque
import json
import math
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from .config import ScriptEdge, _node, _string, parse_config
from .costs import DEFAULTS, read_history
from .imports import DependencyIndex
from .nodes import split_node


ACTIONS = {"watch": "补 watch", "basic": "建基础检查", "calibrated": "建检查并校准",
           "strengthen": "增强已有检查并重跑反例"}
RISKS = ("low", "medium", "high")


def _prices(history):
    samples = defaultdict(lambda: deque(maxlen=9))
    if history:
        for item in read_history(history):
            for field in ("tokens", "seconds", "tool_seconds"):
                if item.get(field) is not None:
                    samples[item["action"], field].append(item[field])
    prices = {}
    for action, defaults in DEFAULTS.items():
        price = {}
        for field, default in zip(("tokens", "seconds"), defaults):
            recent = samples[action, field]
            price[field] = math.ceil(median(recent)) if recent else default
            price[field + "_samples"] = len(recent)
            price[field + "_source"] = "history" if recent else "default"
        # Command time is a lower bound on the whole action, never an extra charge.
        tool = samples[action, "tool_seconds"]
        price["tool_seconds_samples"] = len(tool)
        floor = math.ceil(median(tool)) if tool else 0
        if floor > price["seconds"]:
            price.update(seconds=floor, seconds_source="tool")
        prices[action] = price
    return prices


def _feedback(report):
    """Only an explicit missed fault justifies escalation from a calibration report."""
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError("无效 relcheck 报告")
    if report.get("error"):
        raise ValueError(f"请先解决报告中的运行错误，{report['error']}")
    for row in report["results"]:
        name = _string(row["id"], "报告中的关系 ID")
        info = row.get("calibration")
        if info and info["baseline"] == "pass":
            misses = [c["id"] for c in info["cases"] if c["outcome"] == "missed"]
            if misses:
                yield name, "missed", "校准漏检 " + "、".join(misses)
                continue
        if row["status"] != "pass":
            yield name, "review", "先处理现有失败、运行错误或复核项"
        else:
            yield name, "reuse", "已登记"


def _covered(index, edge, node):
    """Avoid duplicate watches for dependencies already visible in this snapshot."""
    path, selector = split_node(node)
    watched = {edge.source, edge.target, *edge.watch}
    if path == edge.check or path in watched or node in watched:
        return True
    return bool(selector) and any(
        node in index.links(spec, include_local=True) for spec in sorted(watched)
    )


def propose(edges, root, *, tokens, seconds, candidates=(), dependencies_to_add=(),
            report=None, history=None, limit=3, max_edges=None, required=None):
    """Allocate a remaining budget. Inputs are short hints, not finished scripts."""
    budgets = (tokens, seconds, limit) if max_edges is None else (tokens, seconds, limit, max_edges)
    if any(type(n) is not int or n < 0 for n in budgets):
        raise ValueError("预算和数量上限必须为非负数")
    prices = _prices(history)
    existing = {e.id: e for e in edges}
    risks = {}
    for name, risk in candidates:
        _string(name, "候选 ID")
        if risk not in RISKS:
            raise ValueError("风险只接受 low、medium、high")
        risks[name] = max(risks.get(name, "low"), risk, key=RISKS.index)
    evidence = {}
    observed_ms = 0
    if report:
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
            evidence = {name: (state, reason) for name, state, reason in _feedback(data)}
            if data.get("mode") in ("worktree", "staged"):
                due = set(existing if required is None else required)
                for row in data["results"]:
                    ms = row.get("elapsed_ms", 0)
                    if type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0:
                        raise ValueError("报告的 elapsed_ms 应为非负数")
                    if row["id"] in due:
                        observed_ms += ms
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("relcheck 报告字段不完整") from exc

    jobs, decisions = [], []

    def offer(priority, name, reason, actions, node=None):
        item = {"id": name, "reason": reason}
        if node is not None:
            item["node"] = node
        jobs.append((priority, item, actions))

    for name, (state, reason) in evidence.items():
        if name not in existing or state == "review":
            decisions.append({"id": name, "action": "review", "reason":
                              reason if name in existing else "报告和当前清单的 ID 不匹配"})
        elif state == "missed":
            offer(0, name, reason, ("strengthen",))
    index = DependencyIndex(root)
    for name, node in dict.fromkeys(tuple(pair) for pair in dependencies_to_add):
        edge = existing.get(name)
        if not isinstance(edge, ScriptEdge):
            raise ValueError(f"{name} 必须是已登记的 python-check 关系")
        node = _node(node, f"{name}.watch")
        if _covered(index, edge, node):
            decisions.append({"id": name, "action": "reuse", "node": node,
                              "reason": "已被节点或静态依赖覆盖"})
        else:
            offer(1, name, "补触发路径即可", ("watch",), node)

    for name, risk in risks.items():
        if name in existing or name in evidence:
            if evidence.get(name, ("reuse",))[0] == "reuse" and name in existing:
                decisions.append({"id": name, "action": "reuse", "reason": "复用同 ID 的行为约定"})
        elif risk == "low":
            decisions.append({"id": name, "action": "defer", "reason": "低风险，暂不增加维护负担"})
        elif risk == "high":
            offer(2, name, "高风险新约定", ("calibrated", "basic"))
        else:
            offer(3, name, "普通新约定", ("basic",))

    # Existing commitments remain mandatory even when predicted to exceed budget.
    # Prior wall time is a floor, not a second charge for the same work.
    reserved = {"tokens": prices["maintain"]["tokens"],
                "seconds": max(prices["maintain"]["seconds"], math.ceil(observed_ms / 1000))}
    available_tokens = max(0, tokens - reserved["tokens"])
    available_seconds = max(0, seconds - reserved["seconds"])
    spent_tokens = spent_seconds = count = additions = 0
    for _, item, options in sorted(jobs, key=lambda job: job[0]):
        action = None
        if count >= limit:
            reason = "已达本轮行动上限"
        elif "basic" in options and max_edges is not None and len(existing) + additions >= max_edges:
            reason = "已达关系总数上限"
        else:
            reason = "剩余时间或 token 不足"
            for choice in options:
                price = prices[choice]
                if (spent_tokens + price["tokens"] <= available_tokens
                        and spent_seconds + price["seconds"] <= available_seconds):
                    action = choice
                    spent_tokens += price["tokens"]
                    spent_seconds += price["seconds"]
                    count += 1
                    additions += int("basic" in options)
                    break
        if action is None:
            item["reason"] += "，" + reason
        elif action != options[0]:
            item["reason"] += "，预算仅够基础检查"
        decisions.append({**item, "action": action or "defer"})

    return {"budget": {"tokens": tokens, "seconds": seconds},
            "reserved": reserved, "observed_verification_ms": round(observed_ms, 2),
            "estimated": {"tokens": spent_tokens, "seconds": spent_seconds},
            "registered": len(existing), "additions": additions,
            "prices": prices, "decisions": decisions}


def add_parser(commands):
    parser = commands.add_parser("plan", help="按剩余时间和 token 预算规划可选的建边工作")
    parser.add_argument("--config", type=Path, default=Path("relations.toml"))
    parser.add_argument("--tokens", type=int, required=True)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--limit", type=int, default=3, help="本轮最多建议几项工作")
    parser.add_argument("--max-edges", type=int, help="限制新增后关系总数，不删除已有关系")
    parser.add_argument("--candidate", nargs=2, action="append", default=[], metavar=("ID", "RISK"),
                        help="候选行为 ID 和风险 low/medium/high，可重复")
    parser.add_argument("--dependency", nargs=2, action="append", default=[], metavar=("ID", "NODE"),
                        help="已有检查和可能需要补充的监视点，可重复")
    parser.add_argument("--history", type=Path, help="Agent 实际开销 JSONL")
    parser.add_argument("--report", type=Path, help="同一项目的 verify 或 calibrate 报告")
    parser.add_argument("--staged", action="store_true", help="基于暂存区规划，并列出必验项")
    parser.add_argument("--json", action="store_true")


def run_plan(args):
    config = args.config.absolute()
    root = config.parent.resolve()
    local_costs = root / "relcheck-costs.jsonl"
    history = args.history or (local_costs if local_costs.is_file() else None)
    with TemporaryDirectory(prefix="relcheck-plan-") as tmp:
        selection = None
        if args.staged:
            from .staged import prepare
            if config.name != "relations.toml":
                raise ValueError("--staged 只支持 relations.toml")
            selection = prepare(root, Path(tmp))
            root = selection.root
            config = root / "relations.toml"
        edges = parse_config(config.read_text(encoding="utf-8")) if config.exists() else []
        required = [e.id for e in selection.edges] if selection else None
        result = propose(edges, root, tokens=args.tokens, seconds=args.seconds,
                         candidates=args.candidate, dependencies_to_add=args.dependency,
                         report=args.report, history=history, limit=args.limit,
                         max_edges=args.max_edges, required=required)
        if selection:
            result["required"] = required
            result["reviews"] = selection.reviews
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if selection:
        print(f"暂存区仍需验证 {len(result['required'])} 条，待复核 {len(result['reviews'])} 条。")
    reserve = result["reserved"]
    if any(reserve.values()):
        print(f"已有关系预计占用 {reserve['tokens']} token、{reserve['seconds']} 秒，优先保留。")
    for item in result["decisions"]:
        action = item["action"]
        if action in ACTIONS or action == "review":
            label = ACTIONS.get(action, "先复核")
            node = " " + item["node"] if "node" in item else ""
            print(f"{item['id']}  {label}{node}  {item['reason']}")
        elif action == "defer" and item["reason"].startswith("校准漏检"):
            print(f"{item['id']}  漏检尚未解决  {item['reason']}")
    counts = [sum(item["action"] == a for item in result["decisions"]) for a in ("reuse", "defer")]
    cost = result["estimated"]
    remaining_tokens = max(0, args.tokens - reserve["tokens"])
    remaining_seconds = max(0, args.seconds - reserve["seconds"])
    source = "历史或默认估计" if history else "示例估计"
    print(f"可选工作（{source}）{cost['tokens']}/{remaining_tokens} token，{cost['seconds']}/{remaining_seconds} 秒。"
          f"新增 {result['additions']}，复用 {counts[0]}，暂缓 {counts[1]}。")
    return 0
