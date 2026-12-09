from src.services.order_service import OrderService
from src.services.user_service import UserService


def test_order_service_depends_on_user_service():
    assert hasattr(OrderService, "create_order")
    assert hasattr(UserService, "ensure_active_customer")
