"""Where a moved workspace file went (issue #557).

Moving a file to another workspace leaves everything that only *mentions* its
old place (message bodies, canvas fences, tool-call links) as it was; those
resolve through this table instead. One row per moved file, so a lookup is an
exact match. Chains are compressed when a row is written (A→B→C stores A→C),
so a lookup is always one hop. A real file at the old place wins over its row.
"""

from __future__ import annotations

from sqlalchemy import ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from precursor.backend.models.base import Base, TimestampMixin


class WorkspaceRedirect(Base, TimestampMixin):
    __tablename__ = "workspace_redirects"
    __table_args__ = (
        UniqueConstraint("src_workspace_id", "src_path", name="uq_workspace_redirect_src"),
        Index("ix_workspace_redirect_dst", "dst_workspace_id", "dst_path"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    src_workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    # Relative to the workspace's browse root, normalised (``a/b``).
    src_path: Mapped[str] = mapped_column(Text, nullable=False)
    dst_workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    dst_path: Mapped[str] = mapped_column(Text, nullable=False)
