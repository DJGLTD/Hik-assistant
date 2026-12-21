import pytest

from scripts.version import next_version, parse_version


@pytest.mark.parametrize("version", ["10.0.0", "0.10.0", "0.0.10", "1.2", "1.2.3-beta.4", "01.2.3"])
def test_invalid_versions(version):
    with pytest.raises(ValueError):
        parse_version(version)


@pytest.mark.parametrize(
    ("version", "component", "expected"),
    [
        ("1.1.2", "patch", "1.1.3"),
        ("1.2.9", "patch", "1.3.0"),
        ("1.9.9", "patch", "2.0.0"),
        ("1.9.4", "minor", "2.0.0"),
        ("1.2.8", "minor", "1.3.0"),
        ("1.2.8", "major", "2.0.0"),
    ],
)
def test_version_increment(version, component, expected):
    assert next_version(version, component) == expected


@pytest.mark.parametrize("component", ["patch", "minor", "major"])
def test_version_space_exhaustion(component):
    with pytest.raises(ValueError, match="exhausted"):
        next_version("9.9.9", component)
