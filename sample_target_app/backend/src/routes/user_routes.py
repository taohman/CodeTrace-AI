from fastapi import APIRouter, Depends
from src.controllers.user_controller import UpdateProfileRequest, UserController

router = APIRouter()


@router.get("/api/users/profile")
def get_user_profile_endpoint(current_user_id: int = 1, controller: UserController = Depends()):
    return controller.get_profile(current_user_id)


@router.put("/api/users/profile")
def update_user_profile_endpoint(
    payload: UpdateProfileRequest,
    current_user_id: int = 1,
    controller: UserController = Depends(),
):
    return controller.update_profile(current_user_id, payload)
