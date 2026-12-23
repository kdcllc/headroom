import json
import subprocess

from headroom.core import privileged


def _fake_helper(monkeypatch, lines):
    out = "\n".join(json.dumps(x) if isinstance(x, dict) else x for x in lines)
    monkeypatch.setattr(privileged, "_invoke",
                        lambda args, stdin: subprocess.CompletedProcess(args, 0, out, ""))


LINES = [{"id": "apt.clean", "size_bytes": 5}, {"id": "snap.retain", "value": 3},
         {"id": "timeshift.info", "value": {"snapshots": 2, "device": "sda1", "free_bytes": None}},
         "not json", {"size_bytes": 9}, {"id": "x", "size_bytes": "big"}]


def test_scan_sizes_keeps_int_contract(monkeypatch):
    _fake_helper(monkeypatch, LINES)
    assert privileged.scan_sizes() == {"apt.clean": 5}


def test_scan_all_returns_non_size_values(monkeypatch):
    _fake_helper(monkeypatch, LINES)
    sizes, values = privileged.scan_all()
    assert sizes == {"apt.clean": 5}
    assert values == {"snap.retain": 3,
                      "timeshift.info": {"snapshots": 2, "device": "sda1", "free_bytes": None}}
