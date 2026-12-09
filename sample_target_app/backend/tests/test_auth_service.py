from src.services.auth_service import AuthService, verify_password


def test_password_verification_rejects_wrong_password():
    assert verify_password("wrong", "deadbeef") is False


def test_auth_service_login_contract():
    assert hasattr(AuthService, "authenticate_user")
