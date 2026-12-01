from uuid import UUID

from fastapi import HTTPException, status

from app.repository.inventory_repository import InventoryRepository
from app.schemas.inventory_schema import InventoryPageResponse, InventoryResponse


class InventoryService:
    def __init__(self, repository: InventoryRepository) -> None:
        self.repository = repository

    def list_inventory(self, limit: int, offset: int) -> InventoryPageResponse:
        items, total = self.repository.get_inventory(limit=limit, offset=offset)
        rows = [InventoryResponse.model_validate(item) for item in items]
        return InventoryPageResponse(
            items=rows,
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_variant(self, variant_id: UUID) -> InventoryResponse:
        inventory = self.repository.get_by_variant_id(variant_id=variant_id)
        if inventory is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Inventory not found",
            )
        return InventoryResponse.model_validate(inventory)

    def set_inventory(self, variant_id: UUID, on_hand: int) -> InventoryResponse:
        if not self.repository.variant_exists(variant_id=variant_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Variant not found",
            )

        inventory = self.repository.set_inventory_by_id(
            variant_id=variant_id,
            on_hand=on_hand,
        )
        if inventory is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="on_hand cannot be less than reserved",
            )

        response = InventoryResponse.model_validate(inventory)
        self.repository.commit()
        return response

    def adjust_inventory(self, variant_id: UUID, delta: int) -> InventoryResponse:
        if not self.repository.variant_exists(variant_id=variant_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Variant not found",
            )

        inventory = self.repository.adjust_inventory_by_id(
            variant_id=variant_id,
            delta=delta,
        )
        if inventory is None:
            if self.repository.get_by_variant_id(variant_id=variant_id) is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Inventory not found",
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Adjustment would leave on_hand below zero or reserved",
            )

        response = InventoryResponse.model_validate(inventory)
        self.repository.commit()
        return response
