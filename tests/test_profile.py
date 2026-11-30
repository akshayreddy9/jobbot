"""Tests for profile validation and the example files shipped with JobBot."""
import pytest
import yaml

from jobbot import paths
from jobbot.ai import PROVIDERS
from jobbot.profile import ProfileError, parse_profile, profile_version


def test_example_and_demo_profiles_are_valid():
    for f in (paths.ROOT / "profile.example.yaml", paths.ROOT / "demo" / "sample_profile.yaml"):
        data = parse_profile(f.read_text(encoding="utf-8"))
        assert data["name"] and data["skills"]


def test_profile_errors_are_friendly():
    with pytest.raises(ProfileError, match="formatting"):
        parse_profile("name: [unclosed")
    with pytest.raises(ProfileError, match="email"):
        parse_profile("name: A")
    with pytest.raises(ProfileError):
        parse_profile("- just a list")


def test_profile_version_changes_with_text():
    assert profile_version("a") != profile_version("b")
    assert profile_version("a") == profile_version("a")


def test_example_config_lists_every_provider():
    cfg = yaml.safe_load((paths.ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    assert cfg["ai"]["provider"] in PROVIDERS
    for name in PROVIDERS:
        if name != "demo":
            assert name in cfg["ai"], f"config.example.yaml has no section for {name}"
