"""Record measured work locally, keeping command timings separate from Agent totals."""

from hashlib import sha256
import json
import math
from pathlib import Path

from .config import _string

try:
    import fcntl
except ImportError:  # Non-POSIX hosts must serialize writers themselves.
    fcntl = None


# Cold-start examples, not measurements. Each price covers the entire action.
DEFAULTS = {"maintain": (0, 0), "watch": (80, 5), "basic": (300, 20), "calibrated": (900, 60),
            "strengthen": (600, 40)}


def _check_number(value, field, where):
    if (type(value) not in (int, float) or value < 0
            or (type(value) is float and not math.isfinite(value))
            or (field == "tokens" and type(value) is not int)):
        raise ValueError(f"{where} {field} 无效")


def _register(item, seen, where):
    """Legacy observations without IDs are independent, even for identical costs."""
    ids = {_string(item[key], f"{where} {key}") for key in ("run_id", "report_id") if key in item}
    for identity in ids:
        if identity in seen:
            if seen[identity] != item:
                raise ValueError(f"{where} 与已有记录冲突，运行或报告 {identity} 已记账")
            return False
    for identity in ids:
        seen[identity] = item
    return True


def _records(stream, seen):
    for number, line in enumerate(stream, 1):
        if not line.strip():
            continue
        where = f"成本记录第 {number} 行"
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{where} JSON 无效") from exc
        if (not isinstance(item, dict) or not isinstance(item.get("action"), str)
                or item["action"] not in DEFAULTS):
            raise ValueError(f"{where} action 无效")
        for field in ("tokens", "seconds", "tool_seconds"):
            if item.get(field) is not None:
                _check_number(item[field], field, where)
        if _register(item, seen, where):
            yield item


def read_history(path):
    with path.open(encoding="utf-8") as stream:
        if fcntl:
            fcntl.flock(stream, fcntl.LOCK_SH)
        yield from _records(stream, {})


def _append(path, item):
    encoded = (json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8")
    with path.open("a+b") as stream:
        if fcntl:
            fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        seen = {}
        for _ in _records(stream, seen):
            pass
        if not _register(item, seen, "本次开销"):
            return False
        # Files written by hand may lack a final newline.
        if stream.tell():
            stream.seek(-1, 2)
            if stream.read() != b"\n":
                encoded = b"\n" + encoded
        stream.write(encoded)
        return True


def _codex_usage(path):
    """Count completed turns in a single local codex exec --json stream."""
    totals = {"input_tokens": 0, "output_tokens": 0}
    turns = 0
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError(f"第 {line_number} 行不是 Codex JSON 事件")
            if event.get("type") in ("turn.failed", "error"):
                raise ValueError("运行含失败事件，无法从日志获取完整用量")
            if event.get("type") != "turn.completed":
                continue
            usage = event.get("usage")
            if not isinstance(usage, dict):
                raise ValueError(f"第 {line_number} 行缺少 usage")
            for name in totals:
                count = usage.get(name)
                _check_number(count, "tokens", f"第 {line_number} 行 {name}")
                totals[name] += count
            turns += 1
    if not turns:
        raise ValueError("找不到带用量的 turn.completed 事件")
    return totals


def _measurement(args):
    item = {"action": args.cost_action, "sources": {}}
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        if (not isinstance(report, dict) or not isinstance(report.get("results"), list)
                or report.get("mode") not in ("worktree", "staged", "calibrate")
                or report.get("error") or report.get("exit_code") == 2):
            raise ValueError("需要无运行错误的 verify 或 calibrate JSON 报告")
        mode = report["mode"]
        if mode == "calibrate" and args.cost_action not in ("calibrated", "strengthen"):
            raise ValueError("校准耗时只能计入 calibrated 或 strengthen")
        _check_number(report.get("elapsed_ms"), "elapsed_ms", "报告")
        report_id = report.get("run_id")
        if report_id is None:
            content = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
            report_id = "sha256:" + sha256(content).hexdigest()
        item["report_id"] = _string(report_id, "报告 run_id")
        item["tool_seconds"] = report["elapsed_ms"] / 1000
        item["sources"]["tool_seconds"] = mode
    for field in ("tokens", "seconds"):
        value = getattr(args, field)
        if value is not None:
            _check_number(value, field, "Agent 开销")
            item[field] = value
            item["sources"][field] = "agent"
    if args.codex_jsonl:
        usage = _codex_usage(args.codex_jsonl)
        item["tokens"] = sum(usage.values())
        item["usage"] = usage
        item["sources"]["tokens"] = "codex"
    if not item["sources"]:
        raise ValueError("至少提供 --report、--tokens、--codex-jsonl、--seconds 中的一项")
    identity = args.run_id if args.run_id is not None else item.get("report_id")
    item["run_id"] = _string(identity, "--run-id")
    return item


def add_parser(commands):
    parser = commands.add_parser("record", help="记录一次动作的实测开销，供 plan 估价")
    parser.add_argument("--action", dest="cost_action", choices=DEFAULTS, required=True)
    parser.add_argument("--report", type=Path, help="verify 或 calibrate 的 JSON 报告")
    usage = parser.add_mutually_exclusive_group()
    usage.add_argument("--tokens", type=int, help="Agent 实测 token 总数")
    usage.add_argument("--codex-jsonl", type=Path, help="单次动作对应的 codex exec --json 本地日志")
    parser.add_argument("--seconds", type=float, help="整个动作的实测秒数，含工具执行")
    parser.add_argument("--run-id", help="该动作的唯一 ID，无报告时必填")
    parser.add_argument("--config", type=Path, default=Path("relations.toml"))
    parser.add_argument("--history", type=Path, help="默认写入清单旁的 relcheck-costs.jsonl")
    parser.add_argument("--json", action="store_true", help="向标准输出写入记账结果")


def run_record(args):
    path = args.history or args.config.parent / "relcheck-costs.jsonl"
    item = _measurement(args)
    written = _append(path, item)
    if args.json:
        print(json.dumps({"recorded": written, "history": str(path), "record": item},
                         ensure_ascii=False))
    else:
        status = "已记录" if written else "已记过，跳过"
        amounts = "，".join(f"{k}={item[k]} ({v})" for k, v in item["sources"].items())
        print(f"{status} {item['action']}  {amounts}  {path}")
    return 0
