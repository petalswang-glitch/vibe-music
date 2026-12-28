"""Admin audit trail helper."""

from datetime import UTC, datetime

from app.models import AuditLog


async def log_admin_action(
    session,
    *,
    admin_id: int | None,
    action: str,
    target_type: str,
    target_id: int | str | None = None,
    detail: str | None = None,
) -> None:
    session.add(
        AuditLog(
            actor_admin_id=admin_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            detail=detail,
            created_at=datetime.now(UTC),
        )
    )
    await session.commit()
