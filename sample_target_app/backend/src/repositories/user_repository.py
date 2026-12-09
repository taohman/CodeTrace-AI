from datetime import datetime
from typing import Optional
from sqlalchemy.orm import Session
from src.models.user_model import UserModel


class UserRepository:
    """Data access layer for UserModel queries and persistence."""

    def __init__(self, db_session: Session):
        self.db = db_session

    def find_by_email(self, email: str) -> Optional[UserModel]:
        return self.db.query(UserModel).filter(UserModel.email == email).first()

    def find_by_id(self, user_id: int) -> Optional[UserModel]:
        return self.db.query(UserModel).filter(UserModel.id == user_id).first()

    def update_last_login(self, user: UserModel) -> UserModel:
        user.last_login_at = datetime.utcnow()
        self.db.commit()
        self.db.refresh(user)
        return user

    def update_full_name(self, user: UserModel, full_name: str) -> UserModel:
        user.full_name = full_name
        self.db.commit()
        self.db.refresh(user)
        return user
