from decimal import Decimal
from re import fullmatch
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.models.catalog_model import ProductStatus
from app.utils.currency import validate_currency_code


def _normalize_slug(value: str) -> str:
    """Normalize to lowercase kebab-case so URLs stay stable."""
    value = value.strip().lower()
    if not fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise ValueError("slug must be lowercase kebab-case")
    return value


def _normalize_sku(value: str) -> str:
    """Trim the SKU and reject characters that break lookups."""
    value = value.strip()
    if not fullmatch(r"[A-Za-z0-9._-]+", value):
        raise ValueError(
            "sku may contain letters, digits, dots, underscores, and hyphens"
        )
    return value


class CatalogCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    currency: str = Field(min_length=3, max_length=3)

    @field_validator("slug")
    @classmethod
    def normalize_slug(cls, value: str) -> str:
        return _normalize_slug(value)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        return validate_currency_code(value)


class CatalogResponse(BaseModel):
    id: UUID
    slug: str
    name: str
    currency: str
    model_config = {"from_attributes": True}


class PaginatedCatalogs(BaseModel):
    items: list[CatalogResponse]
    total: int
    limit: int
    offset: int


class VariantCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    attributes: dict[str, str] = Field(default_factory=dict)
    model_config = {"extra": "forbid"}

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        return _normalize_sku(value)


class ProductCreate(BaseModel):
    catalog_id: UUID
    slug: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    brand: str = Field(min_length=1, max_length=255)
    description: str | None = None

    @field_validator("slug")
    @classmethod
    def normalize_slug(cls, value: str) -> str:
        return _normalize_slug(value)

    @field_validator("brand", mode="before")
    @classmethod
    def normalize_brand(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class VariantResponse(BaseModel):
    id: UUID
    sku: str
    name: str
    price: Decimal
    currency: str
    attributes: dict[str, str]
    model_config = {"from_attributes": True}


class VariantAvailabilityResponse(BaseModel):
    sku: str
    available: int | None
    in_stock: bool


class VariantUpdate(BaseModel):
    sku: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    attributes: dict[str, str] | None = Field(default=None)
    model_config = {"extra": "forbid"}

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        return _normalize_sku(value)


class ProductResponse(BaseModel):
    id: UUID
    catalog_id: UUID
    slug: str
    name: str
    brand: str
    description: str | None
    status: ProductStatus
    variants: list[VariantResponse]
    model_config = {"from_attributes": True}


class ProductUpdate(BaseModel):
    slug: str | None = Field(default=None, min_length=1, max_length=255)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    brand: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None

    @field_validator("slug")
    @classmethod
    def normalize_slug(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_slug(value)

    @field_validator("brand", mode="before")
    @classmethod
    def normalize_brand(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("brand")
    @classmethod
    def reject_null_brand(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("brand cannot be null")
        return value


class PaginatedProducts(BaseModel):
    items: list[ProductResponse]
    total: int
    limit: int
    offset: int
