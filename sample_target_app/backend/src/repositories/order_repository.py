from typing import List
from sqlalchemy.orm import Session
from src.models.order_model import OrderItemModel, OrderModel


class OrderRepository:
    """Data access layer for OrderModel and OrderItemModel."""

    def __init__(self, db_session: Session):
        self.db = db_session

    def save_order(
        self,
        user_id: int,
        shipping_address: str,
        payment_method: str,
        total_amount: float,
        items_data: List[dict],
    ) -> OrderModel:
        order = OrderModel(
            user_id=user_id,
            shipping_address=shipping_address,
            payment_method=payment_method,
            status="CONFIRMED",
            total_amount=total_amount,
        )
        self.db.add(order)
        self.db.flush()

        for item in items_data:
            line = OrderItemModel(
                order_id=order.id,
                sku=item["sku"],
                quantity=item["quantity"],
                unit_price=item["unit_price"],
            )
            self.db.add(line)

        self.db.commit()
        self.db.refresh(order)
        return order

    def find_orders_by_user(self, user_id: int) -> List[OrderModel]:
        return (
            self.db.query(OrderModel)
            .filter(OrderModel.user_id == user_id)
            .order_by(OrderModel.created_at.desc())
            .all()
        )

    def count_orders_by_user(self, user_id: int) -> int:
        return self.db.query(OrderModel).filter(OrderModel.user_id == user_id).count()
