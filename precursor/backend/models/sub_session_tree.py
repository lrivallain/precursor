"""SubSessionTree model: what a sub-session tree's root spent itself (#587).

A tree's turn budget counts the turns started in it (``services/sub_sessions/
budget``). Its children's are on their ``SubSession`` rows; the root has no row
of its own, so the turns ``send_to_session`` starts there are counted here.
"""

from __future__ import annotations

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from precursor.backend.models.base import Base, TimestampMixin


class SubSessionTree(Base, TimestampMixin):
    __tablename__ = "sub_session_trees"

    root_public_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    root_turns: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
