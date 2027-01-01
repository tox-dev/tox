"""This package handles provisioning an appropriate tox version per requirements."""

from __future__ import annotations

__lazy_modules__ = [
    "contextlib",
    "filelock",
    "importlib.metadata",
    "json",
    "locale",
    "logging",
    "packaging.requirements",
    "packaging.utils",
    "packaging.version",
    "pathlib",
    "urllib.parse",
    f"{__spec__.parent}.config.loader.memory",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.execute.api",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.report",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.tox_env.api",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.tox_env.errors",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.tox_env.python.pip.req_file",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.util.file_view",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.util.path",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.util.redact",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import json
import locale
import logging
import sys
from contextlib import nullcontext
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast
from urllib.parse import urlsplit

from filelock import FileLock
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from .config.loader.memory import MemoryLoader
from .execute.api import StdinSource
from .plugin import impl
from .report import HandledError
from .tox_env.api import ensure_tox_dir, work_dir_link_error
from .tox_env.errors import Skip
from .tox_env.python.pip.req_file import PythonDeps
from .util.file_view import PACKAGE_STAGING_DIR, repair_staging_path
from .util.path import ensure_private_dir, is_junction
from .util.redact import redact_argv

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from importlib.metadata import Distribution
    from urllib.parse import SplitResult

    from .session.state import State
    from .tox_env.python.runner import PythonRun
    from .util.json_types import JsonValue


# pip records only these URL fragment hashes in direct_url.json.
_PIP_HASH_ALGORITHMS: Final[frozenset[str]] = frozenset({
    "md5",
    "sha1",
    "sha224",
    "sha256",
    "sha384",
    "sha512",
})


@impl
def tox_add_option(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--no-provision",
        default=False,
        const=True,
        nargs="?",
        metavar="REQ_JSON",
        help="do not perform provision, but fail and if a path was provided write provision metadata as JSON to it",
    )
    parser.add_argument(
        "--no-recreate-provision",
        dest="no_recreate_provision",
        help="if recreate is set do not recreate provision tox environment",
        action="store_true",
    )
    parser.add_argument(
        "-r",
        "--recreate",
        dest="recreate",
        help="recreate the tox environments",
        action="store_true",
    )


def provision(state: State) -> int | bool:
    # remove the dev and marker to allow local development of the package
    """Provision a tox environment that hosts tox, when the running tox does not satisfy the requirements.

    :param state: the state of the run

    :returns: ``False`` when the running tox satisfies the requirements, else the outcome of the provisioned run

    :raises tox.report.HandledError: when the package staging directory cannot be repaired

    """
    state.conf.core.add_config(
        keys=["min_version", "minversion"],
        of_type=Version,
        # do not include local version specifier (because it's not allowed in version spec per PEP-440)
        default=None,  # Optional[Version] translates to object
        desc="Define the minimal tox version required to run",
    )
    state.conf.core.add_config(
        keys="provision_tox_env",
        of_type=str,
        default=".tox",
        desc="Name of the virtual environment used to provision a tox.",
    )

    def add_tox_requires_min_version(reqs: list[Requirement]) -> list[Requirement]:
        min_version = state.conf.core.get_optional("min_version", Version)
        reqs.append(Requirement(f"tox{f'>={min_version}' if min_version else ''}"))
        return reqs

    state.conf.core.add_config(
        keys="requires",
        of_type=list[Requirement],
        factory=PythonDeps.provision_requirement,
        default=[],
        desc="Dependencies the Python environment hosting tox must satisfy, provisioned when missing",
        post_process=add_tox_requires_min_version,
    )

    from .plugin.manager import MANAGER  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

    MANAGER.tox_add_core_config(state.conf.core, state)
    # the provisioned tox does the packaging and may be a release without the staging repair, so repair first
    core = state.conf.core
    try:
        repair_staging_path(core["temp_dir"] / PACKAGE_STAGING_DIR, core["tox_root"], core["work_dir"])
    except (PermissionError, NotADirectoryError) as exc:
        raise HandledError(str(exc)) from exc

    requires = state.conf.core.get("requires", list[Requirement])
    missing = _get_missing(requires)

    loader = MemoryLoader(  # these configuration values are loaded from in-memory always (no file conf)
        base=[],  # disable inheritance for provision environments
        skip_install=True,  # no packaging, including artifacts selected with --installpkg
        # use our own dependency specification
        deps=PythonDeps(requires, root=state.conf.core["tox_root"]),
        pass_env=["*"],  # do not filter environment variables, will be handled by provisioned tox
    )
    if state.conf.options.no_recreate_provision:  # otherwise the env's recreate setting applies, defaulting to -r
        loader.raw["recreate"] = False
    provision_tox_env = state.conf.core.get("provision_tox_env", str)
    state.conf.memory_seed_loaders[provision_tox_env].append(loader)
    state.envs._mark_provision(  # ruff:ignore[private-member-access]  # internal access
        bool(missing), provision_tox_env
    )

    if not missing:
        if remainder := state.conf.options.remainder:
            msg = (
                f"unrecognized arguments: {' '.join(redact_argv(remainder))}\n"
                "hint: if you tried to pass arguments to a command use -- to separate them from tox ones"
            )
            raise HandledError(msg)
        return False

    deps: Final[str] = redact_argv([", ".join(f"{p}{'' if v is None else f' ({v})'}" for p, v in missing)])[0]
    miss_msg = f"is missing [requires (has)]: {deps}"

    no_provision: bool | str = state.conf.options.no_provision
    if no_provision:
        msg = f"provisioning explicitly disabled within {sys.executable}, but {miss_msg}"
        if isinstance(no_provision, str):
            msg += f" and wrote to {no_provision}"
            minversion = next(
                (
                    spec.version
                    for req in requires
                    if canonicalize_name(req.name) == "tox" and (not req.marker or req.marker.evaluate())
                    for spec in req.specifier
                    if spec.operator in {">=", "=="}
                ),
                None,
            )
            requires_dict = {
                "minversion": minversion,
                "requires": [str(i) for i in requires],
            }
            Path(no_provision).write_text(
                json.dumps(requires_dict, indent=4), encoding=locale.getpreferredencoding(do_setlocale=False)
            )
        raise HandledError(msg)

    logging.warning("will run in automatically provisioned tox, host %s %s", sys.executable, miss_msg)
    return run_provision(provision_tox_env, state)


def _get_missing(requires: list[Requirement]) -> list[tuple[Requirement, str | None]]:
    missing: list[tuple[Requirement, str | None]] = []
    for package in requires:
        if package.marker and not package.marker.evaluate():
            continue
        package_name = canonicalize_name(package.name)
        try:
            dist = distribution(package_name)
        except PackageNotFoundError:
            missing.append((package, None))
        else:
            if package.url is not None:
                if not _installed_from_url(dist, package.url):
                    missing.append((package, dist.version))
            elif not package.specifier.contains(dist.version, prereleases=True):
                missing.append((package, dist.version))
    return missing


def _installed_from_url(dist: Distribution, url: str) -> bool:
    try:
        info: Final[JsonValue] = json.loads(dist.read_text("direct_url.json") or "null")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return False
    if not isinstance(info, dict) or not isinstance(installed := info.get("url"), str):
        return False
    if not any(isinstance(info.get(kind), dict) for kind in ("vcs_info", "archive_info", "dir_info")):
        return False
    if isinstance(vcs_info := info.get("vcs_info"), dict) and isinstance(vcs := vcs_info.get("vcs"), str):
        installed = f"{vcs}+{installed}"
        if isinstance(revision := vcs_info.get("requested_revision"), str):
            installed = f"{installed}@{revision}"
    requested, _, fragment = url.partition("#")
    if installed != requested:
        try:
            parts: Final[SplitResult] = urlsplit(requested)
        except ValueError:
            return False
        if "@" not in parts.netloc or installed != parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]).geturl():
            return False
        if not isinstance(info.get("archive_info"), dict) or not any(
            algorithm in _PIP_HASH_ALGORITHMS for algorithm, _ in _fragment_fields(fragment)
        ):
            msg = "cannot verify the installed origin of a credentialed direct URL without an archive hash"
            raise HandledError(msg)
    return _origin_fragment_matches(info, fragment)


def _fragment_fields(fragment: str) -> list[tuple[str, str]]:
    # pip retains percent escapes and plus signs in the recorded subdirectory.
    fields: Final[list[tuple[str, str]]] = []
    for part in fragment.split("&"):
        key, separator, value = part.partition("=")
        if separator:
            fields.append((key, value))
    return fields


def _origin_fragment_matches(info: dict[str, JsonValue], fragment: str) -> bool:
    fields: Final[list[tuple[str, str]]] = _fragment_fields(fragment)
    if (next((value for key, value in fields if key == "subdirectory"), None) or None) != info.get("subdirectory"):
        return False
    hash_fragment: Final[tuple[str, str] | None] = next(
        ((key, value) for key, value in fields if key in _PIP_HASH_ALGORITHMS), None
    )
    if hash_fragment is None:
        return True
    archive_info: Final[JsonValue] = info.get("archive_info")
    if not isinstance(archive_info, dict):
        return False
    algorithm, expected = hash_fragment
    hashes: Final[JsonValue] = archive_info.get("hashes")
    actual = hashes.get(algorithm) if isinstance(hashes, dict) else None
    if actual is None and isinstance(legacy_hash := archive_info.get("hash"), str):
        legacy_algorithm, _, legacy_value = legacy_hash.partition("=")
        if legacy_algorithm == algorithm:
            actual = legacy_value
    return isinstance(actual, str) and actual.lower() == expected.lower()


def run_provision(name: str, state: State) -> int:
    tox_env: PythonRun = cast("PythonRun", state.envs[name])
    if link_msg := work_dir_link_error(tox_env.core, tox_env.options):
        raise HandledError(link_msg)
    # virtualenv builds the provisioning environment inside it, and fails with a traceback when a file is in the way
    ensure_tox_dir(tox_env.core["work_dir"], tox_env.core["tox_root"])
    env_dir: Final[Path] = tox_env.env_dir
    logging.info("will run in a automatically provisioned python environment under %s", env_dir)
    # setup replaces or refuses a link at the environment directory; locking first would create the lock in its target
    linked: Final[bool] = env_dir.is_symlink() or is_junction(env_dir)
    if not linked:
        ensure_private_dir(env_dir)
    with nullcontext() if linked else FileLock(env_dir / "file.lock"):
        try:
            return _setup_and_execute(tox_env, state)
        except Skip as exception:
            msg = f"cannot provision tox environment {tox_env.conf['env_name']} because {exception}"
            raise HandledError(msg) from exception
        finally:
            tox_env.teardown()


def _setup_and_execute(tox_env: PythonRun, state: State) -> int:
    tox_env.setup()
    # only after setup, which may have replaced a link at the environment directory
    env_python = tox_env.env_python()
    # -m adds the start directory to sys.path, where another user may have planted a module.
    args: list[str] = [str(env_python), "-P" if tox_env.base_python.version_info >= (3, 11) else "-I", "-m", "tox"]
    if state.conf.options.is_colored and "--colored" not in state.args:
        args.extend(["--colored", "yes"])
    # Provisioning continues the same run, so it needs the work directory a nested tox would ignore.
    args.extend(["--workdir", str(tox_env.core["work_dir"])])
    args.extend(state.args)
    outcome = tox_env.execute(cmd=args, stdin=StdinSource.user_only(), show=True, run_id="provision", cwd=Path.cwd())
    return cast("int", outcome.exit_code)


__all__ = [
    "provision",
]
