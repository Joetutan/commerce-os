"""FastAPI application entry point."""

from fastapi import FastAPI

from app.api.routes.auth_routes import router as auth_router
from app.api.routes.cart_routes import router as cart_router
from app.api.routes.catalog_admin_routes import router as catalog_admin_router
from app.api.routes.catalog_routes import router as catalog_router
from app.api.routes.inventory_admin_routes import router as inventory_admin_router
from app.api.routes.order_admin_routes import router as order_admin_router
from app.api.routes.order_routes import router as order_router
from app.api.routes.payment_routes import router as payment_router
from app.api.routes.payment_webhook_routes import router as payment_webhook_router

app = FastAPI(title="Commerce-OS e-commerce platform", version="0.1.0")

app.include_router(auth_router)
app.include_router(catalog_router)
app.include_router(catalog_admin_router)
app.include_router(cart_router)
app.include_router(order_router)
app.include_router(order_admin_router)
app.include_router(payment_router)
app.include_router(inventory_admin_router)
app.include_router(payment_webhook_router)
