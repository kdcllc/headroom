"""App ↔ root helper contract (ADR 0001): the two deployables agree on action ids and limits.

The helper is a separate, stdlib-only program, so nothing is shared in code; this test is the
contract. It fails when a cleaner definition names an action the helper refuses, passes a parameter
the helper does not accept, or lets a preference reach a value outside the helper's bounds.
"""

import pytest

from headroom.infrastructure.config import BOUNDS, DEFAULTS
from headroom.infrastructure.registry import default_data_dir, load_registry

from .conftest import load_helper


@pytest.fixture(scope="module")
def helper():
    return load_helper()


def _root_actions():
    reg = load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)
    out = []
    for c in reg.cleaners:
        for o in c.options:
            for ra in (o.root_action, o.root_fallback):
                if ra:
                    out.append((o.id, ra))
    return out


ROOT_ACTIONS = _root_actions()


def test_the_registry_has_root_actions():
    assert len(ROOT_ACTIONS) >= 20


def test_every_validated_action_has_an_implementation(helper):
    assert set(helper.PARAMS) == set(helper.ACTIONS)


@pytest.mark.parametrize("option_id,action", ROOT_ACTIONS, ids=[o for o, _a in ROOT_ACTIONS])
def test_registry_actions_and_params_are_accepted_by_the_helper(helper, option_id, action):
    assert action["id"] in helper.PARAMS, f"{option_id}: helper has no action {action['id']!r}"
    accepted = helper.PARAMS[action["id"]]
    params = action.get("params") or {}
    assert set(params) <= set(accepted), f"{option_id}: helper ignores or refuses {set(params) - set(accepted)}"
    # with the shipped defaults, the exact plan the app sends must validate
    resolved = {k: DEFAULTS[v[1:]] if isinstance(v, str) and v.startswith("$") else v
                for k, v in params.items()}
    helper.validate_plan({"actions": [{"id": action["id"], **resolved}]})


@pytest.mark.parametrize("option_id,action", [(o, a) for o, a in ROOT_ACTIONS
                                              if any(isinstance(v, str) and v.startswith("$")
                                                     for v in (a.get("params") or {}).values())],
                         ids=lambda x: x if isinstance(x, str) else "")
def test_preference_bounds_stay_inside_the_helpers_limits(helper, option_id, action):
    for param, value in action["params"].items():
        if not (isinstance(value, str) and value.startswith("$")):
            continue
        key = value[1:]
        lo, hi = BOUNDS[key]
        _kind, hlo, hhi, _default = helper.PARAMS[action["id"]][param]
        assert hlo <= lo and hi <= hhi, (f"{option_id}: preference {key} allows {lo}..{hi}, "
                                         f"the helper accepts {param} {hlo}..{hhi}")
