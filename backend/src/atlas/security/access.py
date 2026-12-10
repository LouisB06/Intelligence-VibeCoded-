"""Dataset-level access control. Admins see everything; others need an explicit DatasetPermission."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.core.errors import NotFoundError, PermissionDeniedError

LEVEL = {"READ": 1, "WRITE": 2, "ADMIN": 3}


def accessible_dataset_ids(db: Session, user_id: str, role: str, min_level: str = "READ") -> set[str] | None:
    """None means 'all datasets' (admin). Otherwise the explicit set the user holds at >= min_level."""
    from atlas.db.models import DatasetPermission

    if role == "admin":
        return None
    need = LEVEL[min_level]
    rows = db.execute(
        select(DatasetPermission.dataset_id, DatasetPermission.level).where(DatasetPermission.user_id == user_id)
    )
    return {d for d, lv in rows if LEVEL.get(lv, 0) >= need}


def require_dataset(db: Session, user_id: str, role: str, dataset_id: str, level: str = "READ") -> None:
    """Existence of a dataset the caller cannot read is not disclosed (404, not 403)."""
    allowed = accessible_dataset_ids(db, user_id, role, level)
    if allowed is not None and dataset_id not in allowed:
        from atlas.db.models import DatasetPermission

        has_any = db.execute(
            select(DatasetPermission).where(
                DatasetPermission.dataset_id == dataset_id, DatasetPermission.user_id == user_id
            )
        ).first()
        if has_any:
            raise PermissionDeniedError(f"requires {level} access to this dataset")
        raise NotFoundError("dataset not found")
