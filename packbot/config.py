import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    token: str
    owner_id: int | None
    api_url: str | None
    data_dir: Path


def load() -> Config:
    token = os.environ.get("BOT_TOKEN", "").strip()
    owner = os.environ.get("OWNER_ID", "").strip()
    if not token:
        sys.exit("BOT_TOKEN خالیه. توکن رو از @BotFather بگیر و توی فایل .env بذار.")
    if owner and not owner.isdecimal():
        sys.exit("OWNER_ID باید فقط عدد باشه، مثل 123456789.")
    return Config(
        token=token,
        owner_id=int(owner) if owner else None,
        api_url=os.environ.get("BOT_API_URL", "").strip() or None,
        data_dir=Path(os.environ.get("DATA_DIR", "").strip() or "data"),
    )
