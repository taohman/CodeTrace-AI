from pydantic import BaseModel
from src.services.auth_service import AuthService


class LoginRequest(BaseModel):
    email: str
    password: str


class AuthController:
    """HTTP controller handling authentication requests."""

    def __init__(self, auth_service: AuthService):
        self.auth_service = auth_service

    def login(self, payload: LoginRequest) -> dict:
        return self.auth_service.authenticate_user(
            email=payload.email.strip().lower(),
            password=payload.password,
        )

    def logout(self) -> dict:
        return {"status": "logged_out"}
