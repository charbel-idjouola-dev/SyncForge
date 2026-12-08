"""The stand-alone recovery tool copied onto every backup drive (D08.5)."""

from importlib.resources import files


def tool_source() -> str:
    """Source code of ``recover.py``, as written next to the recovery manifest."""
    return files(__package__).joinpath("recover.py").read_text(encoding="utf-8")
