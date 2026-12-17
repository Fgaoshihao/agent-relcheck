"""Offline guardrails for the dedicated Mac sidecar."""
from types import SimpleNamespace
import sys
from unittest.mock import Mock

import pytest

from evaluation.swe_milestone import adapter, mac_network


def test_lima_forces_only_the_official_oauth_pin(monkeypatch):
    setup = Mock(image_name="pinned-base")
    setup._framework.get_network_endpoint_url.return_value = mac_network.ENDPOINT
    setup._sni_sidecar_name.return_value = "trial-snitun"
    official = SimpleNamespace(__file__="/harness/sni_tunnel.py",
                                SNI_TUNNELABLE_DOMAINS={"chatgpt.com"},
                                tunnel_plan=lambda url, cidrs: None)
    container = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "harness.e2e",
                        SimpleNamespace(container_setup=container, sni_tunnel=official))
    monkeypatch.setenv("SWE_MILESTONE_QUARANTINE", "1")
    monkeypatch.setenv("SWE_MILESTONE_DENY_CIDRS", "104.16.0.0/12")
    run = Mock()
    monkeypatch.setattr(mac_network.subprocess, "run", run)
    mac_network.start_sidecar(setup)
    args = run.call_args.args[0]
    assert args.count("-v") == 1 and args[args.index("-v") + 1].endswith(":/sni_tunnel.py:ro")
    assert "-e" not in args and "--publish" not in args and "auth.json" not in str(args)
    assert container.tunnel_plan(mac_network.ENDPOINT, ["104.16.0.0/12"]) == "chatgpt.com"
    assert container.tunnel_plan("https://registry.npmjs.org", ["104.16.0.0/12"]) is None
    assert container.tunnel_plan(mac_network.ENDPOINT, []) is None
    setup._framework.get_network_endpoint_url.return_value = "https://example.net"
    with pytest.raises(RuntimeError):
        mac_network.start_sidecar(setup)
    assert run.call_count == 1


def test_lockdown_failure_cannot_be_replaced_by_proxy_success(monkeypatch):
    class Native:
        def verify_network_lockdown(self):
            raise RuntimeError("blocked by official gate")
    mod = SimpleNamespace(ContainerSetup=Native, PatchEvaluator=SimpleNamespace)
    probe = Mock()
    monkeypatch.setattr(mac_network, "verify_route", probe)
    adapter._mac_runtime(mod, proxy=True)
    with pytest.raises(RuntimeError, match="official gate"):
        mod.ContainerSetup().verify_network_lockdown()
    probe.assert_not_called()


def test_only_sklearn_setup_shell_gets_package_proxy(monkeypatch):
    def original(packages):
        return "apt-get install " + packages

    module = SimpleNamespace(apt_install_script=original)
    monkeypatch.setitem(sys.modules, "harness.e2e", SimpleNamespace(container_setup=module))

    class Native:
        def lock_network(self):
            script = module.apt_install_script("iptables")
            assert script.endswith(original("iptables"))
            assert ("https_proxy=" in script) == (self.repo_name == adapter.PROJECTS["scikit-learn"])
            assert module.apt_install_script("python3-minimal") == original("python3-minimal")
            raise RuntimeError("official check failed")

    mod = SimpleNamespace(ContainerSetup=Native, PatchEvaluator=SimpleNamespace)
    adapter._mac_runtime(mod, proxy=True)
    for name in adapter.PROJECTS.values():
        setup = mod.ContainerSetup()
        setup.repo_name = name
        with pytest.raises(RuntimeError, match="official check failed"):
            setup.lock_network()
        assert module.apt_install_script is original


def test_route_requires_live_verified_response(monkeypatch):
    setup = SimpleNamespace(_sni_tunnel_host="chatgpt.com", _sni_tunnel_sidecar_ip="172.17.0.9",
                            container_name="solver")
    result = SimpleNamespace(returncode=0, stdout="401\n")
    monkeypatch.setattr(mac_network.subprocess, "run", Mock(return_value=result))
    assert mac_network.verify_route(setup) == 401
    result.stdout = "403"
    with pytest.raises(RuntimeError):
        mac_network.verify_route(setup)
    result.stdout = "200"
    result.returncode = 1
    with pytest.raises(RuntimeError):
        mac_network.verify_route(setup)
