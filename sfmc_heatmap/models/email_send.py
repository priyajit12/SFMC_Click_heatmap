"""EmailSend model representing a single SFMC email send job."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class EmailSend:
    """Represents one sent email job in SFMC.

    ``job_id`` is the SFMC Send ID (also referred to as JobID in tracking data).
    ``email_id`` is the ID of the underlying Email object.
    ``html_body`` is lazily populated only when a heatmap is requested.
    """

    job_id: str
    email_id: str
    email_name: str
    subject: str

    send_date: Optional[datetime] = None
    sent_count: int = 0
    delivered_count: int = 0
    open_count: int = 0
    unique_opens: int = 0
    unique_clicks: int = 0
    from_name: str = ""
    from_address: str = ""
    status: str = ""
    html_body: Optional[str] = None
    preview_url: str = ""

    # ------------------------------------------------------------------
    # Computed properties
    # ------------------------------------------------------------------

    @property
    def open_rate(self) -> float:
        if not self.delivered_count:
            return 0.0
        return round(self.unique_opens / self.delivered_count * 100, 2)

    @property
    def click_rate(self) -> float:
        if not self.delivered_count:
            return 0.0
        return round(self.unique_clicks / self.delivered_count * 100, 2)

    @property
    def send_date_display(self) -> str:
        if not self.send_date:
            return "—"
        return self.send_date.strftime("%d %b %Y %H:%M UTC")

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "email_id": self.email_id,
            "email_name": self.email_name,
            "subject": self.subject,
            "send_date": self.send_date_display,
            "sent_count": self.sent_count,
            "delivered_count": self.delivered_count,
            "open_count": self.open_count,
            "unique_opens": self.unique_opens,
            "unique_clicks": self.unique_clicks,
            "open_rate": self.open_rate,
            "click_rate": self.click_rate,
            "from_name": self.from_name,
            "from_address": self.from_address,
            "status": self.status,
        }
