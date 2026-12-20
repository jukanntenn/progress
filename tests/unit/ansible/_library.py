"""Loads a playbook-adjacent Ansible module outside Ansible, with ``ansible.module_utils`` stubbed."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import sys
import types
from typing import Any, NamedTuple

LIBRARY = Path(__file__).resolve().parents[3] / "devops" / "ansible" / "library"


class ModuleExitError(Exception):
    def __init__(self, result: dict[str, Any], failed: bool) -> None:
        super().__init__(result.get("msg"))
        self.result = result
        self.failed = failed


class Outcome(NamedTuple):
    failed: bool
    result: dict[str, Any]


class FakeAnsibleModule:
    params: dict[str, Any] = {}
    argument_spec: dict[str, Any] = {}
    supports_check_mode: bool = False
    request: tuple[str, int] | None = None

    def __init__(self, argument_spec: dict[str, Any], supports_check_mode: bool = False) -> None:
        FakeAnsibleModule.argument_spec = argument_spec
        FakeAnsibleModule.supports_check_mode = supports_check_mode
        defaults = {name: definition.get("default") for name, definition in argument_spec.items()}
        self.params = defaults | FakeAnsibleModule.params

    def fail_json(self, **result: Any) -> None:
        raise ModuleExitError(result, failed=True)

    def exit_json(self, **result: Any) -> None:
        raise ModuleExitError(result, failed=False)

    from_json = staticmethod(json.loads)


def unreachable(module: Any, url: str, timeout: int) -> tuple[None, dict[str, Any]]:
    return None, {"url": url, "status": -1, "msg": "fetch_url was not stubbed for this test"}


class _StubBasic(types.ModuleType):
    AnsibleModule = FakeAnsibleModule


class _StubUrls(types.ModuleType):
    fetch_url = staticmethod(unreachable)


def load_library_module(name: str) -> Any:
    stubs: dict[str, types.ModuleType] = {
        "ansible": types.ModuleType("ansible"),
        "ansible.module_utils": types.ModuleType("ansible.module_utils"),
        "ansible.module_utils.basic": _StubBasic("ansible.module_utils.basic"),
        "ansible.module_utils.urls": _StubUrls("ansible.module_utils.urls"),
    }
    installed = {key: sys.modules.get(key) for key in stubs}
    sys.modules.update(stubs)
    try:
        spec = importlib.util.spec_from_file_location(name, LIBRARY / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for key, previous in installed.items():
            if previous is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = previous
    return module


def served(payload: dict[str, Any]) -> tuple[io.BytesIO, dict[str, Any]]:
    return io.BytesIO(json.dumps(payload).encode()), {"status": 200}


def refused(status: int, msg: str = "") -> tuple[None, dict[str, Any]]:
    return None, {"status": status, "msg": msg}


def invoke(module: Any, response: tuple[Any, dict[str, Any]], **params: Any) -> Outcome:
    FakeAnsibleModule.params = params
    FakeAnsibleModule.request = None

    def fake_fetch_url(_module: Any, url: str, timeout: int) -> tuple[Any, dict[str, Any]]:
        FakeAnsibleModule.request = (url, timeout)
        return response

    module.fetch_url = fake_fetch_url
    try:
        module.main()
    except ModuleExitError as exited:
        return Outcome(failed=exited.failed, result=exited.result)
    raise AssertionError(f"{module.__name__} returned without exit_json or fail_json")
