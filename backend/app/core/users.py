"""User identity persistence and authentication operations.

Production identities live in the relational database and are provisioned by
the administration seeding script (`scripts/seed_users.py`); nothing is hard
coded here. Development-only accounts are initialised at startup and kept in a
per-process in-memory store when no database connection is available.

The repository never performs database I/O from the synchronous event loop and
never blocks the application while waiting on a database that is unreachable.

**A store that cannot be reached is not an account that does not exist.**
Every read and every write that fails at the database raises
:class:`UserStoreUnavailableError`, so that the caller can report an
availability problem instead of a rejected credential. Returning "no such
account" for an unreachable database would tell an operator that their
password is wrong when the fault is the store.
"""

import datetime
import logging
from typing import Any

from sqlalchemy import select, text

from backend.app.core.rbac import UserRole
from backend.app.historian.models import UserAccountModel

logger = logging.getLogger(__name__)


class UserStoreUnavailableError(RuntimeError):
    """Raised when the identity store could not be read or written.

    The error separates a *store* that cannot be reached from an *account*
    that does not exist. A caller that answers "no such account" for both
    would report a database outage as a rejected credential, and an operator
    would look for a mistyped password where the fault is the store.
    """


#: The statement that records one failed login attempt.
#:
#: The counter is incremented and the lock is evaluated in **one** statement,
#: so two concurrent failures cannot lose one increment. Both ``SET``
#: expressions read the *old* row values, which is what keeps them
#: consistent: the counter that is reset because a lockout expired can never
#: immediately re-lock the account.
#:
#: The account is locked only once the counter reaches ``threshold``, so a
#: single wrong password never locks an account. The duration is in
#: **seconds**, so the arithmetic never crosses a minute boundary by hand.
RECORD_FAILED_LOGIN_SQL = text(
    """
    UPDATE users
    SET failed_login_attempts = CASE
            WHEN locked_until IS NOT NULL AND locked_until <= now() THEN 1
            ELSE failed_login_attempts + 1
        END,
        locked_until = CASE
            WHEN locked_until IS NOT NULL AND locked_until <= now() THEN NULL
            WHEN locked_until IS NOT NULL THEN locked_until
            WHEN failed_login_attempts + 1 >= :threshold
                THEN now() + make_interval(secs => :lockout_seconds)
            ELSE locked_until
        END
    WHERE username = :username
    RETURNING failed_login_attempts, locked_until
    """
)

#: The statement that clears the counters of an account after a success.
#:
#: The reset is atomic for the same reason the increment is: a success that
#: races a failure cannot leave a half-cleared counter behind.
RESET_LOGIN_COUNTERS_SQL = text(
    """
    UPDATE users
    SET failed_login_attempts = 0,
        locked_until = NULL,
        last_login_at = now()
    WHERE username = :username
    RETURNING username
    """
)


class UserAccount:
    """In-memory representation of a user account row."""

    def __init__(
        self,
        username: str,
        role: UserRole | str,
        hashed_password: str,
        is_active: bool = True,
        last_login_at: datetime.datetime | None = None,
        failed_login_attempts: int = 0,
        locked_until: datetime.datetime | None = None,
        **kwargs: Any,
    ) -> None:
        self.username = username
        # A row carries the role as the string the database stores, while the
        # platform carries it as the enumeration every permission table is
        # written against. The role is resolved here, once, so that a row
        # read from the database and an account built in the process are the
        # same kind of object. A role the platform does not know is refused
        # here rather than carried further.
        self.role = UserRole(role)
        self.hashed_password = hashed_password
        self.is_active = is_active
        self.last_login_at = last_login_at
        self.failed_login_attempts = failed_login_attempts
        self.locked_until = locked_until

    def is_locked(self) -> bool:
        """Return whether the account is currently subject to a login lockout."""
        if self.locked_until is None:
            return False
        locked_until = self.locked_until
        if locked_until.tzinfo is None:
            # A timestamp without a zone is read as UTC, so that a row
            # written without one cannot turn the comparison into an error
            # and the error into an availability answer for a known account.
            locked_until = locked_until.replace(tzinfo=datetime.UTC)
        return datetime.datetime.now(datetime.UTC) < locked_until

    def model_dump(self) -> dict[str, Any]:
        """Serialize the account record with explicit schema typing."""
        return {
            "username": self.username,
            "role": self.role.value,
            "hashed_password": self.hashed_password,
            "is_active": self.is_active,
            "last_login_at": self.last_login_at,
            "failed_login_attempts": self.failed_login_attempts,
            "locked_until": self.locked_until,
        }


class UserRepository:
    """Database-backed lookup and persistence of user accounts."""

    def __init__(self, session: Any) -> None:
        self._session = session

    async def get_by_username(self, username: str) -> UserAccount | None:
        """Load a single account by username, or None when it does not exist.

        Args:
            username: The account to load.

        Returns:
            The account, or ``None`` when no row carries that name.

        Raises:
            UserStoreUnavailableError: If the store could not be read.
        """
        try:
            result = await self._session.execute(
                select(UserAccountModel).where(UserAccountModel.username == username)
            )
        except Exception as err:
            logger.error("Failed to load the user account '%s': %s", username, err)
            raise UserStoreUnavailableError(f"The account '{username}' could not be read") from err

        row = result.scalar_one_or_none()
        if row is None:
            return None
        return self._account_from_row(row, username)

    @staticmethod
    def _account_from_row(row: Any, username: str) -> UserAccount | None:
        """Build an account from a row, or None when the row is unusable.

        A row the platform cannot interpret — a role the platform does not
        know — is reported to the operator and then read as "no such account".
        Answering anything else for it would turn a corrupted row into a
        signal that the account exists.
        """
        try:
            return UserAccount(**UserRepository._row_to_dict(row))
        except (ValueError, TypeError, AttributeError) as err:
            logger.error(
                "The account row of '%s' carries a value the platform does not know: %s",
                username,
                err,
            )
            return None

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        """Convert a row to a keyword-safe dictionary."""
        return {
            "id": row.id,
            "username": row.username,
            "hashed_password": row.hashed_password,
            "role": row.role,
            "is_active": row.is_active,
            "created_at": row.created_at,
            "last_login_at": row.last_login_at,
            "failed_login_attempts": row.failed_login_attempts,
            "locked_until": row.locked_until,
        }

    async def exists(self) -> bool:
        """Return whether the identity table contains at least one account.

        Raises:
            UserStoreUnavailableError: If the store could not be read. A
                seeding check that cannot reach the database must not read as
                "the identity table does not exist".
        """
        try:
            result = await self._session.execute(select(UserAccountModel.id).limit(1))
        except Exception as err:
            logger.error("Failed to read the identity table for seeding checks: %s", err)
            raise UserStoreUnavailableError("The identity table could not be read") from err
        return result.scalar_one_or_none() is not None

    async def create_user(self, username: str, hashed_password: str, role: UserRole) -> UserAccount:
        """Create a new identity record. Identifier collisions raise ValueError."""
        user = UserAccountModel(
            username=username,
            hashed_password=hashed_password,
            role=role.value,
            is_active=True,
            created_at=datetime.datetime.now(datetime.UTC),
        )
        self._session.add(user)
        try:
            await self._session.commit()
            await self._session.refresh(user)
        except Exception as e:
            await self._session.rollback()
            if "unique" in str(e).lower():
                raise ValueError(f"User account '{username}' already exists") from e
            logger.warning("Failed to persist the '%s' account: %s", username, e)
            raise
        return UserAccount(**self._row_to_dict(user))

    async def record_failed_login(
        self, username: str, *, lockout_seconds: int, threshold: int
    ) -> int | None:
        """Record one failed login attempt and lock the account when required.

        The counter and the lock are updated in one atomic statement, so
        concurrent failures cannot lose an increment. The account is locked
        only once the counter reaches ``threshold``, so a single wrong
        password never locks an account.

        Args:
            username: The account the attempt was made against.
            lockout_seconds: How long the account stays locked, in seconds.
            threshold: The number of consecutive failures that locks it.

        Returns:
            The number of failed attempts the account now holds, or ``None``
            when the account does not exist.

        Raises:
            UserStoreUnavailableError: If the counter could not be written.
        """
        try:
            result = await self._session.execute(
                RECORD_FAILED_LOGIN_SQL,
                {
                    "username": username,
                    "threshold": threshold,
                    "lockout_seconds": lockout_seconds,
                },
            )
            await self._session.commit()
        except Exception as err:
            logger.error("Failed to record the failed login of '%s': %s", username, err)
            await self._rollback()
            raise UserStoreUnavailableError(
                f"The failed-login counter of '{username}' could not be written"
            ) from err

        row = result.mappings().first()
        if row is None:
            return None
        return int(row["failed_login_attempts"])

    async def record_successful_login(self, username: str) -> bool:
        """Clear the attempt counters and record the last login time.

        Args:
            username: The account that authenticated successfully.

        Returns:
            True when an account was reset, False when the account does not
            exist.

        Raises:
            UserStoreUnavailableError: If the reset could not be written.
        """
        try:
            result = await self._session.execute(RESET_LOGIN_COUNTERS_SQL, {"username": username})
            await self._session.commit()
        except Exception as err:
            logger.error("Failed to record the successful login of '%s': %s", username, err)
            await self._rollback()
            raise UserStoreUnavailableError(
                f"The login counters of '{username}' could not be reset"
            ) from err
        return result.mappings().first() is not None

    async def _rollback(self) -> None:
        """Discard a failed transaction without masking the original failure."""
        try:
            await self._session.rollback()
        except Exception as err:  # noqa: BLE001 - the original failure matters more
            logger.error("The rollback of the failed identity write failed too: %s", err)


async def get_root_administrator(session: Any) -> UserAccount | None:
    """Return the currently provisioned administrator account, if any.

    Raises:
        UserStoreUnavailableError: If the store could not be read.
    """
    repo = UserRepository(session)
    try:
        result = await session.execute(
            select(UserAccountModel).where(UserAccountModel.role == "ADMINISTRATOR").limit(1)
        )
    except Exception as err:
        logger.error("Failed to read the administrator account: %s", err)
        raise UserStoreUnavailableError("The administrator account could not be read") from err
    row = result.scalar_one_or_none()
    if row is None:
        return None
    return repo._account_from_row(row, "the administrator account")
