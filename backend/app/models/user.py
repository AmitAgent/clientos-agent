from sqlalchemy import String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model


class User(Model):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str | None] = mapped_column(String(200), default=None)
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
