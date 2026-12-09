from fastapi import HTTPException, status
from src.models.user_model import UserModel
from src.repositories.order_repository import OrderRepository
from src.repositories.user_repository import UserRepository


class UserService:
    """Core user domain service for profile retrieval, updates, and eligibility checks."""

    def __init__(self, user_repo: UserRepository, order_repo: OrderRepository):
        self.user_repo = user_repo
        self.order_repo = order_repo

    def get_user_profile(self, user_id: int) -> dict:
        user = self.user_repo.find_by_id(user_id)
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        total_orders = self.order_repo.count_orders_by_user(user.id)
        return self._serialize_profile(user, total_orders)

    def update_user_profile(self, user_id: int, full_name: str) -> dict:
        user = self.user_repo.find_by_id(user_id)
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        updated = self.user_repo.update_full_name(user, full_name.strip())
        total_orders = self.order_repo.count_orders_by_user(updated.id)
        return self._serialize_profile(updated, total_orders)

    def ensure_active_customer(self, user_id: int) -> UserModel:
        user = self.user_repo.find_by_id(user_id)
        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active customer account required",
            )
        return user

    def _serialize_profile(self, user: UserModel, total_orders: int) -> dict:
        return {
            "id": user.id,
            "email": user.email,
            "fullName": user.full_name,
            "role": user.role,
            "isActive": user.is_active,
            "totalOrders": total_orders,
            "lastLoginAt": user.last_login_at.isoformat() if user.last_login_at else None,
        }
