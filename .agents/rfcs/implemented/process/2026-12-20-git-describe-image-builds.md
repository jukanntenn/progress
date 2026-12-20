# RFC: Image builds carry the git describe string of a committed tree

Status: implemented

English | [中文](2026-12-20-git-describe-image-builds.zh.md)

## Problem

`docker/build.py` passed `git rev-parse HEAD` as the `GIT_SHA` build arg and fell back to the string `unknown` whenever git failed, so a copied directory or a zero-commit checkout built as successfully as a repository and nothing in the image said which. The script never looked at the working tree: a build from uncommitted changes shipped under the sha of a commit that was not what was built, and deploy automation then compared that sha with the HEAD of the deploying checkout — two statements about commits that said nothing about the trees either side actually had.

The build also ran through buildx with `--platform`, `--all-platforms`, builder inspection, and QEMU checks, so a cross-platform local push produced an arm64 image under emulation, although both deployment hosts are amd64 and the release pipeline builds arm64 on a native runner. Registry aliases and an owner derived from the git remote added argument resolution to a tool whose deployment pulls from one registry.

## Decision

### The version string is git's output, verbatim

`docker/build.py` runs `git describe --tags --always` at the repository root and passes the output, unmodified, as the `VERSION` build arg. No fallback string exists: a directory that is not a repository, or a repository without commits, exits 2 with describe's own error. `docker/Dockerfile` declares `ARG VERSION=undefined`, so a build that passes no version — the CI smoke build, a manual `docker build` — reports `undefined`; `release.yml` passes the pushed git tag, which is what describe prints at a tagged commit.

### Only a clean tree builds

`git status --porcelain=v1 --untracked-files=all` printing anything refuses the build with exit 2 and the status lines naming the files. Describe runs first, so an unresolvable version fails with its own cause instead of a dirty listing. Together the two gates make the version string name exactly what was built: the committed tree of one commit.

### One build host, one platform, then push each tag

The script runs the native `docker build`; buildx, builder inspection, QEMU checks, and platform flags are gone, and the image matches the build host's architecture — amd64 on the deployment hosts. `--push` tags the image with the registry prefix, loads it into the local daemon, and pushes each tag with `docker push`, stopping at the first failure with exit 1; the built image stays in the daemon, so the retry is a push. Without `--push` the names carry no registry prefix. `DEFAULT_REGISTRY` and `registry_url` in `devops/ansible/group_vars/` name the same registry.

### Deploy verification runs the same command

`devops/ansible/main.yml` calls the playbook-adjacent `verify_build` module on the host: it compares the `build` field of `/api/v1/version` with the output of `git describe --tags --always` on the deploying checkout, which the `ansible.builtin.pipe` lookup runs with the playbook directory as its working directory (`-e verify_build=no` skips the comparison). `/api/v1/version` reports the build arg as `build`; `version` stays the package version, and `build` reads `undefined` outside an image.

## Testing

`tests/unit/test_build.py` drives `main()` through a fake `subprocess.run`: the build command's shape, the version build arg, tag naming in both modes, gate ordering, and push sequencing, with an autouse guard that fails any unpatched subprocess call. `tests/component/test_build_gates.py` runs the two gates against real repositories — tagged, untagged, zero-commit, non-repository, modified, untracked, and ignored files. `tests/component/test_verify_build.py` feeds the live `/api/v1/version` response to the `verify_build` module, and `TestDockerfileContract` pins the `VERSION` build-arg name shared by the script and the Dockerfile.

## Alternatives considered

**Keep the sha and add only the clean-tree gate.** Lost: a sha names a commit but not a release. `git describe` carries the nearest tag and the distance from it, so an operator reads a deployed image at a glance, and one command serves both the build and the verification.

**Mark dirty builds with `git describe --dirty` instead of refusing.** Lost: the built-in flag ignores untracked files, so a tree dirty only by untracked files would build as clean and share a version string with the truly clean build; refusing is the only gate that holds.

**buildx pinned to `linux/amd64`.** Lost: a pinned platform on a build host of another architecture means emulation, the path this change removes, and a native build cannot produce an image that no deployment host runs.

**Publish amd64 only from CI as well.** Lost: CI builds arm64 on a native GitHub runner, so the release costs no emulation, and external consumers of the GHCR and Docker Hub images are not bound to this project's deployment hosts.

**`version` carrying the describe string.** Lost: it would drop the package version, and outside an image the field could only read `undefined`; `build` keeps the two identities apart. `build_version` and `git_describe` lost to `build` on length and on hiding the command behind the value.

**Keep the registry aliases.** Lost: the deployment pulls from one registry, the release registries are written by CI, and a plain `--registry host[/namespace]` covers every remaining case without resolution code.

## Consequences

- A build requires a committed checkout: work in progress cannot ship as `:main`, and the version string names the commit it was built from.
- Verification names the commit, not the tree: local edits on the deploying checkout after the build change nothing. The controller must sit on the built commit with its tags fetched — without tags, `--always` prints the abbreviated sha and the comparison fails loudly.
- `/api/v1/version` no longer carries `git_sha`; a consumer that read it reads `build`. In this repository that is the `verify_build` module alone.
- Images built locally are amd64. [Two-tier deployments](../architecture/2026-10-03-two-tier-deployments-staging-oect-production-fn.md) keep pulling the rolling `:main` tag from the internal registry, and `release.yml` stays the only producer of published multi-arch images.
- The local tool no longer pushes to GHCR or Docker Hub; release publishing lives in CI.
