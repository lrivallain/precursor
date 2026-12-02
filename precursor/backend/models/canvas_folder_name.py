"""A display name the user gave a canvas folder (issue #556).

Canvas folders are named after their conversation's public id on disk; this row
overrides what the Files tree shows for one, without renaming it. Keyed by the
folder name so the override follows the folder, not the conversation row.
"""

from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from precursor.backend.models.base import Base, TimestampMixin

MAX_CANVAS_FOLDER_NAME = 200


class CanvasFolderName(Base, TimestampMixin):
    __tablename__ = "canvas_folder_names"

    folder: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(MAX_CANVAS_FOLDER_NAME), nullable=False)
