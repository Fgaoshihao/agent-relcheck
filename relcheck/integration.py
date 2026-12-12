"""Install a repository-local pre-commit hook without changing Git configuration."""

from hashlib import sha256
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import NamedTemporaryFile

from .config import parse_config


def add_parser(commands):
    setup = commands.add_parser("setup", help="为已有 Git 仓库启用提交前验收")
    setup.add_argument("--config", type=Path, default=Path("relations.toml"),
                       help="仓库内的关系清单，默认当前目录的 relations.toml")
    mode = setup.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="只查看提交钩子状态")
    mode.add_argument("--remove", action="store_true", help="仅移除 setup 写入且未被编辑的钩子")


def _git(directory, *args, optional=False):
    result = subprocess.run(["git", *args], cwd=directory, text=True, capture_output=True)
    if optional and result.returncode == 1:
        return None
    if result.returncode:
        raise ValueError(f"需要已有 Git 工作区，未安装钩子。可先运行 relcheck verify。"
                         f"Git 提示 {result.stderr.strip()}")
    return result.stdout.rstrip("\n")


def _wrap(body):
    # An edited hook belongs to the user, even if the first lines still match.
    digest = sha256(body).hexdigest()
    return f"#!/bin/sh\n# relcheck setup v1 {digest}\n".encode() + body


def _script(root, config):
    # Git invokes pre-commit in the worktree root, including for nested projects.
    source = Path(__file__).resolve().parents[1]
    if source.is_relative_to(root):
        source = source.relative_to(root)
    command = shlex.join([sys.executable, "-m", "relcheck", "verify", "--staged",
                          "--config=" + config.as_posix()])
    body = f"""set -eu
case "${{GIT_INDEX_FILE:-}}" in
    ""|/*) ;;
    *) export GIT_INDEX_FILE="$PWD/$GIT_INDEX_FILE" ;;
esac
export PYTHONPATH={shlex.quote(str(source))}${{PYTHONPATH:+:$PYTHONPATH}}
exec {command}
"""
    return _wrap(body.encode())


def _install(hook, script):
    hook.parent.mkdir(exist_ok=True)
    # Publish only a complete executable. link() refuses to replace an existing file.
    with NamedTemporaryFile(dir=hook.parent) as temp:
        temp.write(script)
        temp.flush()
        os.chmod(temp.name, 0o755)
        os.link(temp.name, hook)


def _setup(args):
    directory = args.config.parent.resolve()
    root = Path(_git(directory, "rev-parse", "--show-toplevel"))
    common = _git(directory, "rev-parse", "--git-common-dir")
    hook = directory / common / "hooks" / "pre-commit"
    custom = _git(directory, "config", "--get", "core.hooksPath", optional=True)
    if custom is not None and not args.remove:
        message = f"Git 已指定 core.hooksPath={custom!r}，请在现有钩子中接入 relcheck verify --staged。"
        if args.status:
            print(message)
            return
        raise ValueError(message)
    if hook.parent.is_symlink() or hook.is_symlink() or (hook.exists() and not hook.is_file()):
        raise ValueError(f"保留已有特殊路径 {hook}，请手动检查提交钩子。")
    current = hook.read_bytes() if hook.exists() else None
    managed = current is not None and current == _wrap(current.split(b"\n", 2)[-1])
    if args.status:
        if not managed:
            print("已有自定义或修改过的提交钩子。" if current is not None else "尚未安装提交钩子。")
        else:
            state = "已启用" if os.access(hook, os.X_OK) else "缺少执行权限"
            print(f"relcheck 提交钩子{state}，{hook}\n{current.decode().splitlines()[-1]}")
        return
    if current is not None and not managed:
        raise ValueError(f"保留已有或修改过的 {hook}，请手动接入 relcheck verify --staged。")
    if args.remove:
        if managed:
            hook.unlink()
            print(f"已移除 relcheck 提交钩子 {hook}")
        else:
            print("未安装 relcheck 提交钩子，无需移除。")
        return
    if args.config.name != "relations.toml" or args.config.is_symlink():
        raise ValueError("提交钩子需要名为 relations.toml 的普通文件。")
    if not parse_config(args.config.read_text(encoding="utf-8")):
        raise ValueError("请先在 relations.toml 中登记至少一条关系。")
    config = (directory / args.config.name).relative_to(root)
    script = _script(root, config)
    if not managed:
        _install(hook, script)
    elif current != script or not os.access(hook, os.X_OK):
        raise ValueError("已保留之前的提交钩子，请先查看 setup --status，再用 setup --remove 切换。")
    print(f"已启用 relcheck 提交钩子，清单 {config}。提交前请暂存清单、检查脚本和相关文件。")


def run_setup(args) -> int:
    try:
        _setup(args)
    except (OSError, ValueError) as exc:
        print(f"[接入失败] {exc}", file=sys.stderr)
        return 2
    return 0
