from __future__ import annotations

__lazy_modules__ = [
    "packaging.markers",
    "packaging.pylock",
    "tomllib",
    "tox.tox_env.errors",
    "tox.util.redact",
    "urllib.parse",
]

import tomllib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

from packaging.markers import UndefinedComparison, default_environment
from packaging.pylock import Package, PylockValidationError
from packaging.pylock import Pylock as PackagingPylock

from tox.tox_env.errors import Fail
from tox.util.redact import redact_argv

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from packaging.pylock import PackageArchive, PackageVcs


@dataclass(frozen=True, kw_only=True, slots=True)
class Pylock:
    """A ``pylock.toml`` lock file, from which the requirements are installed.

    :param path: the path of the lock file
    :param extras: the extras to install from the lock file
    :param groups: the dependency groups to install from the lock file
    :param marker_env: the environment markers to resolve the lock file with

    """

    path: Path
    extras: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()
    marker_env: dict[str, str] = field(default_factory=dict)

    def install_lines(self) -> list[str]:
        """Return pip requirement lines for the packages this environment locks.

        :returns: the requirement lines of the locked packages

        :raises Fail: when the lock file is invalid or incompatible with the target

        """
        entries: Final[list[tuple[str, list[str]]]] = [self._to_entry(pkg) for pkg in self._active_packages()]
        if all(hashes for _, hashes in entries):
            # pip's hash-checking mode is all-or-nothing for a requirements file: verify when every line can carry
            # a hash, otherwise fall back to unverified installs (directory/VCS sources cannot be hashed)
            return [f"{line} {' '.join(f'--hash={h}' for h in hashes)}" for line, hashes in entries]
        return [line for line, _ in entries]

    def _to_entry(self, pkg: Package) -> tuple[str, list[str]]:
        if pkg.directory is not None:
            uri: Final[str] = self._to_uri(pkg.directory.path, pkg.directory.subdirectory)
            return (f"-e {uri}" if pkg.directory.editable else f"{pkg.name} @ {uri}"), []
        if pkg.vcs is not None:
            vcs: Final[PackageVcs] = pkg.vcs
            self._check_tokens(
                pkg,
                {
                    "vcs type": vcs.type,
                    "vcs url": vcs.url,
                    "vcs commit-id": vcs.commit_id,
                    "vcs subdirectory": vcs.subdirectory or None,
                },
            )
            return f"{pkg.name} @ {self._to_vcs_url(vcs)}", []
        if pkg.archive is not None:
            archive: Final[PackageArchive] = pkg.archive
            self._check_tokens(pkg, {"archive url": archive.url, "archive subdirectory": archive.subdirectory or None})
            return f"{pkg.name} @ {self._to_archive_url(archive)}", self._hash_options(pkg, archive.hashes)
        hashes: Final[list[str]] = [
            h
            for dist in (pkg.sdist, *(pkg.wheels or []))
            if dist is not None
            for h in self._hash_options(pkg, dist.hashes)
        ]
        return (str(pkg.name) if pkg.version is None else f"{pkg.name}=={pkg.version}"), hashes

    def _to_uri(self, path: str | Path, subdirectory: str | None = None) -> str:
        # PEP 751 stores paths relative to the lock file; the subdirectory is the project root within it
        target = self.path.parent / path
        if subdirectory is not None:
            target /= subdirectory
        return target.resolve().as_uri()

    def _check_tokens(self, pkg: Package, fields: Mapping[str, str | None]) -> None:
        # pip reads whitespace here as another requirement or option.
        for name, value in fields.items():
            if value is not None and (not value or any(char.isspace() or not char.isprintable() for char in value)):
                msg = (
                    f"invalid pylock file {self.path}: package {pkg.name!r} {name} {redact_argv([value])[0]!r}"
                    " must be non-empty and contain no whitespace or control characters"
                )
                raise Fail(msg)

    def _to_vcs_url(self, vcs: PackageVcs) -> str:
        location: Final[str] = vcs.url if vcs.url is not None else self._to_uri(vcs.path or ".")
        url: Final[str] = f"{vcs.type}+{location}@{vcs.commit_id}"
        return url if vcs.subdirectory is None else f"{url}#subdirectory={vcs.subdirectory}"

    def _to_archive_url(self, archive: PackageArchive) -> str:
        url: Final[str] = archive.url if archive.url is not None else self._to_uri(archive.path or ".")
        return url if archive.subdirectory is None else f"{url}#subdirectory={archive.subdirectory}"

    def _hash_options(self, pkg: Package, hashes: Mapping[str, str] | None) -> list[str]:
        options: Final[list[str]] = []
        for algorithm, value in (hashes or {}).items():
            self._check_tokens(pkg, {"hash algorithm": algorithm, f"{algorithm} hash": value})
            options.append(f"{algorithm}:{value}")
        return options

    def _active_packages(self) -> list[Package]:
        try:
            parsed: Final[PackagingPylock] = PackagingPylock.from_dict(
                tomllib.loads(self.path.read_text(encoding="utf-8-sig"))
            )
        except (UnicodeDecodeError, tomllib.TOMLDecodeError, PylockValidationError) as exc:
            msg = f"invalid pylock file {self.path}: {redact_argv([str(exc)])[0]}"
            raise Fail(msg) from exc
        self._check_target(parsed)
        # PEP 751: when no dependency groups are selected, the lock's default-groups apply
        groups: Final[frozenset[str]] = self.groups or frozenset(parsed.default_groups or ())
        return [pkg for pkg in parsed.packages if self._is_active(pkg, groups)]

    def _check_target(self, lock: PackagingPylock) -> None:
        if lock.requires_python is not None:
            version: Final[str] = self._target_python_version()
            if not lock.requires_python.contains(version, prereleases=True):
                msg = f"target Python {version} does not satisfy requires-python {lock.requires_python} in {self.path}"
                raise Fail(msg)
        if lock.environments is None:
            return
        try:
            if any(marker.evaluate(self.marker_env, context="requirement") for marker in lock.environments):
                return
        except (KeyError, UndefinedComparison) as exc:
            msg = f"invalid environments in {self.path}: {exc}"
            raise Fail(msg) from exc
        msg = f"target does not match any environments in {self.path}"
        raise Fail(msg)

    def _target_python_version(self) -> str:
        version: Final[str] = self.marker_env.get("python_full_version") or default_environment()["python_full_version"]
        # Untagged Python builds can end in a bare +, which needs a local version label for PEP 440.
        return f"{version}local" if version.endswith("+") else version

    def _is_active(self, pkg: Package, groups: frozenset[str]) -> bool:
        env: dict[str, str | frozenset[str]] = {**self.marker_env}
        if self.extras:
            env["extras"] = self.extras
        if groups:
            env["dependency_groups"] = groups
        if pkg.marker is not None and not pkg.marker.evaluate(env, context="lock_file"):
            return False
        if pkg.requires_python is not None:
            return pkg.requires_python.contains(self._target_python_version(), prereleases=True)
        return True

    def file_urls(self) -> list[str]:
        """Return where the locked wheels and source distributions are, except for the files on PyPI.

        :returns: the URLs of the files

        :raises Fail: when the lock file is invalid or incompatible with the target

        """
        pypi_files_host: Final[str] = "files.pythonhosted.org"
        urls: Final[set[str]] = set()
        packages: Final[list[Package]] = self._active_packages()
        # pip checks a link's hash even outside hash-checking mode, so only add it when install_lines turns that mode on
        hashed: Final[bool] = all(hashes for _, hashes in map(self._to_entry, packages))
        for pkg in packages:
            for dist in (pkg.sdist, *(pkg.wheels or [])):
                if dist is None:
                    continue
                if dist.path:
                    # keep a symlink's own name, because pip reads the package and version from it
                    target = self.path.parent / dist.path
                    urls.add(
                        _with_hash((target.parent.resolve() / target.name).as_uri(), dist.hashes if hashed else None)
                    )
                # the configured index, which can be a mirror, has the PyPI files
                elif dist.url is not None and self._url_host(pkg, dist.url) != pypi_files_host:
                    urls.add(_with_hash(dist.url, dist.hashes if hashed else None))
        return sorted(urls)

    def _url_host(self, pkg: Package, url: str) -> str | None:
        try:
            return urlsplit(url).hostname
        except ValueError:  # its message can hold credentials from the URL
            msg = f"invalid pylock file {self.path}: package {pkg.name!r} has a malformed file url"
            raise Fail(msg) from None


def _with_hash(url: str, hashes: Mapping[str, str] | None) -> str:
    # pip ranks a link whose hash --hash allows above an index file with the same name and version; --hash takes
    # only these algorithms, and a URL's own fragment already carries its hash
    algorithm: Final[str | None] = next(
        (name for name in ("sha256", "sha384", "sha512") if name in (hashes or {})), None
    )
    if hashes is None or algorithm is None or urlsplit(url).fragment:
        return url
    return f"{url}#{algorithm}={hashes[algorithm]}"


__all__ = [
    "Pylock",
]
