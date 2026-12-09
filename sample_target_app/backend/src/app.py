from fastapi import FastAPI
from src.routes.auth_routes import router as auth_router
from src.routes.order_routes import router as order_router
from src.routes.user_routes import router as user_router

app = FastAPI(title="ShopFlow Commerce API")
app.include_router(auth_router)
app.include_router(order_router)
app.include_router(user_router)
