"""Test wheels.py."""

import datetime as dt

import pytest

from bump_minimum_dependencies.utils import ReleaseFile
from bump_minimum_dependencies.wheels import (
    DEFAULT_PLATFORMS,
    PLATFORMS,
    WheelTarget,
    allows_python,
    has_compatible_wheel,
    has_only_pure_wheels,
    lowest_python_version,
    missing_wheel_targets,
    targets_for_marker,
    wheel_targets,
)


@pytest.mark.parametrize(
    ("requires_python", "expected"),
    [
        (">=3.13", (3, 13)),
        (">=3.10.2, <4", (3, 10)),
        (">3.11", (3, 11)),
        ("==3.12.*", (3, 12)),
        ("~=3.9", (3, 9)),
        (">=2.7, !=3.0.*, !=3.1.*", (3, 2)),
        ("", (3, 0)),
    ],
)
def test_lowest_python_version(  # ruff:ignore[D103]
    requires_python: str, expected: tuple[int, int]
) -> None:
    assert lowest_python_version(requires_python) == expected


@pytest.mark.parametrize("requires_python", ["~=2.7", "<3", ">=4"])
def test_lowest_python_version_none(requires_python: str) -> None:  # ruff:ignore[D103]
    with pytest.raises(ValueError, match="allows no version of Python 3"):
        lowest_python_version(requires_python)


def test_unknown_platform() -> None:  # ruff:ignore[D103]
    with pytest.raises(ValueError, match="Unknown platform 'solaris'"):
        WheelTarget((3, 13), "solaris")


def test_wheel_targets_default_platforms() -> None:  # ruff:ignore[D103]
    assert wheel_targets(">=3.13") == [
        WheelTarget((3, 13), platform) for platform in DEFAULT_PLATFORMS
    ]


def test_default_platforms_are_known() -> None:  # ruff:ignore[D103]
    assert set(DEFAULT_PLATFORMS) <= set(PLATFORMS)


@pytest.mark.parametrize(
    ("filename", "platform", "expected"),
    [
        ("a-1.0-cp313-cp313-musllinux_1_2_x86_64.whl", "linux-musl-x86_64", True),
        ("a-1.0-cp313-cp313-musllinux_1_1_aarch64.whl", "linux-musl-aarch64", True),
        ("a-1.0-cp313-cp313-musllinux_1_3_x86_64.whl", "linux-musl-x86_64", False),
        ("a-1.0-cp313-cp313-manylinux_2_17_x86_64.whl", "linux-musl-x86_64", False),
        ("a-1.0-cp313-cp313-musllinux_1_2_x86_64.whl", "linux-x86_64", False),
        ("a-1.0-cp313-cp313-win_arm64.whl", "windows-arm64", True),
        ("a-1.0-cp313-cp313-win_arm64.whl", "windows-amd64", False),
        ("a-1.0-cp313-cp313-win_amd64.whl", "windows-arm64", False),
    ],
)
def test_opt_in_platforms(  # ruff:ignore[D103]
    filename: str,
    platform: str,
    expected: bool,  # ruff:ignore[FBT001]
) -> None:
    assert (
        has_compatible_wheel([filename], wheel_targets(">=3.13", [platform]))
        is expected
    )


def test_opt_in_platforms_are_not_default() -> None:  # ruff:ignore[D103]
    assert not {"linux-musl-x86_64", "linux-musl-aarch64", "windows-arm64"} & set(
        DEFAULT_PLATFORMS
    )


@pytest.mark.parametrize(
    ("filename", "free_threaded", "expected"),
    [
        ("a-1.0-cp313-cp313t-manylinux_2_17_x86_64.whl", True, True),
        ("a-1.0-cp313-cp313t-manylinux_2_17_x86_64.whl", False, False),
        ("a-1.0-cp313-cp313-manylinux_2_17_x86_64.whl", True, False),
        ("a-1.0-cp310-abi3-manylinux_2_17_x86_64.whl", True, False),
        ("a-1.0-cp310-abi3-manylinux_2_17_x86_64.whl", False, True),
        ("a-1.0-py3-none-any.whl", True, True),
    ],
)
def test_free_threaded_target(  # ruff:ignore[D103]
    filename: str,
    free_threaded: bool,  # ruff:ignore[FBT001]
    expected: bool,  # ruff:ignore[FBT001]
) -> None:
    target = WheelTarget((3, 13), "linux-x86_64", free_threaded=free_threaded)
    assert has_compatible_wheel([filename], [target]) is expected


def test_wheel_targets_free_threaded() -> None:  # ruff:ignore[D103]
    assert wheel_targets(">=3.11", ["windows-amd64"], free_threaded=True) == [
        WheelTarget((3, 11), "windows-amd64"),
        WheelTarget((3, 13), "windows-amd64", free_threaded=True),
    ]
    with pytest.raises(ValueError, match="free-threaded build"):
        wheel_targets("<3.13", free_threaded=True)


@pytest.mark.parametrize(
    ("platform", "filename", "expected"),
    [
        ("linux-x86_64", "a-1.0-py3-none-any.whl", True),
        ("linux-x86_64", "a-1.0-py2.py3-none-any.whl", True),
        ("linux-x86_64", "a-1.0-cp313-none-any.whl", True),
        (
            "linux-x86_64",
            "a-1.0-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
            True,
        ),
        ("linux-x86_64", "a-1.0-cp313-cp313-manylinux2014_x86_64.whl", True),
        ("linux-x86_64", "a-1.0-cp313-cp313-manylinux1_x86_64.whl", True),
        ("linux-x86_64", "a-1.0-cp313-cp313-manylinux_2_28_x86_64.whl", True),
        ("linux-x86_64", "a-1.0-cp39-abi3-manylinux_2_17_x86_64.whl", True),
        # glibc newer than 2.28
        ("linux-x86_64", "a-1.0-cp313-cp313-manylinux_2_34_x86_64.whl", False),
        ("linux-x86_64", "a-1.0-cp313-cp313-musllinux_1_2_x86_64.whl", False),
        ("linux-x86_64", "a-1.0-cp313-cp313-manylinux_2_17_aarch64.whl", False),
        ("linux-x86_64", "a-1.0-cp312-cp312-manylinux_2_17_x86_64.whl", False),
        ("linux-x86_64", "a-1.0-cp314-cp314-manylinux_2_17_x86_64.whl", False),
        # free-threaded build
        ("linux-x86_64", "a-1.0-cp313-cp313t-manylinux_2_17_x86_64.whl", False),
        ("linux-aarch64", "a-1.0-cp313-cp313-manylinux_2_17_aarch64.whl", True),
        ("macos-arm64", "a-1.0-cp313-cp313-macosx_11_0_arm64.whl", True),
        ("macos-arm64", "a-1.0-cp313-cp313-macosx_14_0_arm64.whl", True),
        ("macos-arm64", "a-1.0-cp313-cp313-macosx_10_13_universal2.whl", True),
        # macOS newer than 14
        ("macos-arm64", "a-1.0-cp313-cp313-macosx_15_0_arm64.whl", False),
        ("macos-arm64", "a-1.0-cp313-cp313-macosx_10_13_x86_64.whl", False),
        ("macos-x86_64", "a-1.0-cp313-cp313-macosx_10_13_x86_64.whl", True),
        ("windows-amd64", "a-1.0-cp313-cp313-win_amd64.whl", True),
        ("windows-amd64", "a-1.0-cp313-cp313-win32.whl", False),
        ("windows-amd64", "a-1.0-cp313-cp313-win_arm64.whl", False),
        ("windows-amd64", "a-1.0.tar.gz", False),
        ("windows-amd64", "not-a-valid-wheel.whl", False),
    ],
)
def test_has_compatible_wheel(  # ruff:ignore[D103]
    platform: str,
    filename: str,
    expected: bool,  # ruff:ignore[FBT001]
) -> None:
    targets = [WheelTarget((3, 13), platform)]
    assert has_compatible_wheel([filename], targets) is expected


def test_missing_wheel_targets() -> None:  # ruff:ignore[D103]
    targets = wheel_targets(">=3.13")
    filenames = [
        "a-1.0.tar.gz",
        "a-1.0-cp313-cp313-win_amd64.whl",
        "a-1.0-cp313-cp313-manylinux_2_34_x86_64.whl",
    ]
    assert missing_wheel_targets(filenames, targets) == [
        WheelTarget((3, 13), "linux-x86_64"),
        WheelTarget((3, 13), "macos-arm64"),
    ]
    assert missing_wheel_targets([], []) == []


@pytest.mark.parametrize(
    ("requires_python", "python_version", "expected"),
    [
        (None, (3, 13), True),
        ("", (3, 13), True),
        (">=3.12", (3, 13), True),
        (">=3.14", (3, 13), False),
        (">=3.13.1", (3, 13), True),
        ("<3.13", (3, 13), False),
        (">=2.7,!=3.0.*,!=3.1.*", (3, 1), False),
        (">=3.6.*", (3, 13), True),  # invalid specifier
    ],
)
def test_allows_python(  # ruff:ignore[D103]
    requires_python: str | None,
    python_version: tuple[int, int],
    expected: bool,  # ruff:ignore[FBT001]
) -> None:
    assert allows_python(requires_python, python_version) is expected


@pytest.mark.parametrize(
    ("requires_python", "expected"),
    [
        pytest.param(None, [], id="no Requires-Python"),
        pytest.param(">=3.13", [], id="allows target"),
        pytest.param(">=3.14", ["linux-x86_64", "windows-amd64"], id="excludes target"),
    ],
)
def test_missing_wheel_targets_requires_python(  # ruff:ignore[D103]
    requires_python: str | None, expected: list[str]
) -> None:
    files = [
        ReleaseFile("a-1.0-py3-none-any.whl", dt.date(2025, 1, 1), requires_python),
        ReleaseFile("a-1.0.tar.gz", dt.date(2025, 1, 1)),
    ]
    targets = wheel_targets(">=3.13", ["linux-x86_64", "windows-amd64"])
    assert [t.platform for t in missing_wheel_targets(files, targets)] == expected


def test_missing_wheel_targets_any_wheel_allows() -> None:  # ruff:ignore[D103]
    files = [
        ReleaseFile("a-1.0-py3-none-any.whl", dt.date(2025, 1, 1), ">=3.14"),
        ReleaseFile("a-1.0-cp313-cp313-win_amd64.whl", dt.date(2025, 1, 1), ">=3.13"),
    ]
    targets = wheel_targets(">=3.13", ["linux-x86_64", "windows-amd64"])
    assert missing_wheel_targets(files, targets) == [
        WheelTarget((3, 13), "linux-x86_64")
    ]


@pytest.mark.parametrize(
    ("requires_python", "expected"),
    [
        ("<3.13,>=3.9", True),
        ("<=3.12", True),
        (">=3.14,<4", False),
        (">=3.9,!=3.13.*", False),
    ],
)
def test_allows_python_ignore_upper_bounds(  # ruff:ignore[D103]
    requires_python: str,
    expected: bool,  # ruff:ignore[FBT001]
) -> None:
    assert allows_python(requires_python, (3, 13), ignore_upper_bounds=True) is expected


@pytest.mark.parametrize(
    ("filenames", "expected"),
    [
        (["a-1.0-py3-none-any.whl"], True),
        (["a-1.0-py2.py3-none-any.whl", "a-1.0.tar.gz"], True),
        (["a-1.0-cp313-none-any.whl"], True),
        (["a-1.0-cp313-abi3-win_amd64.whl"], False),
        (["a-1.0-py3-none-any.whl", "a-1.0-cp313-cp313-win_amd64.whl"], False),
        (["a-1.0-py3-none-win_amd64.whl"], False),
        (["a-1.0.tar.gz"], False),
        ([], False),
    ],
)
def test_has_only_pure_wheels(  # ruff:ignore[D103]
    filenames: list[str],
    expected: bool,  # ruff:ignore[FBT001]
) -> None:
    assert has_only_pure_wheels(filenames) is expected


@pytest.mark.parametrize(
    ("marker", "expected"),
    [
        ('sys_platform == "win32"', ["CPython 3.13 on windows-amd64"]),
        (
            'platform_system != "Windows"',
            ["CPython 3.13 on linux-x86_64", "CPython 3.13 on macos-arm64"],
        ),
        ('platform_machine == "AMD64"', ["CPython 3.13 on windows-amd64"]),
        ('platform_machine == "arm64"', ["CPython 3.13 on macos-arm64"]),
        (
            'os_name == "posix" and python_version < "3.14"',
            [
                "CPython 3.13 on linux-x86_64",
                "CPython 3.13 on macos-arm64",
            ],
        ),
        (
            'python_version >= "3.14"',
            [
                "CPython 3.14 on linux-x86_64",
                "CPython 3.14 on macos-arm64",
                "CPython 3.14 on windows-amd64",
            ],
        ),
        (
            'python_full_version >= "3.15.2" and sys_platform == "darwin"',
            ["CPython 3.15 on macos-arm64"],
        ),
        ('python_version < "3.13"', []),
        ('implementation_name == "pypy"', []),
    ],
)
def test_targets_for_marker(marker: str, expected: list[str]) -> None:  # ruff:ignore[D103]
    targets = wheel_targets(">=3.13")
    assert [str(target) for target in targets_for_marker(targets, marker)] == expected


def test_targets_for_marker_other_platforms() -> None:  # ruff:ignore[D103]
    targets = wheel_targets(">=3.12", ["linux-aarch64", "macos-x86_64"])
    assert [
        str(target)
        for target in targets_for_marker(targets, 'platform_machine == "aarch64"')
    ] == ["CPython 3.12 on linux-aarch64"]
