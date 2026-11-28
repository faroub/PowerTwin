"""Intent-then-result sequencing for actions that must leave an audit trail.

A control action that mutates the plant has to leave two records: the *intent*
to act, written before the engine is touched, and the *outcome* of acting,
written afterwards. The first record is what makes the trail complete when the
process dies between the two; the second is what says what happened.

The two halves fail differently, and the difference is the whole point:

* an intent that cannot be recorded means the action must **not** happen. The
  command is refused, the engine is untouched, and the refusal is reported.
  Nothing is lost, because nothing was done.
* an outcome that cannot be recorded means the action **has** happened and
  cannot be undone. The gap is reported as a degraded result, not as a
  refusal: the operator has to know that the plant moved, because repeating
  the command would move it again.

The module holds no FastAPI and no simulation dependency: it is a policy that
can be tested on its own, and it can be reused by the other journal writers
that today swallow the same error.

The journal itself stays what it is — an append-only, hash-chained store. This
module decides *when* an entry is written and *what a failed write means*, not
how an entry is stored.
"""

from __future__ import annotations

import logging
import uuid
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, Field

from backend.app.core.operator_journal import JournalEntry, OperatorJournalError

logger = logging.getLogger(__name__)


class AuditPhase(StrEnum):
    """The phase of an audited sequence that a report describes."""

    INTENT = "INTENT"
    RESULT = "RESULT"
    REJECTION = "REJECTION"


class AuditWriteStatus(StrEnum):
    """Whether the entry of one phase reached the journal."""

    RECORDED = "RECORDED"
    FAILED = "FAILED"


class AuditState(BaseModel):
    """The state of the audit trail of one control command.

    The state is reported to the operator alongside the outcome of the command
    itself, so that a command whose record failed can never be mistaken for a
    command that succeeded.
    """

    status: AuditWriteStatus = Field(
        description="RECORDED when every required entry was written, FAILED when one is missing"
    )
    phase: AuditPhase = Field(
        description="The phase this report describes: INTENT, RESULT or REJECTION"
    )
    correlation_id: str = Field(
        description="The id that ties the entries of this command to each other and to the log"
    )
    action_executed: bool = Field(description="Whether the command reached the engine")
    error: str | None = Field(default=None, description="The journal error, when one occurred")


class AuditSequenceError(RuntimeError):
    """Raised when an intent could not be recorded.

    The action must not be executed when this is raised: the trail would
    otherwise be missing the fact that the action was attempted at all.
    """


class JournalWriter(Protocol):
    """The part of the operator-action journal that the sequence needs."""

    def record(
        self,
        *,
        action: str,
        actor: str,
        target: str,
        source: str = "OPERATOR",
        outcome: str = "SUCCESS",
        details: dict[str, Any] | None = None,
        timestamp_ns: int | None = None,
    ) -> JournalEntry:
        """Append one entry to the journal."""
        ...


class OperatorActionSequence:
    """The durable intent/result sequence of one operator action.

    The sequence owns the correlation id that ties the entries of one command
    together, and it decides what a failed write means for each phase:

    * a failed intent raises :class:`AuditSequenceError`, because the caller
      must not execute the action;
    * a failed result is reported, because the action has already happened and
      cannot be undone.
    """

    def __init__(
        self,
        journal: JournalWriter,
        *,
        action: str,
        actor: str,
        target: str,
        source: str = "OPERATOR",
        details: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> None:
        """Bind the sequence to the journal and to the action it audits."""
        self._journal = journal
        self._action = action
        self._actor = actor
        self._target = target
        self._source = source
        self._details = dict(details or {})
        self._correlation_id = correlation_id or uuid.uuid4().hex
        self._action_executed = False

    @property
    def correlation_id(self) -> str:
        """The id that ties the entries of this command together."""
        return self._correlation_id

    def mark_executed(self) -> None:
        """Record that the command reached the engine.

        The engine is not necessarily still running when this is called: the
        call marks that the command was handed to the engine, which is what
        the operator has to know before repeating it.
        """
        self._action_executed = True

    def record_intent(self) -> AuditState:
        """Record that the action is about to be executed.

        Raises:
            AuditSequenceError: when the journal could not be written. The
                caller must not execute the action in that case.
        """
        details = {
            **self._details,
            "reason": AuditPhase.INTENT.value,
            "phase": AuditPhase.INTENT.value,
            "correlation_id": self._correlation_id,
        }
        error = self._write(outcome=AuditPhase.INTENT.value, details=details)
        if error is not None:
            logger.error(
                "The intent of %s could not be recorded; the command was refused "
                "(correlation_id=%s): %s",
                self._action,
                self._correlation_id,
                error,
            )
            raise AuditSequenceError(f"the intent of {self._action} could not be recorded: {error}")
        return self._state(AuditPhase.INTENT)

    def record_result(
        self,
        *,
        outcome: str,
        reason: str,
        phase: AuditPhase = AuditPhase.RESULT,
        details: dict[str, Any] | None = None,
    ) -> AuditState:
        """Record what the action actually did.

        This never raises. The action has already happened and cannot be
        undone, so a failure here is reported as a degraded result rather than
        as an exception the caller would turn into a refusal.
        """
        merged = {
            **self._details,
            **(details or {}),
            "reason": reason,
            "phase": phase.value,
            "correlation_id": self._correlation_id,
        }
        error = self._write(outcome=outcome, details=merged)
        if error is not None:
            logger.error(
                "The outcome of %s could not be recorded; the %s and the audit trail has "
                "a gap (correlation_id=%s): %s",
                self._action,
                "action was executed" if self._action_executed else "command was refused",
                self._correlation_id,
                error,
            )
        return self._state(phase, error=error)

    def _write(self, *, outcome: str, details: dict[str, Any]) -> str | None:
        """Write one entry and report the error, if the journal refused it."""
        try:
            self._journal.record(
                action=self._action,
                actor=self._actor,
                target=self._target,
                source=self._source,
                outcome=outcome,
                details=details,
            )
        except OperatorJournalError as err:
            return str(err)
        return None

    def _state(self, phase: AuditPhase, *, error: str | None = None) -> AuditState:
        """Build the report of the audit trail of this command."""
        return AuditState(
            status=AuditWriteStatus.FAILED if error is not None else AuditWriteStatus.RECORDED,
            phase=phase,
            correlation_id=self._correlation_id,
            action_executed=self._action_executed,
            error=error,
        )
