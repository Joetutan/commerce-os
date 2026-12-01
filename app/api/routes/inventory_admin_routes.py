from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.configs.db_connection import get_db
from app.repository.inventory_repository import InventoryRepository
from app.schemas.inventory_schema import (
    InventoryAdjust,
    InventoryPageResponse,
    InventoryResponse,
    InventorySet,
)
from app.service.inventory_service import InventoryService
from app.utils.auth_dependencies import require_admin

router = APIRouter(
    prefix="/api/v1/admin/inventory",
    tags=["inventory-admin"],
    dependencies=[Depends(require_admin)],
)


def get_inventory_service(db: Annotated[Session, Depends(get_db)]) -> InventoryService:
    return InventoryService(InventoryRepository(db))


@router.get("", response_model=InventoryPageResponse)
def list_inventory(
    service: Annotated[InventoryService, Depends(get_inventory_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> InventoryPageResponse:
    return service.list_inventory(limit=limit, offset=offset)


@router.get("/{variant_id}", response_model=InventoryResponse)
def get_variant(
    variant_id: UUID,
    service: Annotated[InventoryService, Depends(get_inventory_service)],
) -> InventoryResponse:
    return service.get_variant(variant_id=variant_id)


@router.patch("/{variant_id}", response_model=InventoryResponse)
def set_inventory(
    variant_id: UUID,
    data: InventorySet,
    service: Annotated[InventoryService, Depends(get_inventory_service)],
) -> InventoryResponse:
    return service.set_inventory(variant_id=variant_id, on_hand=data.on_hand)


@router.post("/{variant_id}", response_model=InventoryResponse)
def adjust_inventory(
    variant_id: UUID,
    data: InventoryAdjust,
    service: Annotated[InventoryService, Depends(get_inventory_service)],
) -> InventoryResponse:
    return service.adjust_inventory(variant_id=variant_id, delta=data.delta)
