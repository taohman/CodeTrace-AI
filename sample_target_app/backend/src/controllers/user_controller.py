from pydantic import BaseModel
from src.services.user_service import UserService


class UpdateProfileRequest(BaseModel):
    fullName: str


class UserController:
    """HTTP controller handling user profile endpoints."""

    def __init__(self, user_service: UserService):
        self.user_service = user_service

    def get_profile(self, current_user_id: int) -> dict:
        return self.user_service.get_user_profile(current_user_id)

    def update_profile(self, current_user_id: int, payload: UpdateProfileRequest) -> dict:
        return self.user_service.update_user_profile(current_user_id, payload.fullName)
