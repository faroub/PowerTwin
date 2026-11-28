"""Tests for the intent/result audit sequence of an operator action.

A control action that mutates the plant has to leave two records: the intent
to act, written before the engine is touched, and the outcome of acting,
written afterwards. The two halves fail differently, and the difference is
the whole point:

* an intent that cannot be recorded means the action must **not** happen, so
  the sequence raises and the caller refuses the command;
* an outcome that cannot be recorded means the action **has** happened and
  cannot be undone, so the sequence reports the failure instead of raising.

These tests pin that asymmetry down, and they pin down the trail the sequence
leaves behind: one correlation id, one intent, one outcome, and a chain that
still verifies.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from backend.app.core.audit_sequence import (
    AuditPhase,
    AuditSequenceError,
    AuditWriteStatus,
    OperatorActionSequence,
)
from backend.app.core.operator_journal import OperatorActionJournal
from tests.conftest import FailingJournal


def _journal(tmp_path: Path) -> OperatorActionJournal:
    """Build a journal that writes to a temporary file."""
    return OperatorActionJournal(tmp_path / "operator_actions.jsonl")


def _sequence(journal: OperatorActionJournal, **kwargs: object) -> OperatorActionSequence:
    """Build the sequence of one simulated control action."""
    return OperatorActionSequence(
        journal,
        action="SIMULATION_STEP",
        actor="engineer",
        target="PLANT_01",
        **kwargs,  # type: ignore[arg-type]
    )


class TestTheIntentIsWrittenFirst:
    """A command that will run leaves an intent before it leaves an outcome."""

    def test_the_intent_is_written_before_the_outcome(self, tmp_path: Path) -> None:
        """The trail shows the intent first."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal)

        sequence.record_intent()
        sequence.record_result(outcome="SUCCESS", reason="EXECUTED")

        outcomes = [entry.outcome for entry in journal.read()]
        assert outcomes == ["INTENT", "SUCCESS"]
        assert journal.verify().ok is True
        journal.close()

    def test_the_two_entries_share_a_correlation_id(self, tmp_path: Path) -> None:
        """One command is one id, so the two halves can be tied together."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal)

        sequence.record_intent()
        sequence.record_result(outcome="SUCCESS", reason="EXECUTED")

        entries = journal.read()
        assert entries[0].details["correlation_id"] == entries[1].details["correlation_id"]
        assert entries[0].details["correlation_id"] == sequence.correlation_id
        journal.close()

    def test_the_intent_carries_the_request(self, tmp_path: Path) -> None:
        """The intent says what was about to be done."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal, details={"steps": 5, "speed_factor": None})

        sequence.record_intent()

        entry = journal.read()[0]
        assert entry.details["steps"] == 5
        assert entry.details["phase"] == "INTENT"
        journal.close()

    def test_the_outcome_carries_the_resulting_state(self, tmp_path: Path) -> None:
        """The outcome says what the plant looks like afterwards."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal)

        sequence.record_intent()
        sequence.record_result(
            outcome="SUCCESS", reason="EXECUTED", details={"engine_state": "PAUSED"}
        )

        entry = journal.read()[1]
        assert entry.details["engine_state"] == "PAUSED"
        assert entry.details["phase"] == "RESULT"
        journal.close()


class TestAFailedIntent:
    """An intent that cannot be recorded refuses the command."""

    def test_a_failed_intent_raises(self, tmp_path: Path) -> None:
        """The caller is told that the action must not run."""
        journal = FailingJournal(tmp_path / "operator_actions.jsonl", fail_on_phase="INTENT")
        sequence = _sequence(journal)

        with pytest.raises(AuditSequenceError):
            sequence.record_intent()

    def test_a_failed_intent_writes_nothing(self, tmp_path: Path) -> None:
        """Nothing reaches the trail, so the gap is the whole story."""
        journal = FailingJournal(tmp_path / "operator_actions.jsonl", fail_on_phase="INTENT")
        sequence = _sequence(journal)

        with pytest.raises(AuditSequenceError):
            sequence.record_intent()

        assert journal.read() == []
        assert journal.sequence == 0
        journal.close()

    def test_a_failed_intent_is_logged_as_an_error(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The failure is reported in the log, with the correlation id."""
        journal = FailingJournal(tmp_path / "operator_actions.jsonl", fail_on_phase="INTENT")
        sequence = _sequence(journal)

        with caplog.at_level(logging.ERROR):
            with pytest.raises(AuditSequenceError):
                sequence.record_intent()

        errors = [
            record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR
        ]
        assert any("could not be recorded" in message for message in errors)
        assert any(sequence.correlation_id in message for message in errors)
        journal.close()


class TestAFailedOutcome:
    """An outcome that cannot be recorded is reported, never raised."""

    def test_a_failed_outcome_does_not_raise(self, tmp_path: Path) -> None:
        """The action has already happened; raising would hide that."""
        journal = FailingJournal(tmp_path / "operator_actions.jsonl", fail_on_phase="RESULT")
        sequence = _sequence(journal)

        sequence.record_intent()
        state = sequence.record_result(outcome="SUCCESS", reason="EXECUTED")

        assert state.status is AuditWriteStatus.FAILED
        assert state.phase is AuditPhase.RESULT
        assert state.error is not None
        journal.close()

    def test_a_failed_outcome_leaves_the_intent_alone(self, tmp_path: Path) -> None:
        """The trail holds the intent and nothing else: the gap is visible."""
        journal = FailingJournal(tmp_path / "operator_actions.jsonl", fail_on_phase="RESULT")
        sequence = _sequence(journal)

        sequence.record_intent()
        sequence.record_result(outcome="SUCCESS", reason="EXECUTED")

        entries = journal.read()
        assert len(entries) == 1
        assert entries[0].outcome == "INTENT"
        assert journal.verify().ok is True
        journal.close()

    def test_a_failed_outcome_is_logged_as_an_error(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The failure is reported in the log, with the correlation id."""
        journal = FailingJournal(tmp_path / "operator_actions.jsonl", fail_on_phase="RESULT")
        sequence = _sequence(journal)

        with caplog.at_level(logging.ERROR):
            sequence.record_intent()
            sequence.record_result(outcome="SUCCESS", reason="EXECUTED")

        errors = [
            record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR
        ]
        assert any("could not be recorded" in message for message in errors)
        assert any("audit trail has a gap" in message for message in errors)
        journal.close()


class TestARefusal:
    """A refused command leaves one entry and no intent."""

    def test_a_refusal_is_recorded_as_a_result(self, tmp_path: Path) -> None:
        """There is no intent, because nothing was going to be executed."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal)

        state = sequence.record_result(
            outcome="REJECTED",
            reason="NOT_CONNECTED",
            phase=AuditPhase.REJECTION,
        )

        assert state.status is AuditWriteStatus.RECORDED
        assert state.phase is AuditPhase.REJECTION
        entries = journal.read()
        assert len(entries) == 1
        assert entries[0].outcome == "REJECTED"
        assert entries[0].details["reason"] == "NOT_CONNECTED"
        journal.close()

    def test_a_refusal_whose_record_fails_is_reported(self, tmp_path: Path) -> None:
        """The gap is reported; the refusal itself is not turned into a success."""
        journal = FailingJournal(tmp_path / "operator_actions.jsonl", fail_on_phase="REJECTION")
        sequence = _sequence(journal)

        state = sequence.record_result(
            outcome="REJECTED",
            reason="NOT_CONNECTED",
            phase=AuditPhase.REJECTION,
        )

        assert state.status is AuditWriteStatus.FAILED
        assert state.phase is AuditPhase.REJECTION
        assert state.action_executed is False
        assert state.error is not None
        journal.close()


class TestTheReportedState:
    """The report says whether the command reached the engine."""

    def test_the_state_names_the_phase_and_the_status(self, tmp_path: Path) -> None:
        """A recorded sequence reports itself as recorded."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal)

        sequence.record_intent()
        state = sequence.record_result(outcome="SUCCESS", reason="EXECUTED")

        assert state.status is AuditWriteStatus.RECORDED
        assert state.phase is AuditPhase.RESULT
        assert state.error is None
        journal.close()

    def test_the_state_reports_that_the_command_reached_the_engine(self, tmp_path: Path) -> None:
        """An operator has to know whether the plant moved."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal)

        sequence.record_intent()
        sequence.mark_executed()
        state = sequence.record_result(outcome="SUCCESS", reason="EXECUTED")

        assert state.action_executed is True
        journal.close()

    def test_the_state_of_a_command_that_never_ran(self, tmp_path: Path) -> None:
        """A refusal never reached the engine."""
        journal = _journal(tmp_path)
        sequence = _sequence(journal)

        state = sequence.record_result(
            outcome="REJECTED",
            reason="INVALID_STEP_COUNT",
            phase=AuditPhase.REJECTION,
        )

        assert state.action_executed is False
        journal.close()
