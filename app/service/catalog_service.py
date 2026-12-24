from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status

from app.models.catalog_model import ProductSort
from app.repository.catalog_repository import CatalogRepository
from app.schemas.catalog_schema import (
    PaginatedProducts,
    ProductResponse,
    VariantAvailabilityResponse,
    VariantResponse,
)


class CatalogService:
    def __init__(self, repository: CatalogRepository) -> None:
        self.repository = repository

    def list_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
        key_word: str | None = None,
        brand: str | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        available: bool | None = None,
        sort: ProductSort = ProductSort.NAME,
    ) -> PaginatedProducts:

        if key_word is not None:
            key_word = key_word.strip() or None

        if brand is not None:
            brand = brand.strip() or None

        items, total = self.repository.get_active_products(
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
        products = [ProductResponse.model_validate(item) for item in items]
        return PaginatedProducts(
            items=products,
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_product(self, slug: str) -> ProductResponse:
        product = self.repository.get_product(slug=slug)

        if product is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
            )
        return ProductResponse.model_validate(product)

    def get_variant(self, sku: str) -> VariantResponse:
        variant = self.repository.get_variant(sku=sku)

        if variant is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found"
            )
        return VariantResponse.model_validate(variant)

    def get_variant_availability(self, sku: str) -> VariantAvailabilityResponse:
        row = self.repository.get_variant_availability(sku)

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found"
            )

        stored_sku, available = row
        return VariantAvailabilityResponse(
            sku=stored_sku,
            available=available,
            in_stock=available is None or available > 0,
        )
