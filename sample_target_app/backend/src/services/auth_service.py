import hashlib
import hmac
import time
from fastapi import HTTPException, status
from src.repositories.user_repository import UserRepository


def verify_password(plain_password: str, stored_hash: str) -> bool:
    candidate = hashlib.sha256(plain_password.encode("utf-8")).hexdigest()
    return hmac.compare_digest(candidate, stored_hash)


def create_access_token(user_id: int, role: str) -> str:
    issued = int(time.time())
    return f"jwt_{user_id}_{role}_{issued}"


class AuthService:
    """Handles credential verification and JWT token issuance."""

    def __init__(self, user_repo: UserRepository):
        self.user_repo = user_repo

    def authenticate_user(self, email: str, password: str) -> dict:
        user = self.user_repo.find_by_email(email)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is deactivated",
            )

        if not verify_password(password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        updated_user = self.user_repo.update_last_login(user)
        token = create_access_token(updated_user.id, updated_user.role)
        return {
            "accessToken": token,
            "user": {
                "id": updated_user.id,
                "email": updated_user.email,
                "fullName": updated_user.full_name,
                "role": updated_user.role,
            },
        }
