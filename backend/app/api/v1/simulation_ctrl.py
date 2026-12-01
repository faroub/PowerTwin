"""Simulation Control API Endpoints for Real Simulation Engine Lifecycle Management.

All values are read from the application-scoped simulation runtime rather than
a module-level global singleton so that the plant, engine and execution runner
are the ones attached by the application start-up.

The runtime is the **single** write path to that state. A plant is attached
with ``SimulationRuntime.attach_plant`` and detached with ``SimulationRuntime.drop``;
this module deliberately offers no second way in, because a second entry point
is a second way for the API and the start-up to disagree about which engine is
live.

Every action an operator performs here is written to the dedicated
operator-action journal, including the actions that are **rejected**: a
refused action is part of the trail, because a trail that only records what
succeeded cannot show what was attempted.

The trail is written **around** the execution, not after it. The intent to act
goes in before the engine is touched, and the outcome goes in afterwards:

* a command that is **refused** at the boundary (no engine, an out-of-range
  step count, an out-of-range speed factor) writes exactly one entry — the
  refusal — because nothing was going to be executed;
* a command that **will run** writes two entries sharing one correlation id: an
  ``INTENT`` and then the outcome;
* an intent that cannot be recorded **refuses** the command. The engine is not
  touched, so nothing is lost;
* an outcome that cannot be recorded is reported as a **degraded** result
  (``AUDIT_DEGRADED``). The action has already happened and cannot be undone,
  so the answer says so rather than pretending the command did not run.

The response contract of ``POST /simulation/control``:

======================================  ========  ======  ==========================
Situation                               HTTP      status  audit.status / audit.phase
======================================  ========  ======  ==========================
Executed, both records written            200       SUCCESS  RECORDED / RESULT
Executed, the outcome record failed       200       AUDIT_DEGRADED  FAILED / RESULT
The intent record failed                  503       AUDIT_UNAVAILABLE  FAILED / INTENT
Refused, the refusal record written       400/503   the reason   RECORDED / REJECTION
Refused, the refusal record failed        400/503   the reason   FAILED / REJECTION
The engine raised during the execution    500       EXECUTION_FAILED  RECORDED / RESULT
======================================  ========  ======  ==========================

Every answer carries the ``audit`` block and the ``X-Audit-Status`` header, so
a command whose record failed can never be mistaken for a command that
succeeded. The degraded result is deliberately a **200**: the action did
execute, and a ``5xx`` would make a well-behaved client repeat it — and a
repeated ``STEP`` advances the plant a second time.

The ``detail`` of an error answer is an object (``action``, ``status``,
``message``, the offending field, ``audit``) rather than a plain string, so
that the reason a command was refused and the state of its trail travel
together. The two refusals that carry their own operational status
(``NOT_CONNECTED``, ``INVALID_STEP_COUNT``, ``INVALID_SPEED_FACTOR``) keep
it: a refusal whose record failed is still a refusal, and the audit failure
is reported beside the reason rather than in place of it.

A ``STOP`` whose execution thread does not finish within the runner's
timeout, and a ``STEP`` that is refused for the same reason, are reported
through the existing ``EXECUTION_FAILED`` answer of the last row: the
runtime refuses to report a run as stopped while its thread is still
alive, and it refuses a tick batch that a live loop would interleave with.
The response contract is unchanged; a situation that the contract already
describes now has one more cause.
"""

import asyncio
import logging
from enum import StrEnum
from typing import Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import AliasChoices, BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.app.core.audit_sequence import (
    AuditPhase,
    AuditSequenceError,
    AuditState,
    AuditWriteStatus,
    OperatorActionSequence,
)
from backend.app.core.operator_journal import (
    get_operator_journal,
)
from backend.app.core.rbac import Permission, require_permission
from backend.app.core.safety import get_safety_report
from backend.app.simulation.config import MAX_SPEED_FACTOR, MIN_SPEED_FACTOR
from backend.app.simulation.exceptions import SimulationError
from backend.app.simulation.runtime import (
    SimulationRuntime,
    get_simulation_runtime,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Simulation Control"])

#: The largest number of ticks a single STEP control command may request.
#: 1000 ticks is 10 s of simulated time at the 100 Hz tick rate. The
#: reference plant executes a tick in about 3 ms, so the largest permitted
#: batch costs roughly 3 s of CPU time and keeps the control command within
#: a duration an operator can wait for. A longer fast-forward belongs to the
#: headless runner, not to a synchronous control command.
MAX_STEP_TICKS = 1000

#: The header that reports the state of the audit trail of the command.
#:
#: The degraded result is deliberately a 200, because the action really did
#: execute and a 5xx would make a well-behaved client repeat it. A monitor
#: that reads only the status line would therefore never see it, so the
#: header carries the same signal the body does.
AUDIT_STATUS_HEADER = "X-Audit-Status"


class SimulationActionEnum(StrEnum):
    """Valid, typed simulation engine control actions."""

    START = "START"
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    STOP = "STOP"
    STEP = "STEP"
    RESET = "RESET"
    SET_SPEED = "SET_SPEED"


class SimulationControlRequest(BaseModel):
    """Typed request payload schema for simulation control actions."""

    action: SimulationActionEnum
    speed_factor: float | None = Field(
        default=None, description="Target speed factor for SET_SPEED"
    )
    steps: int | None = Field(
        default=1,
        # The tick count is accepted under both names. A client that sends
        # the count as ``ticks`` gets the count it asked for instead of
        # having the field ignored and the default applied.
        validation_alias=AliasChoices("steps", "ticks"),
        description="Number of ticks for STEP action",
    )


class SimulationControlResponse(BaseModel):
    """Response payload schema for simulation control execution.

    The ``audit`` block is additive: it reports the state of the trail of
    this command, so that a command whose record failed can never be
    mistaken for a command that succeeded.
    """

    action: SimulationActionEnum
    status: str
    engine_state: str
    message: str
    safety_status: str
    audit: AuditState


@router.post(
    "/simulation/control",
    response_model=SimulationControlResponse,
    status_code=status.HTTP_200_OK,
)
async def dispatch_simulation_control(
    payload: SimulationControlRequest,
    request: Request,
    response: Response,
    _user: Any = Depends(require_permission(Permission.MODIFY_SIMULATION)),
) -> SimulationControlResponse:
    """Execute simulation engine lifecycle action on active engine instance.

    Returns HTTP 503 Service Unavailable if engine is not connected/running, or
    if the operator-action journal cannot record the intent of the command.
    """
    runtime = get_simulation_runtime(request=request)
    engine = runtime.engine
    safety = get_safety_report()
    actor = getattr(_user, "username", "UNKNOWN")
    act = payload.action

    sequence = OperatorActionSequence(
        get_operator_journal(request=request),
        action=f"SIMULATION_{act.value}",
        actor=actor,
        target=_control_target(runtime),
        details={"steps": payload.steps, "speed_factor": payload.speed_factor},
    )

    # 1. Reject if no active simulation engine is attached. A refusal is
    #    part of the trail, so it is recorded before the answer is sent.
    if engine is None:
        _refuse(
            sequence=sequence,
            action=act,
            reason="NOT_CONNECTED",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            message=(
                f"Simulation control action '{act.value}' cannot be executed: "
                "No active plant simulation engine is connected. Status: NOT_CONNECTED."
            ),
        )

    # 2. Refuse a command the platform will not execute, and say why. The
    #    checks are hoisted out of the dispatch below so that every
    #    rejection is decided before anything is recorded or executed.
    if act == SimulationActionEnum.STEP:
        num_steps = payload.steps if payload.steps is not None else 1
        if num_steps < 1 or num_steps > MAX_STEP_TICKS:
            # A tick count outside the permitted range is refused, not
            # corrected: a command that asks for zero ticks, for a negative
            # number of ticks or for a batch that would block the control
            # endpoint for minutes is a command that must not be silently
            # turned into a different one.
            _refuse(
                sequence=sequence,
                action=act,
                reason="INVALID_STEP_COUNT",
                status_code=status.HTTP_400_BAD_REQUEST,
                message=(
                    f"STEP action requires a 'steps' value between 1 and {MAX_STEP_TICKS}; "
                    f"{num_steps} was received."
                ),
                extra={"steps": num_steps, "maximum": MAX_STEP_TICKS},
            )
    # The speed factor of a valid SET_SPEED command. The validation below
    # refuses every command that has none, so the default is never used by
    # the dispatch.
    validated_speed_factor = float(MIN_SPEED_FACTOR)
    if act == SimulationActionEnum.SET_SPEED:
        validated_speed_factor = _validated_speed_factor(
            sequence=sequence, action=act, value=payload.speed_factor
        )

    # 3. The intent has to be in the trail before the engine is touched. A
    #    journal that cannot take it refuses the command: the action is not
    #    undone, it is never begun.
    try:
        sequence.record_intent()
    except AuditSequenceError as err:
        state = AuditState(
            status=AuditWriteStatus.FAILED,
            phase=AuditPhase.INTENT,
            correlation_id=sequence.correlation_id,
            action_executed=False,
            error=str(err),
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "action": act.value,
                "status": "AUDIT_UNAVAILABLE",
                "message": (
                    f"Action '{act.value}' was refused: the operator-action journal could not "
                    "record the intent, so the simulation engine was not touched. Fix the "
                    "journal storage and repeat the command."
                ),
                "audit": state.model_dump(mode="json"),
            },
            headers={AUDIT_STATUS_HEADER: state.status.value},
        ) from err

    # 4. Execute the action on the engine.
    sequence.mark_executed()
    execution_task = asyncio.create_task(
        run_in_threadpool(
            _execute_control_action,
            runtime,
            act,
            payload,
            validated_speed_factor,
        )
    )
    request_cancelled = False
    try:
        while not execution_task.done():
            try:
                await asyncio.shield(execution_task)
            except asyncio.CancelledError as err:
                if execution_task.cancelled():
                    raise RuntimeError(
                        "Simulation control worker was cancelled unexpectedly."
                    ) from err
                request_cancelled = True
        try:
            execution_task.result()
        except asyncio.CancelledError as err:
            raise RuntimeError("Simulation control worker was cancelled unexpectedly.") from err
    except SimulationError as err:
        # The engine refused or failed the command. That is an outcome, and
        # it is recorded like one.
        state = sequence.record_result(
            outcome="FAILURE",
            reason="ENGINE_ERROR",
            details={"error": str(err)},
        )
        if request_cancelled:
            raise asyncio.CancelledError from err
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "action": act.value,
                "status": "EXECUTION_FAILED",
                "message": f"Action '{act.value}' could not be executed: {err}",
                "audit": state.model_dump(mode="json"),
            },
            headers={AUDIT_STATUS_HEADER: state.status.value},
        ) from err
    except Exception as err:
        logger.exception(
            "Unexpected simulation control failure for %s (correlation_id=%s)",
            act.value,
            sequence.correlation_id,
        )
        state = sequence.record_result(
            outcome="FAILURE",
            reason="UNEXPECTED_ERROR",
            details={"error": str(err)},
        )
        if request_cancelled:
            raise asyncio.CancelledError from err
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "action": act.value,
                "status": "EXECUTION_FAILED",
                "message": f"Action '{act.value}' failed unexpectedly: {err}",
                "audit": state.model_dump(mode="json"),
            },
            headers={AUDIT_STATUS_HEADER: state.status.value},
        ) from err

    engine_state_str = engine.state.value if hasattr(engine.state, "value") else str(engine.state)

    # 5. Record the outcome. A failure here is a degraded result, not a
    #    refusal: the engine has already moved.
    state = sequence.record_result(
        outcome="SUCCESS",
        reason="EXECUTED",
        details={"engine_state": engine_state_str},
    )
    response.headers[AUDIT_STATUS_HEADER] = state.status.value

    if request_cancelled:
        raise asyncio.CancelledError

    if state.status is AuditWriteStatus.FAILED:
        return SimulationControlResponse(
            action=act,
            status="AUDIT_DEGRADED",
            engine_state=engine_state_str,
            message=(
                f"Action '{act.value}' was executed on the simulation engine, but its outcome "
                "could not be written to the operator-action journal. The audit trail has a "
                "gap: do not repeat the action without checking the engine state first."
            ),
            safety_status=safety["safety_status"],
            audit=state,
        )

    return SimulationControlResponse(
        action=act,
        status="SUCCESS",
        engine_state=engine_state_str,
        message=f"Action '{act.value}' successfully executed on simulation engine.",
        safety_status=safety["safety_status"],
        audit=state,
    )


def _control_target(runtime: SimulationRuntime) -> str:
    """Return the plant the control action is aimed at."""
    plant = runtime.active_plant
    return plant.topology_config.plant_id if plant is not None else "NO_PLANT"


def _execute_control_action(
    runtime: SimulationRuntime,
    action: SimulationActionEnum,
    payload: SimulationControlRequest,
    validated_speed_factor: float,
) -> None:
    """Run one already-audited control action outside the async event loop."""
    if action == SimulationActionEnum.START:
        runtime.start()
    elif action == SimulationActionEnum.PAUSE:
        runtime.pause()
    elif action == SimulationActionEnum.RESUME:
        runtime.resume()
    elif action == SimulationActionEnum.STOP:
        runtime.stop()
    elif action == SimulationActionEnum.STEP:
        runtime.step(payload.steps if payload.steps is not None else 1)
    elif action == SimulationActionEnum.RESET:
        runtime.reset()
    elif action == SimulationActionEnum.SET_SPEED:
        runtime.set_speed_factor(validated_speed_factor)
    else:
        raise SimulationError(f"Unsupported simulation control action: {action}")


def _validated_speed_factor(
    *,
    sequence: OperatorActionSequence,
    action: SimulationActionEnum,
    value: float | None,
) -> float:
    """Return the speed factor of a valid command, refusing every other case.

    A speed factor outside the permitted range is refused, not corrected: the
    command asks for a pacing the platform will not execute, and silently
    substituting a different one would leave the operator believing the
    clock is paced the way they asked.
    """
    if value is None or not (MIN_SPEED_FACTOR <= value <= MAX_SPEED_FACTOR):
        _refuse(
            sequence=sequence,
            action=action,
            reason="INVALID_SPEED_FACTOR",
            status_code=status.HTTP_400_BAD_REQUEST,
            message=(
                f"SET_SPEED action requires a 'speed_factor' between {MIN_SPEED_FACTOR} "
                f"and {MAX_SPEED_FACTOR}; {value} was received."
            ),
            extra={
                "speed_factor": value,
                "minimum": MIN_SPEED_FACTOR,
                "maximum": MAX_SPEED_FACTOR,
            },
        )
    return value


def _refuse(
    *,
    sequence: OperatorActionSequence,
    action: SimulationActionEnum,
    reason: str,
    status_code: int,
    message: str,
    extra: dict[str, Any] | None = None,
) -> NoReturn:
    """Record the refusal and answer with it.

    A refusal whose record cannot be written is still a refusal: the command
    did not run. The audit gap is reported next to the refusal, never instead
    of it, so the reason the command was refused survives verbatim.
    """
    state = sequence.record_result(
        outcome="REJECTED",
        reason=reason,
        phase=AuditPhase.REJECTION,
        details=extra,
    )
    answer = message
    if state.status is AuditWriteStatus.FAILED:
        answer = (
            f"{message} The refusal could not be written to the operator-action journal; "
            "the audit trail has a gap."
        )
    raise HTTPException(
        status_code=status_code,
        detail={
            **(extra or {}),
            "action": action.value,
            "status": reason,
            "message": answer,
            "audit": state.model_dump(mode="json"),
        },
        headers={AUDIT_STATUS_HEADER: state.status.value},
    )


@router.get("/simulation/status", response_model=dict[str, Any])
async def get_simulation_status(
    request: Request,
    _user: Any = Depends(require_permission(Permission.READ_TELEMETRY)),
) -> dict[str, Any]:
    """Return the authoritative simulation engine status of the active plant."""
    runtime = get_simulation_runtime(request=request)
    return runtime.status()
