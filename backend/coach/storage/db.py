"""SQLAlchemy store: plan state, pending proposals, patch history."""

import sqlalchemy
from sqlalchemy import orm

from coach.models import plan, proposal


class _Base(orm.DeclarativeBase):
    pass


class _StateRow(_Base):
    __tablename__ = "state"
    id: orm.Mapped[int] = orm.mapped_column(primary_key=True)
    body: orm.Mapped[str] = orm.mapped_column(sqlalchemy.Text)


class _ProposalRow(_Base):
    __tablename__ = "proposals"
    id: orm.Mapped[str] = orm.mapped_column(primary_key=True)
    body: orm.Mapped[str] = orm.mapped_column(sqlalchemy.Text)
    plan_after: orm.Mapped[str | None] = orm.mapped_column(sqlalchemy.Text)


class _PatchRow(_Base):
    __tablename__ = "patches"
    id: orm.Mapped[int] = orm.mapped_column(
        primary_key=True, autoincrement=True
    )
    body: orm.Mapped[str] = orm.mapped_column(sqlalchemy.Text)
    state_before: orm.Mapped[str] = orm.mapped_column(sqlalchemy.Text)
    undone: orm.Mapped[bool] = orm.mapped_column(default=False)


class Store:
    """Persists the plan state and the edit history."""

    def __init__(self, url: str) -> None:
        """Opens (and creates if needed) the database at `url`."""
        self._engine = sqlalchemy.create_engine(url)
        _Base.metadata.create_all(self._engine)

    def get_state(self) -> proposal.State | None:
        """Returns the stored state, or None before the first save."""
        with orm.Session(self._engine) as session:
            row = session.get(_StateRow, 1)
            if row is None:
                return None
            return proposal.State.model_validate_json(row.body)

    def set_state(self, state: proposal.State) -> None:
        """Stores the state."""
        with orm.Session(self._engine) as session:
            session.merge(_StateRow(id=1, body=state.model_dump_json()))
            session.commit()

    def save_proposal(self, item: proposal.Proposal) -> None:
        """Stores a proposal together with its proposed plan."""
        after = item.plan_after
        with orm.Session(self._engine) as session:
            session.merge(
                _ProposalRow(
                    id=item.id,
                    body=item.model_dump_json(),
                    plan_after=after.model_dump_json() if after else None,
                )
            )
            session.commit()

    def get_proposal(self, proposal_id: str) -> proposal.Proposal | None:
        """Returns a stored proposal with its proposed plan, if any."""
        with orm.Session(self._engine) as session:
            row = session.get(_ProposalRow, proposal_id)
            if row is None:
                return None
            item = proposal.Proposal.model_validate_json(row.body)
            if row.plan_after is not None:
                item.plan_after = plan.Plan.model_validate_json(row.plan_after)
            return item

    def pending_proposals(self) -> list[proposal.Proposal]:
        """Returns proposals still waiting for the athlete, oldest first."""
        with orm.Session(self._engine) as session:
            rows = session.scalars(sqlalchemy.select(_ProposalRow)).all()
            items = [
                proposal.Proposal.model_validate_json(r.body) for r in rows
            ]
        waiting = [i for i in items if i.status in ("pending", "failed")]
        return sorted(waiting, key=lambda i: i.created_at)

    def add_patch(
        self, patch: proposal.Patch, before: proposal.State
    ) -> proposal.Patch:
        """Appends a patch and the state it replaced; returns it with id."""
        with orm.Session(self._engine) as session:
            row = _PatchRow(
                body=patch.model_dump_json(),
                state_before=before.model_dump_json(),
            )
            session.add(row)
            session.commit()
            return patch.model_copy(update={"id": row.id})

    def patches(self) -> list[proposal.Patch]:
        """Returns the whole edit history, newest first."""
        with orm.Session(self._engine) as session:
            rows = session.scalars(
                sqlalchemy.select(_PatchRow).order_by(_PatchRow.id.desc())
            ).all()
            return [
                proposal.Patch.model_validate_json(r.body).model_copy(
                    update={"id": r.id, "undone": r.undone}
                )
                for r in rows
            ]

    def undo_last(self) -> proposal.State | None:
        """Marks the last active patch undone; returns the prior state."""
        with orm.Session(self._engine) as session:
            row = session.scalars(
                sqlalchemy.select(_PatchRow)
                .where(_PatchRow.undone.is_(False))
                .order_by(_PatchRow.id.desc())
                .limit(1)
            ).first()
            if row is None:
                return None
            row.undone = True
            before = proposal.State.model_validate_json(row.state_before)
            session.commit()
            return before

    def can_undo(self) -> bool:
        """Returns whether there is an accepted patch left to undo."""
        return any(not p.undone for p in self.patches())

    def clear(self) -> None:
        """Deletes the state, the proposals, and the history."""
        with orm.Session(self._engine) as session:
            for table in (_StateRow, _ProposalRow, _PatchRow):
                session.execute(sqlalchemy.delete(table))
            session.commit()
