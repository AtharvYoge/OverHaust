"""Repository-relative path identity."""

import pytest

from packages.shared.repo_paths import (
    MATCH_EXACT_V2,
    MATCH_SUFFIX_V1,
    MATCH_SUFFIX_V1_LEGACY,
    normalize_repo_path,
    paths_match,
    same_repo_path,
    suffix_repo_path,
)


def test_exact_identity_cases():
    assert same_repo_path("src/app.py", "src/app.py") is True
    assert same_repo_path("./src/app.py", "src/app.py") is True
    assert same_repo_path("src\\app.py", "src/app.py") is True
    assert same_repo_path("  src/app.py  ", "src/app.py") is True
    assert same_repo_path("./.env", ".env") is True
    assert same_repo_path(".env", ".env") is True
    assert same_repo_path(".github/workflows/test.yml", ".github/workflows/test.yml") is True
    assert same_repo_path("pkg/src/app.py", "src/app.py") is False
    assert same_repo_path("lib/app.py", "src/app.py") is False
    assert same_repo_path("src/app.py.bak", "src/app.py") is False
    assert same_repo_path("../src/app.py", "src/app.py") is False
    assert same_repo_path("a/../src/app.py", "src/app.py") is False
    assert same_repo_path("/repo/src/app.py", "src/app.py") is False
    assert same_repo_path("C:/repo/src/app.py", "src/app.py") is False
    assert same_repo_path("", "src/app.py") is False


def test_suffix_v1_rejects_unsafe_paths_and_keeps_directory_suffixes():
    assert suffix_repo_path("pkg/src/app.py", "src/app.py") is True
    assert suffix_repo_path("src/app.py.bak", "src/app.py") is False
    assert suffix_repo_path("../src/app.py", "src/app.py") is False
    assert suffix_repo_path("a/../src/app.py", "src/app.py") is False
    assert suffix_repo_path("/repo/src/app.py", "src/app.py") is False
    assert paths_match("pkg/src/app.py", "src/app.py", MATCH_EXACT_V2) is False
    assert paths_match("pkg/src/app.py", "src/app.py", MATCH_SUFFIX_V1) is True
    assert paths_match("../src/app.py", "src/app.py", MATCH_SUFFIX_V1) is False
    assert paths_match("../src/app.py", "src/app.py", MATCH_SUFFIX_V1_LEGACY) is True
    with pytest.raises(ValueError):
        paths_match("src/app.py", "src/app.py", "basename")


def test_normalization_preserves_hidden_names_and_drops_only_leading_dot_segments():
    assert normalize_repo_path("./src/app.py") == "src/app.py"
    assert normalize_repo_path("src\\app.py") == "src/app.py"
    assert normalize_repo_path(".env") == ".env"
    assert normalize_repo_path(".github/workflows/test.yml") == ".github/workflows/test.yml"
    assert normalize_repo_path("../src/app.py") == ""
    assert normalize_repo_path("a/../src/app.py") == ""
    assert normalize_repo_path("/repo/src/app.py") == ""
    assert normalize_repo_path("lib/app.py") != normalize_repo_path("src/app.py")
    assert normalize_repo_path("src/./app.py") == "src/./app.py"
