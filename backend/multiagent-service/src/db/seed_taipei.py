"""
One-shot seeders for Taipei static metadata that can run in lifespan.

Currently:
  - seed_parking_lots: loads the TCMSV parking-lot static feed into
    `parking_lot` (see src.agents.parking). No-op if source lots are already
    stored. Network errors are logged and swallowed, so the service still
    boots, and the parking refresh loop retries while the table is empty.

VD static metadata (`vd_static`) is intentionally NOT here: data-init
publishes it with the directed roads and their turn restrictions.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from src.agents import parking


async def seed_parking_lots(session: AsyncSession) -> int:
    """Seed `parking_lot` from the TCMSV static feed if it holds no source lots."""
    return await parking.seed_parking_lots(session)
