from fastapi import APIRouter, Depends
from src.controllers.order_controller import CreateOrderRequest, OrderController

router = APIRouter()


@router.post("/api/orders")
def create_order_endpoint(
    payload: CreateOrderRequest,
    current_user_id: int = 1,
    controller: OrderController = Depends(),
):
    return controller.create_order(current_user_id, payload)


@router.get("/api/orders")
def list_orders_endpoint(current_user_id: int = 1, controller: OrderController = Depends()):
    return controller.list_orders(current_user_id)
