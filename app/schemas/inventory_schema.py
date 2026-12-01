from uuid import UUID

from pydantic import AliasPath, BaseModel, ConfigDict, Field, computed_field


class InventoryResponse(BaseModel):
    variant_id: UUID
    sku: str = Field(validation_alias=AliasPath("variant", "sku"))
    product_slug: str = Field(validation_alias=AliasPath("variant", "product", "slug"))
    product_name: str = Field(validation_alias=AliasPath("variant", "product", "name"))
    on_hand: int
    reserved: int

    @computed_field
    @property
    def available(self) -> int:
        return self.on_hand - self.reserved

    model_config = ConfigDict(from_attributes=True)


class InventoryPageResponse(BaseModel):
    items: list[InventoryResponse]
    total: int
    limit: int
    offset: int


class InventorySet(BaseModel):
    on_hand: int = Field(ge=0)


class InventoryAdjust(BaseModel):
    delta: int
