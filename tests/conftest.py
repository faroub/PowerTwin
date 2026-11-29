"""Pytest fixtures for PowerTwin tests."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import settings
from backend.app.core.operator_journal import (
    JournalEntry,
    OperatorActionJournal,
    set_operator_journal,
)
from backend.app.core.revocation import reset_development_store
from backend.app.main import app


class FailingJournal(OperatorActionJournal):
    """A journal whose chosen audit phase fails at the storage layer.

    The platform has to behave correctly when the journal cannot be written,
    and that behaviour has to be exercised against the **real** journal: its
    own error handling, its degraded flag, its last error and its error log
    are part of what the control path has to react to.

    This is therefore a subclass of the real journal rather than a fake. The
    chosen write fails because the file cannot be opened for append — the way
    a full disk refuses a write — so the journal's own code raises the real
    ``OperatorJournalError`` and **nothing is written**: the gap in the trail
    is genuinely observable and the chain of the entries that did succeed
    stays intact.

    It is deliberately not the ``os.fsync`` failure that
    ``tests/test_operator_journal.py`` covers. That failure happens *after*
    the line is written, so the "failed" entry stays in the file while the
    chain is not advanced — a genuine failure mode with its own test, but the
    wrong tool for showing what the control path writes.

    The write that fails is chosen by its **audit phase** (``INTENT``,
    ``RESULT`` or ``REJECTION``) and not by its position in the file. The
    journal is shared with the other writers of the platform — the command
    log writes to it as well — so the number of a write says nothing about
    which half of a command it belongs to, while its phase says exactly that.
    """

    def __init__(self, path: Path | str, *, fail_on_phase: str) -> None:
        """Bind the journal to a file and choose the phase that will fail."""
        super().__init__(path)
        self._path = self.path
        self._blocked = self.path.parent / "blocked.jsonl"
        self._fail_on_phase = fail_on_phase
        self.calls = 0
        self.failures = 0

    def record(self, **kwargs: Any) -> JournalEntry:
        """Record an entry, failing the chosen phase at the storage layer."""
        self.calls += 1
        details = kwargs.get("details") or {}
        if details.get("phase") != self._fail_on_phase:
            return super().record(**kwargs)

        self.failures += 1

        # Make the storage unavailable the way a full disk does: the file
        # cannot be opened for append. The handle is closed first, so the
        # journal opens the file again and fails there.
        self._blocked.mkdir(parents=True, exist_ok=True)
        handle = self._handle
        if handle is not None:
            handle.close()
            self._handle = None
        self.path = self._blocked
        try:
            return super().record(**kwargs)
        finally:
            self.path = self._path


@pytest.fixture
def client() -> TestClient:
    """Provide TestClient for FastAPI endpoint testing."""
    return TestClient(app)


@pytest.fixture(autouse=True)
def clean_revocation_store() -> Iterator[None]:
    """Start every test with an empty development revocation store.

    The store of a development environment lives in the process, so without
    this the revocations of one test would still be there for the next one.
    """
    reset_development_store()
    yield
    reset_development_store()


@pytest.fixture(autouse=True)
def operator_journal(tmp_path: Path) -> Iterator[OperatorActionJournal]:
    """Point the operator-action journal at a temporary file for the test.

    The journal is always on, so without this every test that logs anything
    would append to the journal under the repository's working directory.
    The trail belongs to the test run, not to the working tree.
    """
    journal = OperatorActionJournal(tmp_path / "operator_actions.jsonl")
    set_operator_journal(app, journal)
    yield journal
    journal.close()


@pytest.fixture
def dev_test_password(monkeypatch: pytest.MonkeyPatch) -> str:
    """Seed the shared development password for the duration of a test.

    Development accounts never use hardcoded passwords: they derive a shared
    password from the `POWERTWIN_DEV_PASSWORD` environment variable, otherwise
    a process-scoped random secret. Tests that exercise development accounts
    can use this fixture to pin a deterministic one.
    """
    password = "powertwin_test_dev_password_override"
    monkeypatch.setenv("POWERTWIN_DEV_PASSWORD", password)
    return password


@pytest.fixture(autouse=True, scope="session")
def isolate_the_operators_development_password() -> Iterator[None]:
    """Keep the developer's own `.env` out of the development accounts.

    `Settings` reads the ignored `.env` file of the repository root, so on a
    developer machine the operator's `POWERTWIN_DEV_PASSWORD` would otherwise
    be the password the development accounts use for the whole test run. A
    test that exercises the "no password was supplied" path would then depend
    on the state of the developer's machine rather than on the platform.

    The value is neutralised for the session; a test that needs one sets it
    itself, through the environment or through the settings.
    """
    original = settings.POWERTWIN_DEV_PASSWORD
    settings.POWERTWIN_DEV_PASSWORD = ""
    yield
    settings.POWERTWIN_DEV_PASSWORD = original


@pytest.fixture
def failing_journal(tmp_path: Path) -> Iterator[Callable[[str], FailingJournal]]:
    """Build journals whose chosen audit phase fails at the storage layer.

    The factory takes the phase that must fail: ``"INTENT"`` fails the intent
    of a command, ``"RESULT"`` fails its outcome and ``"REJECTION"`` fails the
    record of a refusal. Every other write lands normally, so a test can ask
    for a command whose first half is recorded and whose second half is not.
    """
    created: list[FailingJournal] = []

    def build(fail_on_phase: str) -> FailingJournal:
        """Build one journal that fails the chosen phase."""
        journal = FailingJournal(
            tmp_path / f"failing_{len(created)}.jsonl", fail_on_phase=fail_on_phase
        )
        created.append(journal)
        return journal

    yield build

    for journal in created:
        journal.close()
