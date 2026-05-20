"""URLStats model — aggregated click statistics for a single URL."""

from dataclasses import dataclass
from enum import Enum


class HeatLevel(str, Enum):
    """Visual heat intensity for a URL based on its click share."""

    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    VERY_HIGH = "very_high"

    @classmethod
    def from_ratio(cls, ratio: float) -> "HeatLevel":
        """Convert a 0–1 ratio (clicks / max_clicks) to a heat level."""
        if ratio == 0:
            return cls.NONE
        if ratio < 0.20:
            return cls.LOW
        if ratio < 0.50:
            return cls.MEDIUM
        if ratio < 0.80:
            return cls.HIGH
        return cls.VERY_HIGH

    @property
    def hex_color(self) -> str:
        return {
            HeatLevel.NONE: "#9E9E9E",
            HeatLevel.LOW: "#4CAF50",
            HeatLevel.MEDIUM: "#FFC107",
            HeatLevel.HIGH: "#FF5722",
            HeatLevel.VERY_HIGH: "#B71C1C",
        }[self]

    @property
    def background_rgba(self) -> str:
        """Semi-transparent background colour for heatmap overlays."""
        return {
            HeatLevel.NONE: "rgba(158,158,158,0.15)",
            HeatLevel.LOW: "rgba(76,175,80,0.25)",
            HeatLevel.MEDIUM: "rgba(255,193,7,0.35)",
            HeatLevel.HIGH: "rgba(255,87,34,0.45)",
            HeatLevel.VERY_HIGH: "rgba(183,28,28,0.55)",
        }[self]

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").title()


@dataclass
class URLStats:
    """Aggregated click statistics for a single URL within an email send."""

    url: str
    alias: str
    total_clicks: int
    unique_clicks: int
    click_share_pct: float   # % of all clicks this URL received
    ctor_pct: float          # click-to-open rate (unique_clicks / total_sent * 100)
    heat_level: HeatLevel
    link_text: str = ""      # CTA text from email HTML or _Click.LinkName

    @property
    def display_url(self) -> str:
        """Truncated URL for display in tables."""
        if len(self.url) > 70:
            return self.url[:67] + "..."
        return self.url

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "alias": self.alias,
            "link_text": self.link_text,
            "total_clicks": self.total_clicks,
            "unique_clicks": self.unique_clicks,
            "click_share_pct": self.click_share_pct,
            "ctor_pct": self.ctor_pct,
            "heat_level": self.heat_level.value,
            "heat_color": self.heat_level.hex_color,
            "heat_label": self.heat_level.label,
        }
