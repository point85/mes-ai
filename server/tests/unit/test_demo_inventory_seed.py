from __future__ import annotations

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from mes.core.demo.service import _receive_and_putaway_demo_lot
from mes.core.inventory.exceptions import InvalidTransactionException
from mes.core.inventory.service import InventoryTransactionService


@pytest.mark.asyncio
async def test_demo_seed_skips_already_received_unit_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    receive = AsyncMock(side_effect=[
        InvalidTransactionException(
            "Unit-tracked inventory has already been received",
        ),
        None,
    ])
    putaway = AsyncMock()
    monkeypatch.setattr(InventoryTransactionService, "receive", receive)
    monkeypatch.setattr(InventoryTransactionService, "putaway", putaway)

    session = AsyncMock(spec=AsyncSession)
    for index in range(2):
        received = await _receive_and_putaway_demo_lot(
            session,
            material_lot_id=uuid4(),
            receiving_location_id=uuid4(),
            storage_location_id=uuid4(),
            quantity=1,
            reason="Demo seed — initial goods receipt",
            putaway_reason="Demo seed — initial putaway",
            scenario="CPG",
        )
        assert received is (index == 1)

    putaway.assert_awaited_once()
    assert "Skipping already-received unit-tracked lot" in caplog.text


@pytest.mark.asyncio
async def test_demo_seed_propagates_other_inventory_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    receive = AsyncMock(
        side_effect=InvalidTransactionException("Invalid receipt quantity"),
    )
    monkeypatch.setattr(InventoryTransactionService, "receive", receive)

    with pytest.raises(InvalidTransactionException, match="Invalid receipt quantity"):
        await _receive_and_putaway_demo_lot(
            AsyncMock(spec=AsyncSession),
            material_lot_id=uuid4(),
            receiving_location_id=uuid4(),
            storage_location_id=uuid4(),
            quantity=1,
            reason="Demo seed — initial goods receipt",
            putaway_reason="Demo seed — initial putaway",
            scenario="CPG",
        )
