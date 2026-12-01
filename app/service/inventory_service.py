from app.repository.inventory_repository import InventoryRepository
from app.schemas.inventory_schema import InventoryPageResponse, InventoryResponse


class InventoryService:
    def __init__(self, repository: InventoryRepository) -> None:
        self.repository = repository

    def list_inventory(self, limit: int, offset: int) -> InventoryPageResponse:
        items, total = self.repository.get_inventory(limit=limit, offset=offset)
        variants = [InventoryResponse.model_validate(item) for item in items]
        return InventoryPageResponse(
            items=variants,
            total=total,
            limit=limit,
            offset=offset,
        )
