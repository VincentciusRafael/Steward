"""Generate an INSERT for a dashboard user with a real password hash.

Passwords in `users.password_hash` are PBKDF2-HMAC-SHA256 hashes (see
`steward.auth.hash_password`), so plain SQL cannot create a login by itself.
Run this script with your chosen password and paste the printed SQL into
Supabase (or any PostgreSQL client).

Usage:
  python backend/sql/make_user_sql.py admin@example.com "Pilih-Password-Kuat" admin
  python backend/sql/make_user_sql.py staff@example.com "Password-Lain" operator

Roles: viewer, operator, admin.
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from steward.auth import hash_password  # noqa: E402


def lit(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("email")
    ap.add_argument("password")
    ap.add_argument("role", nargs="?", default="operator",
                    choices=["viewer", "operator", "admin"])
    ap.add_argument("--name", default="", help="display name (default: part before @)")
    args = ap.parse_args()

    email = args.email.strip().lower()
    name = args.name.strip() or email.split("@", 1)[0]
    try:
        pw_hash = hash_password(args.password)
    except ValueError as e:
        raise SystemExit(f"error: {e}")

    print(
        "INSERT INTO users (id, email, name, password_hash, role, active, created_at)\n"
        f"VALUES ({lit(uuid.uuid4().hex)}, {lit(email)}, {lit(name[:200])},\n"
        f"        {lit(pw_hash)}, {lit(args.role)}, true, now())\n"
        "ON CONFLICT (email) DO NOTHING;"
    )


if __name__ == "__main__":
    main()
