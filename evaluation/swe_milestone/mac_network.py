"""Local Lima egress for the official pinned sidecar. No proxy in the solver."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ENDPOINT = "https://chatgpt.com/backend-api/codex"
# This runs *only* in the official sidecar. Its normal ClientHello filter is
# the sole public listener. The upstream loopback socket has a constant target
# and relays opaque TLS bytes. No request data can select the CONNECT address.
_SIDECAR = """
import http.client, logging, socketserver, sys, threading
sys.path.insert(0, "/")
import sni_tunnel
logging.basicConfig(level=logging.INFO)
class Upstream(socketserver.BaseRequestHandler):
    def handle(self):
        proxy = http.client.HTTPConnection("192.168.5.2", 7897, timeout=8)
        try:
            proxy.set_tunnel("chatgpt.com", 443)
            proxy.connect()
            proxy.sock.settimeout(None)
            sni_tunnel.SniTunnel._splice(self.request, proxy.sock)
        except OSError as exc:
            logging.warning("Pinned CONNECT failed: %s", type(exc).__name__)
        finally:
            proxy.close()
with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Upstream) as local:
    threading.Thread(target=local.serve_forever, daemon=True).start()
    sni_tunnel.main(["--pin", "chatgpt.com", "--listen", "0.0.0.0:443",
                     "--upstream", "127.0.0.1:%d" % local.server_address[1]])
"""

# In addition to the full official lockdown, require real certificate
# validation, a live HTTP response, and no direct route to Lima's proxy.
_PROBE = """
import http.client, os, socket, sys
if any(k.lower() in ("https_proxy", "http_proxy", "all_proxy") for k in os.environ):
    sys.exit("Unexpected solver proxy")
if socket.gethostbyname("chatgpt.com") != sys.argv[1]:
    sys.exit("Wrong endpoint route")
try:
    socket.create_connection(("192.168.5.2", 7897), timeout=2).close()
except OSError:
    pass
else:
    sys.exit("Solver can reach the unrestricted proxy")
conn = http.client.HTTPSConnection("chatgpt.com", timeout=12)
conn.request("GET", "/backend-api/codex/models?client_version=0.177.4")
status = conn.getresponse().status
conn.close()
if status not in (200, 401):
    sys.exit("Model endpoint HTTP %d" % status)
print(status)
"""


def start_sidecar(setup):
    from harness.e2e import container_setup, sni_tunnel
    if (setup._framework.get_network_endpoint_url() != ENDPOINT
            or "chatgpt.com" not in sni_tunnel.SNI_TUNNELABLE_DOMAINS
            or not os.environ.get("SWE_MILESTONE_QUARANTINE")
            or not os.environ.get("SWE_MILESTONE_DENY_CIDRS")):
        raise RuntimeError("Expected protected ChatGPT OAuth trial")
    # DNS on this Mac sometimes resolves outside the denied CDN. Require
    # the stricter pinned path even then. Never broaden the pin allowlist.
    def plan(url, cidrs):
        planned = sni_tunnel.tunnel_plan(url, cidrs)
        return "chatgpt.com" if url == ENDPOINT and cidrs else planned

    container_setup.tunnel_plan = plan
    name = setup._sni_sidecar_name()
    # Official lifecycle name, including on resume. Only re-create this
    # trial's ephemeral forwarder. No trial files or credentials live there.
    setup.stop_sni_tunnel()
    subprocess.run([
        "docker", "run", "-d", "--pull=never", "--restart", "no", "--user", "0",
        "--name", name, "-v", f"{Path(sni_tunnel.__file__).resolve()}:/sni_tunnel.py:ro",
        "--entrypoint", "python3", setup.image_name, "-I", "-c", _SIDECAR,
    ], check=True, stdout=subprocess.DEVNULL, timeout=30)


def verify_route(setup):
    ip = setup._sni_tunnel_sidecar_ip
    if setup._sni_tunnel_host != "chatgpt.com" or not ip:
        raise RuntimeError("Missing pinned ChatGPT sidecar")
    result = subprocess.run(["docker", "exec", "--user", "fakeroot", setup.container_name,
                             "python3", "-I", "-c", _PROBE, ip],
                            text=True, capture_output=True, timeout=25)
    if result.returncode or result.stdout.strip() not in ("200", "401"):
        raise RuntimeError("Network lockdown verification failed: protected OAuth route")
    print("官方隔离检查通过，TLS 证书有效，模型目录可达，做题容器不能直连代理。", flush=True)
    return int(result.stdout.strip())


def preflight(project="navidrome"):
    """Run the actual upstream lock_network against a disposable agent image."""
    from . import adapter, pilot
    home = Path(os.environ["RELCHECK_MILESTONE_HOME"]).resolve()
    harness = home / "SWE-Milestone"
    sys.path.insert(0, str(harness))
    from scripts import run_all
    from harness.e2e import orchestrator
    if (os.getenv("RELCHECK_LOCAL_VM") != "4cpu-10g" or os.getenv("UNIFIED_API_KEY")
            or os.getenv("UNIFIED_BASE_URL") or os.getenv("DOCKER_CONTEXT")
            or not os.environ.get("DOCKER_HOST", "").startswith("unix:///")):
        raise SystemExit("Expected dedicated Lima runtime with local OAuth")
    task = pilot.inspect_task(harness, home / "SWE-Milestone-data", project)
    if not pilot.docker_preflight(harness, task["classifications"], project)["ready"]:
        raise SystemExit("Pinned Docker images required")
    run_all.reject_legacy_env()
    policy = run_all.resolve_runtime_policy(task["repo"], harness)
    if policy.mode != "protected" or run_all.runtime_policy_coverage_errors(policy):
        raise SystemExit("Invalid official policy")
    env = run_all.runtime_policy_subprocess_env(policy, os.environ)
    for key in os.environ.keys() - env.keys():
        del os.environ[key]
    os.environ.update(env)
    adapter._mac_runtime(orchestrator, proxy=True)
    name = "relcheck-lockdown-" + secrets.token_hex(8)
    setup = orchestrator.ContainerSetup(
        name, f"swe-milestone/{task['repo']}__base-offline:{adapter.VERSION}",
        agent_framework_name="codex", repo_name=task["repo"])
    # No login, mounts, task queue, agent, or scorer in this short probe.
    subprocess.run(["docker", "run", "-d", "--pull=never", "--cap-add=NET_ADMIN",
                    "--sysctl", "net.ipv6.conf.all.disable_ipv6=1", "--name", name,
                    *setup.get_agent_env_vars(), setup.image_name, "tail", "-f", "/dev/null"],
                   check=True, stdout=subprocess.DEVNULL, timeout=30)
    try:
        subprocess.run(["docker", "exec", name, "sh", "-ec",
                        "id fakeroot >/dev/null 2>&1 || useradd -m -g 0 fakeroot"], check=True)
        adapter.probe_prompts(name)
        setup.lock_network()
        print(json.dumps({"official_lockdown": True, "pinned_sni": setup._sni_tunnel_host,
                          "http_status_without_login": setup.route_status, "model_calls": 0}))
    finally:
        setup.cleanup()


if __name__ == "__main__":
    import argparse
    from .adapter import PROJECTS
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", choices=PROJECTS, default="navidrome")
    preflight(parser.parse_args().project)
