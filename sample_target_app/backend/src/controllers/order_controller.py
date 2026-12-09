from typing import List
from pydantic import BaseModel
from src.services.order_service import OrderService


class OrderLineRequest(BaseModel):
    sku: str
    quantity: int
    unitPrice: float


class CreateOrderRequest(BaseModel):
    shippingAddress: str
    paymentMethod: str
    items: List[OrderLineRequest]


class OrderController:
    """HTTP controller handling customer order creation and listing."""

    def __init__(self, order_service: OrderService):
        self.order_service = order_service

    def create_order(self, current_user_id: int, payload: CreateOrderRequest) -> dict:
        normalized_items = [
            {"sku": i.sku, "quantity": i.quantity, "unit_price": i.unitPrice}
            for i in payload.items
        ]
        return self.order_service.create_order(
            user_id=current_user_id,
            shipping_address=payload.shippingAddress,
            payment_method=payload.paymentMethod,
            items=normalized_items,
        )

    def list_orders(self, current_user_id: int) -> List[dict]:
        return self.order_service.list_customer_orders(current_user_id)
