from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, computed_field


class CartItemCreate(BaseModel):
    variant_id: UUID
    quantity: int = Field(default=1, ge=1, le=99)


class CartItemUpdate(BaseModel):
    quantity: int = Field(ge=1, le=99)


class CartProductResponse(BaseModel):
    id: UUID
    slug: str
    name: str
    model_config = {"from_attributes": True}


class CartVariantResponse(BaseModel):
    id: UUID
    sku: str
    name: str
    price: Decimal
    currency: str
    attributes: dict[str, str]
    product: CartProductResponse
    model_config = {"from_attributes": True}


class CartItemResponse(BaseModel):
    id: UUID
    quantity: int
    variant: CartVariantResponse
    model_config = {"from_attributes": True}

    @computed_field
    @property
    def line_total(self) -> Decimal:
        return self.variant.price * self.quantity


class CartResponse(BaseModel):
    id: UUID
    catalog_id: UUID | None
    items: list[CartItemResponse]
    model_config = {"from_attributes": True}

    @computed_field
    @property
    def total_quantity(self) -> int:
        return sum(item.quantity for item in self.items)

    @computed_field
    @property
    def subtotal(self) -> Decimal:
        return sum((item.line_total for item in self.items), Decimal("0.00"))

    @computed_field
    @property
    def currency(self) -> str | None:
        return self.items[0].variant.currency if self.items else None
