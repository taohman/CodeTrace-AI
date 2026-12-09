from typing import List
from src.repositories.order_repository import OrderRepository
from src.services.inventory_service import InventoryService, NotificationService
from src.services.user_service import UserService


class OrderService:
    """Coordinates customer validation, stock reservation, order persistence, and confirmation."""

    def __init__(
        self,
        order_repo: OrderRepository,
        user_service: UserService,
        inventory_service: InventoryService,
        notification_service: NotificationService,
    ):
        self.order_repo = order_repo
        self.user_service = user_service
        self.inventory_service = inventory_service
        self.notification_service = notification_service

    def create_order(
        self,
        user_id: int,
        shipping_address: str,
        payment_method: str,
        items: List[dict],
    ) -> dict:
        customer = self.user_service.ensure_active_customer(user_id)
        self.inventory_service.reserve_stock(items)

        total_amount = sum(item["quantity"] * item["unit_price"] for item in items)
        saved_order = self.order_repo.save_order(
            user_id=customer.id,
            shipping_address=shipping_address,
            payment_method=payment_method,
            total_amount=total_amount,
            items_data=items,
        )
        self.notification_service.send_order_confirmation(
            customer_email=customer.email,
            order_id=saved_order.id,
            total_amount=total_amount,
        )
        return {
            "orderId": saved_order.id,
            "status": saved_order.status,
            "totalAmount": saved_order.total_amount,
            "createdAt": saved_order.created_at.isoformat(),
        }

    def list_customer_orders(self, user_id: int) -> List[dict]:
        self.user_service.ensure_active_customer(user_id)
        orders = self.order_repo.find_orders_by_user(user_id)
        return [
            {
                "orderId": o.id,
                "status": o.status,
                "totalAmount": o.total_amount,
                "createdAt": o.created_at.isoformat(),
            }
            for o in orders
        ]
