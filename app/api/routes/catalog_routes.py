from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.configs.db_connection import get_db
from app.models.catalog_model import ProductSort
from app.repository.catalog_repository import CatalogRepository
from app.schemas.catalog_schema import (
    PaginatedProducts,
    ProductResponse,
    VariantAvailabilityResponse,
    VariantResponse,
)
from app.service.catalog_service import CatalogService

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])


def get_catalog_service(db: Annotated[Session, Depends(get_db)]) -> CatalogService:
    return CatalogService(CatalogRepository(db))


@router.get("/products", response_model=PaginatedProducts)
def list_products(
    service: Annotated[CatalogService, Depends(get_catalog_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    catalog_id: Annotated[UUID | None, Query()] = None,
    key_word: Annotated[str | None, Query(max_length=200)] = None,
    brand: Annotated[str | None, Query(max_length=255)] = None,
    min_price: Annotated[Decimal | None, Query(ge=0)] = None,
    max_price: Annotated[Decimal | None, Query(ge=0)] = None,
    available: Annotated[bool | None, Query()] = None,
    sort: Annotated[ProductSort, Query()] = ProductSort.NAME,
) -> PaginatedProducts:
    return service.list_products(
        limit=limit,
        offset=offset,
        catalog_id=catalog_id,
        key_word=key_word,
        brand=brand,
        min_price=min_price,
        max_price=max_price,
        available=available,
        sort=sort,
    )


@router.get("/product/{slug}", response_model=ProductResponse)
def get_product(
    slug: str, service: Annotated[CatalogService, Depends(get_catalog_service)]
) -> ProductResponse:
    return service.get_product(slug=slug)


@router.get("/variant/{sku}", response_model=VariantResponse)
def get_variant(
    sku: str, service: Annotated[CatalogService, Depends(get_catalog_service)]
) -> VariantResponse:
    return service.get_variant(sku=sku)


@router.get(
    "/variant/{sku}/availability",
    response_model=VariantAvailabilityResponse,
)
def get_variant_availability(
    sku: str,
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> VariantAvailabilityResponse:
    return service.get_variant_availability(sku=sku)
