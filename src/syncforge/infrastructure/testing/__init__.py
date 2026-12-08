"""Test doubles for automated tests only.

Nothing in SyncForge's production code may import this package: the layer rules
in ``tests/unit/test_architecture.py`` forbid the core from using it, and the
future interfaces and installers must not depend on it either.
"""
