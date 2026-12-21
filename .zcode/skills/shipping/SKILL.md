---
name: shipping
description: Ship the current work end-to-end — build & push the image, deploy, report. Use when the user asks to ship, publish, deploy, or release the current changes.
disable-model-invocation: true
---

Ship the current work in one pass: build & push → deploy → report.

1. **Gate.** Run the project's quality gates (lint, type-check, drift, tests). Any failure: stop and report immediately.
2. **Build & push.** Build and push the image with the project's tooling [build.py](../../../docker/build.py).
3. **Deploy.** Target `staging` (`hs1`) by default; a different environment only if the user names one — production (`fn`) is `-e target=prod` and is deployed only on explicit request after staging acceptance. Use the project's deploy automation — its built-in health check owns verification.
4. **Report.** Image reference, environment, outcome — one line.
