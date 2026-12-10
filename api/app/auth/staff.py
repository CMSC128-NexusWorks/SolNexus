import re
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import Connection, text

from app.auth.models import StaffUser
from app.auth.sessions import revoke_user_sessions

MIN_PASSWORD_LENGTH = 12
# Same pattern as the staff_users_email_check constraint (migration 0002). Checking first turns a bad
# address into a clear ValueError instead of an IntegrityError traceback that prints the INSERT.
_EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+")

_hasher = PasswordHasher()
# Checked when the email is unknown, so a missing account takes as long as a wrong password.
_UNKNOWN_USER_HASH = _hasher.hash("solnexus-unknown-user")


def authenticate(conn: Connection, email: str, password: str) -> StaffUser | None:
    """Return the staff member if the credentials match an active account, otherwise None."""
    row = conn.execute(
        text("SELECT user_id, email, password_hash, is_active FROM app.staff_users WHERE email = :email"),
        {"email": email},
    ).one_or_none()
    matches = _password_matches(row.password_hash if row else _UNKNOWN_USER_HASH, password)
    if not matches or row is None or not row.is_active:
        return None
    return StaffUser(user_id=row.user_id, email=row.email)


def _password_matches(password_hash: str, password: str) -> bool:
    """Whether the password fits the stored argon2 hash. A wrong password or an unusable hash is False, never an error."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        # InvalidHashError covers the unusable placeholder hashes in api/fixtures/dev_seed.sql.
        return False


def set_staff_password(conn: Connection, email: str, password: str) -> UUID:
    """Create a staff account, or reset its password and reactivate it. Signs out its existing sessions."""
    if not _EMAIL_PATTERN.fullmatch(email):
        raise ValueError("Email must be a full address, like name@example.test")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    user_id = conn.execute(
        text(
            """
            INSERT INTO app.staff_users (email, password_hash) VALUES (:email, :password_hash)
            ON CONFLICT (email) DO UPDATE SET password_hash = EXCLUDED.password_hash, is_active = true
            RETURNING user_id
            """
        ),
        {"email": email, "password_hash": _hasher.hash(password)},
    ).scalar_one()
    revoke_user_sessions(conn, user_id)
    return user_id


def ensure_staff_password(conn: Connection, email: str, password: str) -> bool:
    """Make sure the account exists, is active and accepts this password. Returns True if anything was written.

    Unlike set_staff_password, an account that already matches is left untouched, so its sessions survive. The demo
    stack runs this on every `docker compose up` (app.demo_staff_login): writing unconditionally would sign the
    presenter out on each restart.
    """
    row = conn.execute(
        text("SELECT password_hash, is_active FROM app.staff_users WHERE email = :email"),
        {"email": email},
    ).one_or_none()
    if row is not None and row.is_active and _password_matches(row.password_hash, password):
        return False
    # Missing, deactivated, or a different password (someone reset it by hand): restore the fixed one. This path
    # validates the email and length and signs out the account's sessions, like any other reset.
    set_staff_password(conn, email, password)
    return True
