import copy

import pytest

from evaluator import testcopy
from evaluator.testcopy import Refused, check_isolated, guard

P = testcopy.PROJECT
GOOD = {
    "name": P,
    "services": {
        "web": {"ports": [{"host_ip": "127.0.0.1", "published": "8001"}],
                "volumes": [{"type": "volume", "source": "media"}], "networks": {"default": None}},
        "hr-assistant": {"networks": {"assistant": None, "default": None}},
        "hr-mcp": {"ports": [{"host_ip": "127.0.0.1", "published": "8201"}],
                   "networks": {"assistant": None, "default": None}},
        "assistant-db": {"networks": {"assistant": None}, "volumes": [
            {"type": "bind", "source": "/x/db/bootstrap.sql", "read_only": True}]},
    },
    "volumes": {"media": {"name": f"{P}_media"}},
    "networks": {"default": {"name": f"{P}_default"}, "assistant": {"name": f"{P}_assistant"}},
}  # fmt: skip


@pytest.mark.parametrize("project", ["horilla-hr", "hr-assistant", "horilla-video", "", "HORILLA-EVAL", P + "2"])
def test_the_reset_refuses_every_other_project(project):
    with pytest.raises(Refused):
        guard(project)


def test_the_reset_accepts_the_test_copy():
    guard(P)


def test_refusing_runs_no_docker_command(monkeypatch):
    monkeypatch.setattr(testcopy.subprocess, "run", lambda *a, **k: pytest.fail("docker was called"))
    with pytest.raises(Refused):
        testcopy.reset("horilla-hr")


def test_only_objects_labelled_as_the_test_copy_may_be_removed():
    label = {"com.docker.compose.project": P}
    testcopy.guard_object("x", label)
    for wrong in ({}, None, {"com.docker.compose.project": "horilla-hr"}):
        with pytest.raises(Refused):
            testcopy.guard_object("x", wrong)


def test_a_separate_copy_is_accepted():
    check_isolated(GOOD)


def broken(path, value):
    config = copy.deepcopy(GOOD)
    at = config
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = value
    return config


@pytest.mark.parametrize("path, value", [
    (["name"], "horilla-hr"),
    (["volumes", "media", "name"], "horilla-hr_media"),
    (["networks", "default", "name"], "horilla-hr_default"),
    (["networks", "default", "external"], True),
    (["services", "web", "ports"], [{"host_ip": "127.0.0.1", "published": "8000"}]),
    (["services", "web", "ports"], [{"published": "8001"}]),
    (["services", "web", "ports"], [{"host_ip": "127.0.0.1", "published": "8201"}]),
    (["services", "hr-mcp", "ports"], [{"host_ip": "127.0.0.1", "published": "8200"}]),
    (["services", "hr-mcp", "ports"], [{"host_ip": "0.0.0.0", "published": "8201"}]),
    (["services", "hr-mcp", "networks"], {"horilla": None}),
    (["services", "web", "volumes"], [{"type": "bind", "source": "/x/horilla-hr"}]),
    (["services", "web", "networks"], {"other": None}),
])  # fmt: skip
def test_anything_shared_with_the_normal_stack_is_refused(path, value):
    with pytest.raises(Refused):
        check_isolated(broken(path, value))
