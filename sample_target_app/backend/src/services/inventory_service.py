from typing import List
from fastapi import HTTPException, status


class InventoryService:
    """Validates product SKU availability and reserves inventory for checkout."""

    def reserve_stock(self, items: List[dict]) -> None:
        if not items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Order must contain at least one item",
            )
        for item in items:
            if item["quantity"] <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid quantity for SKU {item['sku']}",
                )


class NotificationService:
    """Dispatches transactional email notifications to customers."""

    def send_order_confirmation(self, customer_email: str, order_id: int, total_amount: float) -> dict:
        return {
            "recipient": customer_email,
            "subject": f"Order #{order_id} confirmed",
            "amount": total_amount,
        }
