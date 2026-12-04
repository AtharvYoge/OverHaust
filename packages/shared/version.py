"""Version of the installed OverHaust distribution, when present."""
from importlib.metadata import PackageNotFoundError, version


def distribution_version() -> str:
    try:
        return version("overhaust")
    except PackageNotFoundError:
        return "source-checkout"
