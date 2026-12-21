"""Password hashing with argon2id (#79, used for login in #80).

argon2id is the current OWASP recommendation: memory-hard, so guessing passwords on a GPU is slow and costly.
The library's defaults (RFC 9106 low-memory profile) are used, and the salt and settings are stored inside
the hash, so they can be raised later: a login with an outdated hash re-hashes it (needs_rehash).
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 12  # NIST SP 800-63B: length matters more than character rules, which aren't imposed

_hasher = PasswordHasher()


def check_strength(password):
    """The reason a new password is refused, or None."""
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    return None


def hash_password(password):
    return _hasher.hash(password)


def verify_password(password_hash, password):
    """True when password matches. A malformed hash counts as no match, never as an error."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash):
    return _hasher.check_needs_rehash(password_hash)
