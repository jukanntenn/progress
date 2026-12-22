#!/usr/bin/python
from __future__ import annotations

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.urls import fetch_url

DOCUMENTATION = r"""
module: verify_build
short_description: Verify a deployed Progress instance reports the expected build
description:
  - Fetches C(/api/v1/version) from the deployed Progress instance at O(url) and fails unless its V(build) field
    equals O(build).
  - The build is baked into the image at build time, so a match proves the new image is the one serving, not merely
    that a container is up. Health is not this module's concern; the Compose healthcheck owns it.
version_added: "0.0.1"
author:
  - jukanntenn (@jukanntenn)
options:
  url:
    description: Base URL of the deployed instance, without a trailing slash.
    type: str
    required: true
  build:
    description: The build the instance must report.
    type: str
    required: true
  timeout:
    description: Seconds to wait for the version endpoint to answer.
    type: int
    default: 10
attributes:
  check_mode:
    support: full
    details:
      - The module only reads; it changes nothing.
"""

EXAMPLES = r"""
- name: Verify the deployed build
  verify_build:
    url: http://192.168.5.57:5053
    build: "{{ lookup('ansible.builtin.pipe', 'git describe --tags --always') }}"
"""

RETURN = r"""
url:
  description: The version endpoint that was queried.
  returned: always
  type: str
  sample: http://192.168.5.57:5053/api/v1/version
build:
  description: The build the instance reported, or C(none) when it could not be read.
  returned: always
  type: str
  sample: v0.0.1-387-g419073d
"""


def describe(info: dict[str, object]) -> str:
    status = info["status"]
    if status == -1:
        return str(info.get("msg", "no response"))
    return f"HTTP {status}: {info.get('body') or info.get('msg', '')}"


def check_build(module: AnsibleModule, url: str, expected: str, timeout: int) -> tuple[str | None, str]:
    response, info = fetch_url(module, url, timeout=timeout)
    if info["status"] != 200:
        return None, f"version endpoint unreachable: {describe(info)}"
    try:
        running = module.from_json(response.read()).get("build", "undefined")
    except (AttributeError, OSError, ValueError) as exc:
        return None, f"version endpoint returned an unusable body: {exc}"
    if running != expected:
        return running, f"build mismatch: expected {expected}, running {running}"
    return running, f"build matches: {running}"


def main() -> None:
    module = AnsibleModule(
        argument_spec={
            "url": {"type": "str", "required": True},
            "build": {"type": "str", "required": True},
            "timeout": {"type": "int", "default": 10},
        },
        supports_check_mode=True,
    )
    expected = module.params["build"]
    url = f"{module.params['url']}/api/v1/version"
    running, msg = check_build(module, url, expected, module.params["timeout"])
    if running == expected:
        module.exit_json(changed=False, msg=msg, url=url, build=running)
    else:
        module.fail_json(msg=msg, url=url, build=running)


if __name__ == "__main__":
    main()
