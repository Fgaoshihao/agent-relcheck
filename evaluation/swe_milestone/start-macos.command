#!/bin/bash
# Run in a normal macOS Terminal, using the dedicated local runtime.
set -euo pipefail
cd "$(dirname "$0")/../.."
here="$PWD/evaluation/swe_milestone"
if [ ! -d ../.relcheck-milestone ]; then
    echo "当前目录缺少配套环境。请参阅 evaluation/swe_milestone/README.md。"
    exit 2
fi
RELCHECK_MILESTONE_HOME=$(cd ../.relcheck-milestone && pwd)
export RELCHECK_MILESTONE_HOME
rt="$RELCHECK_MILESTONE_HOME/runtime"
project=navidrome
preflight_only=false
while [ "$#" -gt 0 ]; do
    case "$1" in
        --preflight-only) preflight_only=true ;;
        --project) project="${2:-}"; [ "$#" -ge 2 ] || exit 2; shift ;;
        *) echo "不支持的参数。请用 --project navidrome 或 --project scikit-learn，可加 --preflight-only。"; exit 2 ;;
    esac
    shift
done
case "$project" in
    navidrome) pair=nav_luna_guided; count=9; instance=rc; disk=72; first=baseline ;;
    scikit-learn) pair=sklearn_luna_selective; count=12; instance=rc-sklearn; disk=150; first=relcheck ;;
    *) echo "未知项目，已停止。"; exit 2 ;;
esac
export RELCHECK_LOCAL_VM=4cpu-10g
export PATH="$rt/bin:$PATH"
export XDG_CACHE_HOME="$rt/cache" DOCKER_CONFIG="$rt/docker"
unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH UNIFIED_BASE_URL UNIFIED_API_KEY
export DOCKER_DEFAULT_PLATFORM=linux/amd64
umask 077
trap 'echo "运行在第 $LINENO 行中断，请保留上方的报错信息。" >&2' ERR
if [ ! -x "$rt/bin/limactl" ] || [ ! -x "$rt/bin/docker" ]; then
    echo "请先准备工作区旁的 macOS 容器运行环境。"
    exit 2
fi
LIMA_HOME=$(cat "$rt/lima-home" 2>/dev/null || true)
if [[ "$LIMA_HOME" != /tmp/relcheck-vm.* || ! -O "$LIMA_HOME" || -L "$LIMA_HOME" ]]; then
    LIMA_HOME=$(mktemp -d /tmp/relcheck-vm.XXXXXXXX)
    echo "$LIMA_HOME" >"$rt/lima-home"
fi
export LIMA_HOME
export DOCKER_HOST="unix://$LIMA_HOME/$instance/sock/docker.sock"
echo "SWE-Milestone · $project · 完整 $count 关 × 2 组 · $pair"
if [ "$preflight_only" = true ]; then
    echo "仅预检环境，可能下载镜像，不调用做题模型。"
else
    echo "模型 gpt-6-luna，使用本机 Codex 额度。请让终端保持打开。"
fi
if [ ! -f "$LIMA_HOME/$instance/lima.yaml" ]; then
    if [ -f "$rt/rc.yaml" ]; then
        limactl create --tty=false --name="$instance" --disk="$disk" "$rt/rc.yaml"
    else
        limactl create --tty=false --name="$instance" --cpus=4 --memory=10 --disk="$disk" --vm-type=vz --rosetta \
            --mount-only="$RELCHECK_MILESTONE_HOME/SWE-Milestone" \
            --mount-only="$RELCHECK_MILESTONE_HOME/SWE-Milestone-data:w" template:docker-rootful
    fi
fi
if ! docker info >/dev/null 2>&1; then
    if [ -f "$LIMA_HOME/$instance/vz.pid" ] && kill -0 "$(cat "$LIMA_HOME/$instance/vz.pid")" 2>/dev/null; then
        echo "专用虚拟机已经启动，Docker 还未就绪。请查看之前打开的窗口，避免重复启动。"
        exit 2
    fi
    echo "正在启动本地容器服务，首次启动需要联网安装 Docker。"
    limactl start --tty=false "$instance"
    trap 'limactl stop "$instance" || true' EXIT
fi
docker version --format 'Docker Engine {{.Server.Version}}'
if { [ "$project" = navidrome ] && [ -s "$rt/oci/index.json" ] && [ -s "$rt/oci/manifest.json" ]; } ||
   { [ "$project" = scikit-learn ] && [ -s "$rt/sklearn-oci-verified.json" ]; }; then
    # No images are loaded until the official image digest manifest has been checked.
    echo "检查已下载的官方镜像。"
    "$RELCHECK_MILESTONE_HOME/venv/bin/python" -m evaluation.swe_milestone.offline "$RELCHECK_MILESTONE_HOME" --project "$project"
fi
"$here/run.sh" check --project "$project" --first-arm "$first" --pull --agent-version 0.177.4 --retry-empty-setup --name "$pair" --use-host-login --model gpt-6-luna --output "$rt/$pair-preflight.json"
echo "正在断网试装 RelCheck，不传递登录信息。"
"$RELCHECK_MILESTONE_HOME/venv/bin/python" -c 'import sys; from evaluation.swe_milestone.adapter import probe; probe(sys.argv[1])' "$project"
echo "正在临时容器中验证官方网络隔离和模型端点，不传递登录信息或调用模型。"
"$RELCHECK_MILESTONE_HOME/venv/bin/python" -m evaluation.swe_milestone.mac_network --project "$project"
if [ "$preflight_only" = true ]; then
    exit 0
fi
echo "环境检查已通过，正在串行运行两组，首组为 $first。"
"$here/run.sh" run --project "$project" --first-arm "$first" --agent-version 0.177.4 --retry-empty-setup --name "$pair" --model gpt-6-luna --effort medium --use-host-login \
    --output "$RELCHECK_MILESTONE_HOME/$pair.json"
echo "实验结束。汇总文件保存在 $RELCHECK_MILESTONE_HOME/$pair.json"
