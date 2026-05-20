"""ClickEvent model — one URL click from one subscriber."""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class ClickEvent:
    """Represents a single URL click event tracked by SFMC."""

    job_id: str
    subscriber_key: str
    url: str

    subscriber_id: str = ""
    alias: str = ""
    link_name: str = ""
    event_date: Optional[datetime] = None
    is_unique: bool = False
    batch_id: str = ""

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "subscriber_key": self.subscriber_key,
            "url": self.url,
            "alias": self.alias,
            "link_name": self.link_name,
            "event_date": self.event_date.isoformat() if self.event_date else None,
            "is_unique": self.is_unique,
        }
