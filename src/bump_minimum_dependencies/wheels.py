"""Decide whether a release has wheels for the platforms a project supports."""

__all__ = [
    "DEFAULT_PLATFORMS",
    "PLATFORMS",
    "WheelTarget",
    "allows_python",
    "has_compatible_wheel",
    "has_only_pure_wheels",
    "lowest_python_version",
    "missing_wheel_targets",
    "targets_for_marker",
    "wheel_targets",
]

import dataclasses
import functools
from collections.abc import Iterable
from dataclasses import dataclass

from packaging.markers import Marker
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags, mac_platforms
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from bump_minimum_dependencies.utils import ReleaseFile

_MANYLINUX_GLIBC_MINOR = 28
"""Wheels built for glibc 2.28 (``manylinux_2_28``) or older are accepted."""

_MACOS_VERSION = (14, 0)
"""Wheels built for macOS 14 or older are accepted."""

_MUSLLINUX_MUSL_MINOR = 2
"""Wheels built for musl 1.2 (``musllinux_1_2``) or older are accepted."""

# Legacy manylinux tags and the glibc minor version each is an alias for,
# from PEP 600.
_LEGACY_MANYLINUX = {"manylinux2014": 17, "manylinux2010": 12, "manylinux1": 5}

# The highest minor version of Python 3, and the highest micro version of
# each minor version, tried when looking for the lowest allowed Python.
_MAX_PYTHON3_MINOR = 99
_MAX_MICRO = 99


def _manylinux_platforms(arch: str) -> list[str]:
    """
    Get the manylinux platform tags compatible with glibc 2.28 on an
    architecture, newest first.

    Examples
    --------
    >>> _manylinux_platforms("x86_64")[:2]
    ['manylinux_2_28_x86_64', 'manylinux_2_27_x86_64']
    """
    platforms = [
        f"manylinux_2_{minor}_{arch}" for minor in range(_MANYLINUX_GLIBC_MINOR, 4, -1)
    ]
    platforms.extend(
        f"{legacy}_{arch}"
        for legacy, minor in _LEGACY_MANYLINUX.items()
        if minor <= _MANYLINUX_GLIBC_MINOR
    )
    return platforms


def _musllinux_platforms(arch: str) -> list[str]:
    """
    Get the musllinux platform tags compatible with musl 1.2 on an
    architecture, newest first.

    Examples
    --------
    >>> _musllinux_platforms("x86_64")
    ['musllinux_1_2_x86_64', 'musllinux_1_1_x86_64', 'musllinux_1_0_x86_64']
    """
    return [
        f"musllinux_1_{minor}_{arch}" for minor in range(_MUSLLINUX_MUSL_MINOR, -1, -1)
    ]


PLATFORMS: dict[str, tuple[str, ...]] = {
    "linux-x86_64": tuple(_manylinux_platforms("x86_64")),
    "linux-aarch64": tuple(_manylinux_platforms("aarch64")),
    "linux-musl-x86_64": tuple(_musllinux_platforms("x86_64")),
    "linux-musl-aarch64": tuple(_musllinux_platforms("aarch64")),
    "macos-arm64": tuple(mac_platforms(_MACOS_VERSION, "arm64")),
    "macos-x86_64": tuple(mac_platforms(_MACOS_VERSION, "x86_64")),
    "windows-amd64": ("win_amd64",),
    "windows-arm64": ("win_arm64",),
}
"""
The platform tags accepted for each named platform.

Linux platforms accept manylinux wheels for glibc 2.28 or older, and
``linux-musl`` platforms (such as Alpine Linux) accept musllinux wheels
for musl 1.2 or older. macOS platforms accept wheels for macOS 14 or
older.
"""

DEFAULT_PLATFORMS: tuple[str, ...] = ("linux-x86_64", "macos-arm64", "windows-amd64")
"""The platforms checked when none are given."""


_FREE_THREADED_PYTHON: tuple[int, int] = (3, 13)
"""The first version of CPython with a free-threaded build."""


@functools.cache
def _target_tags(
    python_version: tuple[int, int], platform: str, *, free_threaded: bool = False
) -> frozenset[Tag]:
    """Get the wheel tags that CPython supports on a named platform."""
    platform_tags = PLATFORMS[platform]
    interpreter = f"cp{python_version[0]}{python_version[1]}"
    # The free-threaded build has its own ABI, such as cp313t, and packaging
    # leaves out the abi3 tags that it cannot use.
    abi = f"{interpreter}t" if free_threaded else interpreter
    return frozenset(
        [
            # The ABI is given explicitly, since otherwise packaging uses
            # the build flags of the running interpreter.
            *cpython_tags(python_version, [abi], platform_tags),
            *compatible_tags(python_version, interpreter, platform_tags),
        ]
    )


@dataclass(frozen=True)
class WheelTarget:
    """
    A version of CPython on a platform that a wheel must support.

    Parameters
    ----------
    python_version : tuple of int
        The major and minor version of CPython, such as ``(3, 13)``.

    platform : str
        A key of `PLATFORMS`, such as ``"linux-x86_64"``.

    free_threaded : bool, optional
        Whether the target is the free-threaded build of CPython,
        which is available from Python 3.13.

    Raises
    ------
    ValueError
        If ``platform`` is not a key of `PLATFORMS`.

    Examples
    --------
    >>> from packaging.tags import Tag
    >>> target = WheelTarget((3, 13), "windows-amd64")
    >>> Tag("cp310", "abi3", "win_amd64") in target.tags
    True

    The free-threaded build cannot use ``abi3`` wheels:

    >>> free_threaded = WheelTarget((3, 13), "windows-amd64", free_threaded=True)
    >>> str(free_threaded)
    'CPython 3.13t on windows-amd64'
    >>> Tag("cp310", "abi3", "win_amd64") in free_threaded.tags
    False
    """

    python_version: tuple[int, int]
    platform: str
    free_threaded: bool = False

    def __post_init__(self) -> None:
        """Check that the platform is known."""
        if self.platform not in PLATFORMS:
            known = ", ".join(PLATFORMS)
            msg = f"Unknown platform {self.platform!r}; expected one of: {known}."
            raise ValueError(msg)

    def __str__(self) -> str:
        """Describe the target, such as ``CPython 3.13 on windows-amd64``."""
        major, minor = self.python_version
        suffix = "t" if self.free_threaded else ""
        return f"CPython {major}.{minor}{suffix} on {self.platform}"

    @property
    def tags(self) -> frozenset[Tag]:
        """The wheel tags that this target can install."""
        return _target_tags(
            self.python_version, self.platform, free_threaded=self.free_threaded
        )


def lowest_python_version(requires_python: SpecifierSet | str) -> tuple[int, int]:
    """
    Get the lowest minor version of Python 3 that a ``Requires-Python``
    specifier allows.

    A minor version is allowed when any of its micro versions is, so
    ``>=3.10.2`` gives ``(3, 10)``.

    Parameters
    ----------
    requires_python : `~packaging.specifiers.SpecifierSet` or str
        The ``Requires-Python`` specifier, such as ``">=3.11"``.

    Returns
    -------
    tuple of int
        The major and minor version, such as ``(3, 11)``.

    Raises
    ------
    ValueError
        If the specifier allows no version of Python 3.

    Examples
    --------
    >>> lowest_python_version(">=3.10.2, <4")
    (3, 10)
    >>> lowest_python_version("~=2.7")
    Traceback (most recent call last):
    ...
    ValueError: Requires-Python '~=2.7' allows no version of Python 3.
    """
    specifier = SpecifierSet(str(requires_python))
    for minor in range(_MAX_PYTHON3_MINOR + 1):
        if _allows_minor(specifier, (3, minor)):
            return (3, minor)
    msg = f"Requires-Python {str(requires_python)!r} allows no version of Python 3."
    raise ValueError(msg)


def _allows_minor(specifier: SpecifierSet, python_version: tuple[int, int]) -> bool:
    """
    Return `True` if a specifier allows any micro version of a minor
    version of Python.
    """
    major, minor = python_version
    return any(
        specifier.contains(Version(f"{major}.{minor}.{micro}"))
        for micro in range(_MAX_MICRO + 1)
    )


@functools.cache
def allows_python(
    requires_python: str | None,
    python_version: tuple[int, int],
    *,
    ignore_upper_bounds: bool = False,
) -> bool:
    """
    Check whether a ``Requires-Python`` specifier allows a minor version
    of Python.

    A minor version is allowed when any of its micro versions is. Upper
    bounds count too, as they do for installers such as pip, unless
    ``ignore_upper_bounds`` is `True`.

    Parameters
    ----------
    requires_python : str or `None`
        The ``Requires-Python`` specifier of a file. A missing or
        invalid specifier allows every version, since installers
        cannot apply it either.

    python_version : tuple of int
        The major and minor version, such as ``(3, 13)``.

    ignore_upper_bounds : bool, optional
        If `True`, ignore ``<`` and ``<=`` clauses, as uv does when it
        checks the ``Requires-Python`` of dependencies.

    Returns
    -------
    bool
        `True` if the specifier allows the version.

    Examples
    --------
    >>> allows_python(">=3.14", (3, 13))
    False
    >>> allows_python(">=3.10.2", (3, 10))
    True
    >>> allows_python(None, (3, 13))
    True
    >>> allows_python("<3.13,>=3.9", (3, 13), ignore_upper_bounds=True)
    True
    """
    if not requires_python:
        return True
    try:
        specifier = SpecifierSet(requires_python)
    except InvalidSpecifier:
        return True
    if ignore_upper_bounds:
        specifier = SpecifierSet(
            ",".join(str(s) for s in specifier if s.operator not in {"<", "<="})
        )
    return _allows_minor(specifier, python_version)


def wheel_targets(
    requires_python: SpecifierSet | str,
    platforms: Iterable[str] = DEFAULT_PLATFORMS,
    *,
    free_threaded: bool = False,
) -> list[WheelTarget]:
    """
    Get the targets that a release must have wheels for: the lowest
    version of Python that a project supports, on each platform.

    Parameters
    ----------
    requires_python : `~packaging.specifiers.SpecifierSet` or str
        The project's ``Requires-Python`` specifier.

    platforms : iterable of str, optional
        Keys of `PLATFORMS`. Defaults to `DEFAULT_PLATFORMS`.

    free_threaded : bool, optional
        If `True`, also add a target on each platform for the
        free-threaded build of the lowest version of Python that the
        project supports and that has one (3.13 or newer).

    Returns
    -------
    list of `WheelTarget`
        One target for each platform, followed by the free-threaded
        targets, if any.

    Raises
    ------
    ValueError
        If ``requires_python`` allows no version of Python 3, or, with
        ``free_threaded``, no version with a free-threaded build, or a
        platform is not a key of `PLATFORMS`.

    Examples
    --------
    >>> [str(target) for target in wheel_targets(">=3.12", ["linux-x86_64"])]
    ['CPython 3.12 on linux-x86_64']
    >>> [
    ...     str(target)
    ...     for target in wheel_targets(">=3.12", ["linux-x86_64"], free_threaded=True)
    ... ]
    ['CPython 3.12 on linux-x86_64', 'CPython 3.13t on linux-x86_64']
    """
    platforms = tuple(platforms)
    python_version = lowest_python_version(requires_python)
    targets = [WheelTarget(python_version, platform) for platform in platforms]
    if free_threaded:
        free_threaded_python = _lowest_free_threaded_python(requires_python)
        targets.extend(
            WheelTarget(free_threaded_python, platform, free_threaded=True)
            for platform in platforms
        )
    return targets


def _lowest_free_threaded_python(
    requires_python: SpecifierSet | str,
) -> tuple[int, int]:
    """
    Get the lowest minor version of Python that a ``Requires-Python``
    specifier allows and that has a free-threaded build.

    Examples
    --------
    >>> _lowest_free_threaded_python(">=3.14")
    (3, 14)
    >>> _lowest_free_threaded_python("<3.13")
    Traceback (most recent call last):
    ...
    ValueError: Requires-Python '<3.13' allows no version of Python with a free-threaded build (3.13 or newer).
    """
    specifier = SpecifierSet(str(requires_python))
    major, first_minor = _FREE_THREADED_PYTHON
    for minor in range(first_minor, _MAX_PYTHON3_MINOR + 1):
        if _allows_minor(specifier, (major, minor)):
            return (major, minor)
    msg = (
        f"Requires-Python {str(requires_python)!r} allows no version of Python "
        f"with a free-threaded build ({major}.{first_minor} or newer)."
    )
    raise ValueError(msg)


def _wheels(
    files: Iterable[str | ReleaseFile],
) -> list[tuple[frozenset[Tag], str | None]]:
    """
    Get the tags and ``Requires-Python`` of each wheel among some files.
    Files that are not wheels, and wheels with invalid names, are left
    out.
    """
    wheels: list[tuple[frozenset[Tag], str | None]] = []
    for file in files:
        if isinstance(file, ReleaseFile):
            filename, requires_python = file.filename, file.requires_python
        else:
            filename, requires_python = file, None
        if not filename.endswith(".whl"):
            continue
        try:
            tags = parse_wheel_filename(filename)[3]
        except (InvalidVersion, InvalidWheelFilename):
            continue
        wheels.append((tags, requires_python))
    return wheels


def missing_wheel_targets(
    files: Iterable[str | ReleaseFile],
    targets: Iterable[WheelTarget],
) -> list[WheelTarget]:
    """
    Get the targets that none of the wheels of a release can be
    installed on.

    A wheel can be installed on a target when one of its tags is
    supported there and its ``Requires-Python``, if known, allows the
    target's Python version.

    Parameters
    ----------
    files : iterable of str or `~bump_minimum_dependencies.utils.ReleaseFile`
        The files of one release, or their names when their
        ``Requires-Python`` is not known. Files that are not wheels,
        and wheels with invalid names, are ignored.

    targets : iterable of `WheelTarget`
        The targets to check.

    Returns
    -------
    list of `WheelTarget`
        The targets with no compatible wheel, in the order given.

    Examples
    --------
    >>> targets = wheel_targets(">=3.12", ["linux-x86_64", "windows-amd64"])
    >>> [
    ...     str(t)
    ...     for t in missing_wheel_targets(["a-1.0-cp312-cp312-win_amd64.whl"], targets)
    ... ]
    ['CPython 3.12 on linux-x86_64']
    """
    wheels = _wheels(files)
    return [
        target
        for target in targets
        if not any(
            not tags.isdisjoint(target.tags)
            and allows_python(requires_python, target.python_version)
            for tags, requires_python in wheels
        )
    ]


def has_only_pure_wheels(files: Iterable[str | ReleaseFile]) -> bool:
    """
    Check whether a release has wheels, all of them pure Python.

    A pure-Python wheel has the ABI tag ``none`` and the platform tag
    ``any``, such as ``py3-none-any``.

    Parameters
    ----------
    files : iterable of str or `~bump_minimum_dependencies.utils.ReleaseFile`
        The files of one release, or their names. Files that are not
        wheels, and wheels with invalid names, are ignored.

    Returns
    -------
    bool
        `True` if the release has at least one wheel and every wheel is
        pure Python.

    Examples
    --------
    >>> has_only_pure_wheels(["a-1.0-py3-none-any.whl", "a-1.0.tar.gz"])
    True
    >>> has_only_pure_wheels(
    ...     ["a-1.0-py3-none-any.whl", "a-1.0-cp313-cp313-win_amd64.whl"]
    ... )
    False
    >>> has_only_pure_wheels(["a-1.0.tar.gz"])
    False
    """
    wheels = _wheels(files)
    return bool(wheels) and all(
        tag.abi == "none" and tag.platform == "any"
        for tags, _ in wheels
        for tag in tags
    )


def has_compatible_wheel(
    files: Iterable[str | ReleaseFile],
    targets: Iterable[WheelTarget],
) -> bool:
    """
    Check whether a release has a wheel that can be installed on each
    target.

    Parameters
    ----------
    files : iterable of str or `~bump_minimum_dependencies.utils.ReleaseFile`
        The files of one release, or their names. See
        `missing_wheel_targets`.

    targets : iterable of `WheelTarget`
        The targets to check.

    Returns
    -------
    bool
        `True` if every target has a compatible wheel.

    Examples
    --------
    >>> has_compatible_wheel(["a-1.0-py3-none-any.whl"], wheel_targets(">=3.13"))
    True
    >>> has_compatible_wheel(["a-1.0.tar.gz"], wheel_targets(">=3.13"))
    False
    """
    return not missing_wheel_targets(files, targets)


# The values of environment markers on each operating system that
# platforms in PLATFORMS are named after: sys_platform, platform_system
# and os_name.
_MARKER_SYSTEMS = {
    "linux": ("linux", "Linux", "posix"),
    "macos": ("darwin", "Darwin", "posix"),
    "windows": ("win32", "Windows", "nt"),
}


def _marker_environment(
    python_version: tuple[int, int, int], platform: str
) -> dict[str, str]:
    """
    Get the values of environment markers for CPython on a named
    platform.

    The operating system is the part of ``platform`` before the first
    hyphen, and the machine is the part after the last one.

    Examples
    --------
    >>> env = _marker_environment((3, 13, 0), "windows-amd64")
    >>> env["sys_platform"], env["platform_machine"], env["python_version"]
    ('win32', 'AMD64', '3.13')
    """
    system = platform.split("-", maxsplit=1)[0]
    machine = platform.rsplit("-", maxsplit=1)[-1]
    sys_platform, platform_system, os_name = _MARKER_SYSTEMS[system]
    full_version = ".".join(str(n) for n in python_version)
    return {
        "implementation_name": "cpython",
        "implementation_version": full_version,
        "os_name": os_name,
        # Windows reports the machine in upper case, such as AMD64.
        "platform_machine": machine.upper() if system == "windows" else machine,
        "platform_python_implementation": "CPython",
        "platform_release": "",
        "platform_system": platform_system,
        "platform_version": "",
        "python_full_version": full_version,
        "python_version": f"{python_version[0]}.{python_version[1]}",
        "sys_platform": sys_platform,
    }


def targets_for_marker(
    targets: Iterable[WheelTarget], marker: Marker | str
) -> list[WheelTarget]:
    """
    Get the targets that a requirement with an environment marker is
    installed on.

    A target is kept when the marker allows its platform. Its Python
    version is raised to the lowest minor version that the marker
    allows on that platform, such as 3.14 for
    ``python_version >= "3.14"``.

    Parameters
    ----------
    targets : iterable of `WheelTarget`
        The targets for a requirement without a marker.

    marker : `~packaging.markers.Marker` or str
        The requirement's environment marker.

    Returns
    -------
    list of `WheelTarget`
        The targets that the marker allows, in the order given. It is
        empty when the marker allows none of them.

    Examples
    --------
    >>> targets = wheel_targets(">=3.13")
    >>> [str(t) for t in targets_for_marker(targets, 'sys_platform == "win32"')]
    ['CPython 3.13 on windows-amd64']
    >>> [str(t) for t in targets_for_marker(targets[:1], 'python_version >= "3.14"')]
    ['CPython 3.14 on linux-x86_64']
    """
    marker = Marker(str(marker))
    text = str(marker)
    # Only try other Python versions when the marker can depend on them.
    depends_on_minor = "python_version" in text or "_full_version" in text
    depends_on_micro = "python_full_version" in text or "implementation_version" in text
    micros = range(_MAX_MICRO + 1) if depends_on_micro else range(1)

    kept: list[WheelTarget] = []
    for target in targets:
        major, lowest_minor = target.python_version
        last_minor = _MAX_PYTHON3_MINOR if depends_on_minor else lowest_minor
        for minor in range(lowest_minor, last_minor + 1):
            if any(
                marker.evaluate(
                    _marker_environment((major, minor, micro), target.platform)
                )
                for micro in micros
            ):
                kept.append(dataclasses.replace(target, python_version=(major, minor)))
                break
    return kept
