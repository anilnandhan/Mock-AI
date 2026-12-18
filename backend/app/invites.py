"""Invite emails from the command line (a fallback for when the admin page can't be used).

    uv run python -m app.invites add someone@example.com [another@example.com ...]
    uv run python -m app.invites remove someone@example.com
    uv run python -m app.invites list
"""

import sys

from sqlmodel import Session, select

from .api.account import add_invite
from .db import engine, init_db
from .models import AccessRequest, Invite


def main(args: list[str]) -> None:
    if not args or args[0] not in ("add", "remove", "list"):
        sys.exit(__doc__)
    init_db()
    with Session(engine) as db:
        if args[0] == "list":
            for inv in db.exec(select(Invite).order_by(Invite.email)).all():
                print(f"invited  {inv.email}")
            for req in db.exec(select(AccessRequest).order_by(AccessRequest.email)).all():
                print(f"waiting  {req.email}  {req.name}")
            return
        for email in (a.strip().lower() for a in args[1:]):
            if args[0] == "add":
                print(f"{'invited' if add_invite(db, email, 'cli') else 'already invited'}: {email}")
            else:
                row = db.get(Invite, email)
                if row:
                    db.delete(row)
                    db.commit()
                print(f"{'removed' if row else 'not invited'}: {email}")


if __name__ == "__main__":
    main(sys.argv[1:])
