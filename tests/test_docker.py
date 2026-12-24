"""Docker cleaning: user-vs-helper routing and the exact prune argv on both paths (G-15)."""

import pytest

from headroom.infrastructure import commands
from headroom.infrastructure.registry import default_data_dir, load_registry
from headroom.infrastructure.scanner import ScanContext, scan_option

# option id -> (user argv tail, root-action dict)
CASES = {
    "docker.system": (["system", "prune", "-f"], {"id": "docker.system"}),
    "docker.images_all": (["image", "prune", "-a", "-f"], {"id": "docker.images_all"}),
    "docker.volumes": (["volume", "prune", "-f"], {"id": "docker.volumes"}),
    "docker.volumes_all": (["volume", "prune", "-a", "-f"], {"id": "docker.volumes", "all": True}),
}


@pytest.fixture
def reg():
    return load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)


def _scan(reg, policy, oid, *, helper):
    return scan_option(
        reg.option(oid), reg.cleaner("docker"), ScanContext(policy=policy, helper_available=helper, run_probes=False)
    )


@pytest.mark.parametrize("oid", CASES)
def test_user_in_docker_group_runs_docker_directly(reg, policy, monkeypatch, oid):
    monkeypatch.setattr(commands, "docker_accessible", lambda: True)
    monkeypatch.setattr(commands, "docker_api_version", lambda: (1, 43))
    monkeypatch.setattr(commands, "which", lambda tool: f"/usr/bin/{tool}")
    (r,) = _scan(reg, policy, oid, helper=True)
    assert r.commands == [["/usr/bin/docker", *CASES[oid][0]]]
    assert r.root_actions == []  # no password prompt when the user can reach the socket


@pytest.mark.parametrize("oid", CASES)
def test_user_without_socket_access_falls_back_to_helper_action(reg, policy, monkeypatch, oid):
    monkeypatch.setattr(commands, "docker_accessible", lambda: False)
    monkeypatch.setattr(commands, "docker_api_version", lambda: (1, 43))  # gate satisfied (>= 1.42)
    monkeypatch.setattr(commands, "which", lambda tool: f"/usr/bin/{tool}")
    (r,) = _scan(reg, policy, oid, helper=True)
    assert r.commands == []
    assert r.root_actions == [CASES[oid][1]]


def test_without_helper_and_socket_the_row_is_unavailable(reg, policy, monkeypatch):
    monkeypatch.setattr(commands, "docker_accessible", lambda: False)
    (r,) = _scan(reg, policy, "docker.system", helper=False)
    assert r.commands == [] and r.root_actions == [] and r.unavailable


def test_volumes_rows_need_extra_confirmation_and_all_variant_differs(reg):
    plain, every = reg.option("docker.volumes"), reg.option("docker.volumes_all")
    # fmt: off
    assert plain.extra_confirmation and every.extra_confirmation and plain.extra_confirmation != every.extra_confirmation
    # fmt: on
    assert plain.root_fallback == {"id": "docker.volumes"}
    assert every.root_fallback == {"id": "docker.volumes", "params": {"all": True}}


@pytest.mark.parametrize(
    "fn,params,argv",
    [
        ("act_docker_system", {}, ["docker", "system", "prune", "-f"]),
        ("act_docker_images_all", {}, ["docker", "image", "prune", "-a", "-f"]),
        ("act_docker_volumes", {"all": False}, ["docker", "volume", "prune", "-f"]),
        ("act_docker_volumes", {"all": True}, ["docker", "volume", "prune", "-f", "--all"]),
    ],
)
def test_helper_docker_actions_run_the_exact_prune_argv(helper, monkeypatch, fn, params, argv):
    monkeypatch.setattr(helper, "have", lambda tool: True)
    helper.run = lambda a, timeout=1800, extra_env=None: (
        helper.calls.append(a),
        timeout,
        (0, "Total reclaimed space: 2.5GB\n", ""),
    )[2]
    r = getattr(helper, fn)(params)
    assert helper.calls == [argv]
    assert r["ok"] and r["freed_bytes"] == 2_500_000_000


def test_helper_docker_failure_and_missing_docker(helper, monkeypatch):
    monkeypatch.setattr(helper, "have", lambda tool: False)
    r = helper.act_docker_system({})
    assert not r["ok"] and "not installed" in r["stderr_tail"] and helper.calls == []
    monkeypatch.setattr(helper, "have", lambda tool: True)
    helper.run = lambda a, **k: (1, "", "permission denied")
    r = helper.act_docker_volumes({"all": True})
    assert not r["ok"] and r["freed_bytes"] == 0 and "permission denied" in r["stderr_tail"]


def test_helper_plan_accepts_docker_volume_all_and_rejects_non_bool(helper):
    ok = helper.validate_plan({"actions": [{"id": "docker.volumes", "all": True}]})
    assert ok == [("docker.volumes", {"all": True})]
    with pytest.raises(helper.PlanError, match="boolean"):
        helper.validate_plan({"actions": [{"id": "docker.volumes", "all": "yes"}]})


def test_old_docker_api_hides_volumes_without_root_fallback(reg, policy, monkeypatch):
    monkeypatch.setattr(commands, "docker_accessible", lambda: True)
    monkeypatch.setattr(commands, "which", lambda tool: f"/usr/bin/{tool}")
    monkeypatch.setattr(commands, "docker_api_version", lambda: (1, 41))
    (r,) = _scan(reg, policy, "docker.volumes", helper=True)
    assert r.commands == [] and r.root_actions == [] and r.unavailable and "1.42" in r.unavailable


def test_unreachable_daemon_hides_volumes_without_root_fallback(reg, policy, monkeypatch):
    monkeypatch.setattr(commands, "docker_accessible", lambda: False)
    monkeypatch.setattr(commands, "which", lambda tool: f"/usr/bin/{tool}")
    (r,) = _scan(reg, policy, "docker.volumes", helper=True)
    assert r.commands == [] and r.root_actions == [] and r.unavailable
