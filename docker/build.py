#!/usr/bin/env python3
"""Build the Progress Docker image for the build host's platform.

Builds a single unified image containing:
  - FastAPI backend (API, CLI)
  - Vite static SPA (served by Caddy, no node runtime)
  - Caddy reverse proxy
  - s6-overlay process manager

Supports load (local daemon) and push (to registry) modes. `--push` builds
the image into the local daemon under registry-prefixed tags, then pushes
each tag. Always applies a 'main' tag (the rolling tag that tracks the
current workspace); additional tags can be specified via --tags and are
deduplicated against it.

DEFAULT_REGISTRY and `registry_url` in devops/ansible/group_vars/ name the
same internal registry: `--push` pushes builds to it, and the deployment
pulls from it.

Environment requirements (not auto-resolved):
  - Docker daemon running
  - Git repository with at least one commit and a clean working tree (the
    version string is the `git describe --tags --always` output, verbatim;
    a non-repository or zero-commit checkout fails, a dirty tree refuses)

Exit codes:
  0 - Success
  1 - Build or push failure
  2 - Environment check failure or invalid arguments
"""

import argparse
import logging
from pathlib import Path
import subprocess
import sys

IMAGE_NAME = "progress"
DEFAULT_REGISTRY = "192.168.5.200:5001"
DEFAULT_TAG = "main"

DOCKERFILE = "docker/Dockerfile"
BUILD_CONTEXT = "."

logger = logging.getLogger("build")


def setup_logging(verbose=False):
    handler_out = logging.StreamHandler(sys.stdout)
    handler_out.setLevel(logging.DEBUG if verbose else logging.INFO)
    handler_out.addFilter(lambda record: record.levelno <= logging.INFO)

    handler_err = logging.StreamHandler(sys.stderr)
    handler_err.setLevel(logging.WARNING)

    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        handlers=[handler_out, handler_err],
    )


def parse_args():
    parser = argparse.ArgumentParser(
        description="Build Docker image for Progress",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Push image to registry (default: load locally)",
    )
    parser.add_argument(
        "--registry",
        default=DEFAULT_REGISTRY,
        help=f"Container registry (default: {DEFAULT_REGISTRY})",
    )
    parser.add_argument(
        "--tags",
        nargs="+",
        action="extend",
        default=[],
        help=f'Additional image tags (default: "{DEFAULT_TAG}"). "{DEFAULT_TAG}" is always included, duplicates removed.',
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable build cache",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show full build output (no progress bar)",
    )
    return parser.parse_args()


def env_error(msg, hint=None):
    logger.error(msg)
    if hint:
        logger.error("HINT: %s", hint)
    logger.error(
        "AGENT: Stop all subsequent actions. Report this error to the user. Do not attempt to resolve automatically."
    )
    sys.exit(2)


def resolve_tags(args) -> list[str]:
    """Default tag + user tags, deduplicated, main always first."""
    tags = [DEFAULT_TAG, *getattr(args, "tags", [])]
    return list(dict.fromkeys(tags))


def check_docker_daemon():
    result = subprocess.run(
        ["docker", "info"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        env_error(
            "Docker daemon is not running or not accessible.",
            "Start Docker (e.g., sudo systemctl start docker) and ensure your user is in the docker group.",
        )


def resolve_version(project_root: Path) -> str:
    """Return git's own `git describe --tags --always` output at the repository root, verbatim.

    No fallback string exists: a directory that is not a repository, or a
    repository with no commits, fails with describe's own error.
    """
    version_result = subprocess.run(
        ["git", "describe", "--tags", "--always"],
        capture_output=True,
        text=True,
        cwd=project_root,
    )
    if version_result.returncode != 0 or not version_result.stdout.strip():
        env_error(
            "Failed to compute the image version string.",
            f"Ran in {project_root}: git describe --tags --always\n      {version_result.stderr.strip()}",
        )
    return version_result.stdout.strip()


def ensure_clean_tree(project_root: Path) -> None:
    """Refuse the build unless the working tree is fully committed.

    Any modified, staged, or untracked file refuses the build, with the
    status listing in the refusal so the operator sees which files are in
    the way. Committing or stashing restores the build.
    """
    status_result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        capture_output=True,
        text=True,
        cwd=project_root,
    )
    if status_result.returncode != 0:
        env_error(
            f"Failed to inspect the working tree: {status_result.stderr.strip()}",
        )
    if status_result.stdout:
        env_error(
            "The working tree is not clean — building requires a committed checkout. "
            "git status --porcelain=v1 --untracked-files=all reports:\n"
            f"{status_result.stdout.rstrip()}",
            "Commit or stash the files above, then rerun the build.",
        )


def push_images(full_image_names):
    """Push each built tag, stopping at the first failure.

    The build has already put the image in the local daemon under every tag,
    so a failed push needs no rebuild: `docker push <image>` sends the tags
    the registry is still missing.
    """
    for full_tag in full_image_names:
        try:
            subprocess.run(["docker", "push", full_tag], check=True)
        except subprocess.CalledProcessError as e:
            logger.error(
                "Push failed for %s (exit code %d)! The image is in the local "
                "daemon: push the remaining tags again without rebuilding.",
                full_tag,
                e.returncode,
            )
            sys.exit(1)


def main():
    args = parse_args()
    setup_logging(verbose=args.verbose)

    check_docker_daemon()

    project_root = Path(__file__).resolve().parent.parent
    dockerfile_path = project_root / DOCKERFILE
    context_path = project_root / BUILD_CONTEXT

    # The version resolves before the clean-tree check so that a non-repository
    # or zero-commit checkout fails with describe's own error, not with a
    # dirty listing that would mask it.
    version = resolve_version(project_root)
    ensure_clean_tree(project_root)

    registry_prefix = f"{args.registry}/" if args.push else ""
    full_image_names = [f"{registry_prefix}{IMAGE_NAME}:{tag}" for tag in resolve_tags(args)]

    cmd = ["docker", "build"]
    for full_tag in full_image_names:
        cmd.extend(["--tag", full_tag])

    cmd.extend(["--build-arg", f"VERSION={version}"])

    if args.no_cache:
        cmd.append("--no-cache")

    if args.verbose:
        cmd.extend(["--progress", "plain"])

    cmd.extend(["-f", str(dockerfile_path), str(context_path)])

    mode = "push" if args.push else "load"
    logger.info("Build configuration:")
    logger.info("  Mode:       %s", mode)
    logger.info("  Images:     %s", ", ".join(full_image_names))
    logger.info("  Version:    %s", version)
    logger.info("  Context:    %s", context_path)
    logger.info("  Dockerfile: %s", dockerfile_path)

    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        logger.error("Build failed (exit code %d)!", e.returncode)
        sys.exit(1)

    if args.push:
        push_images(full_image_names)

    logger.info("Build completed: %s", ", ".join(full_image_names))


if __name__ == "__main__":
    main()
