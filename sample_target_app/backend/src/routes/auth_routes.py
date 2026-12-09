from fastapi import APIRouter, Depends
from src.controllers.auth_controller import AuthController, LoginRequest

router = APIRouter()


@router.post("/api/auth/login")
def login_endpoint(payload: LoginRequest, controller: AuthController = Depends()):
    return controller.login(payload)


@router.post("/api/auth/logout")
def logout_endpoint(controller: AuthController = Depends()):
    return controller.logout()
