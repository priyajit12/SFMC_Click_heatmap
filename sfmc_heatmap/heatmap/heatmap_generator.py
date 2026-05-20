"""HeatmapGenerator — injects click-heat visual overlays into email HTML."""

import logging
import textwrap
from typing import Optional
from urllib.parse import urlparse, parse_qs

from bs4 import BeautifulSoup, Tag

from sfmc_heatmap.models.url_stats import URLStats, HeatLevel

logger = logging.getLogger(__name__)

# CSS injected once into the <head> of the email
_HEATMAP_CSS = textwrap.dedent("""\
    /* ===== SFMC Click Heatmap Overlay ===== */
    .hm-link-wrap {
        position: relative !important;
        display: inline-block !important;
    }
    .hm-badge {
        position: absolute !important;
        top: -10px !important;
        right: -10px !important;
        background: #212121 !important;
        color: #fff !important;
        font-size: 10px !important;
        font-family: Arial, sans-serif !important;
        font-weight: bold !important;
        padding: 2px 5px !important;
        border-radius: 10px !important;
        white-space: nowrap !important;
        z-index: 9999 !important;
        line-height: 14px !important;
        pointer-events: none !important;
        min-width: 20px !important;
        text-align: center !important;
    }
    .hm-tooltip {
        display: none !important;
        position: absolute !important;
        bottom: 100% !important;
        left: 50% !important;
        transform: translateX(-50%) !important;
        background: #333 !important;
        color: #fff !important;
        font-size: 11px !important;
        font-family: Arial, sans-serif !important;
        padding: 6px 10px !important;
        border-radius: 4px !important;
        white-space: nowrap !important;
        z-index: 99999 !important;
        pointer-events: none !important;
        line-height: 1.4 !important;
    }
    .hm-link-wrap:hover .hm-tooltip {
        display: block !important;
    }
    .hm-legend {
        font-family: Arial, sans-serif !important;
        font-size: 12px !important;
        padding: 10px 16px !important;
        background: #fafafa !important;
        border: 1px solid #e0e0e0 !important;
        border-radius: 6px !important;
        margin: 0 0 16px 0 !important;
        display: flex !important;
        flex-wrap: wrap !important;
        gap: 12px !important;
        align-items: center !important;
    }
    .hm-legend-item {
        display: flex !important;
        align-items: center !important;
        gap: 5px !important;
    }
    .hm-legend-dot {
        width: 12px !important;
        height: 12px !important;
        border-radius: 50% !important;
        display: inline-block !important;
    }
""")


class HeatmapGenerator:
    """Injects visual click-heat overlays into email HTML.

    For every ``<a>`` tag in the email that has matching URL stats:
    - Wraps the element in a ``<span>`` with a coloured border/background.
    - Adds a floating badge showing total + unique click counts.
    - Adds an on-hover tooltip with full stats.

    Links with no clicks receive a subtle grey border so they are still
    visible as "cold" areas.
    """

    def __init__(self, email_html: str, url_stats: list[URLStats]) -> None:
        self._html = email_html
        self._stats = url_stats
        # Stats are already keyed by normalised URL (no query string) from TrackingAPI.
        # Index by exact URL and by canonical for any remaining mismatches.
        self._stats_by_url: dict[str, URLStats] = {s.url: s for s in url_stats}
        self._stats_by_base: dict[str, URLStats] = {}
        for s in url_stats:
            base = self._canonical_url(s.url)
            if base not in self._stats_by_base:
                self._stats_by_base[base] = s

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def generate(self) -> str:
        """Return the email HTML with heatmap overlays injected."""
        soup = BeautifulSoup(self._html, "lxml")

        self._inject_css(soup)
        self._annotate_links(soup)
        self._insert_legend(soup)

        return str(soup)

    # ------------------------------------------------------------------
    # Private: DOM manipulation
    # ------------------------------------------------------------------

    def _inject_css(self, soup: BeautifulSoup) -> None:
        head = soup.find("head")
        if not head:
            head = soup.new_tag("head")
            html_tag = soup.find("html")
            if html_tag:
                html_tag.insert(0, head)
            else:
                soup.insert(0, head)

        style_tag = soup.new_tag("style")
        style_tag.string = _HEATMAP_CSS
        head.append(style_tag)  # type: ignore[union-attr]

    def _annotate_links(self, soup: BeautifulSoup) -> None:
        links = soup.find_all("a", href=True)
        if not links:
            logger.warning("No <a> tags found in email HTML")
            return

        annotated = 0
        for a_tag in links:
            href = a_tag.get("href", "").strip()
            if not href or href.startswith("mailto:") or href.startswith("#"):
                continue

            stats = self._resolve_stats(href)

            # Backfill link_text from HTML if not already populated by _Click data view
            if stats and not stats.link_text:
                stats.link_text = self._extract_link_text(a_tag)

            self._wrap_link(soup, a_tag, href, stats)
            annotated += 1

        logger.info("Annotated %d links in email HTML", annotated)

    def _wrap_link(
        self,
        soup: BeautifulSoup,
        a_tag: Tag,
        href: str,
        stats: Optional[URLStats],
    ) -> None:
        """Wrap a link in a positioned span and attach badge + tooltip."""
        heat = stats.heat_level if stats else HeatLevel.NONE
        border_color = heat.hex_color
        bg_color = heat.background_rgba

        # Inject inline styles directly onto the <a> tag (works inside tables)
        existing_style = a_tag.get("style", "")
        a_tag["style"] = (
            f"{existing_style}; "
            f"outline: 2px solid {border_color} !important; "
            f"background-color: {bg_color} !important; "
            f"border-radius: 2px !important; "
            f"position: relative !important; "
            f"display: inline-block !important;"
        )

        # Badge
        badge = soup.new_tag("span")
        badge["class"] = "hm-badge"
        badge["style"] = f"background:{border_color} !important;"
        if stats:
            badge.string = str(stats.total_clicks)
        else:
            badge.string = "0"
        a_tag.append(badge)

        # Tooltip
        tooltip = soup.new_tag("span")
        tooltip["class"] = "hm-tooltip"
        if stats:
            cta_line = f'"{stats.link_text}" · ' if stats.link_text else ""
            tooltip.string = (
                f"{cta_line}Total: {stats.total_clicks} | Unique: {stats.unique_clicks} "
                f"| Share: {stats.click_share_pct}%"
            )
        else:
            tooltip.string = "No clicks recorded"
        a_tag.append(tooltip)

    def _insert_legend(self, soup: BeautifulSoup) -> None:
        """Insert a heatmap legend bar at the top of the <body>."""
        body = soup.find("body")
        if not body:
            return

        legend_html = textwrap.dedent("""\
            <div class="hm-legend">
              <strong style="font-size:13px;">Click Heatmap</strong>
              <div class="hm-legend-item">
                <span class="hm-legend-dot" style="background:#9E9E9E;"></span> No clicks
              </div>
              <div class="hm-legend-item">
                <span class="hm-legend-dot" style="background:#4CAF50;"></span> Low (&lt;20%)
              </div>
              <div class="hm-legend-item">
                <span class="hm-legend-dot" style="background:#FFC107;"></span> Medium (20–50%)
              </div>
              <div class="hm-legend-item">
                <span class="hm-legend-dot" style="background:#FF5722;"></span> High (50–80%)
              </div>
              <div class="hm-legend-item">
                <span class="hm-legend-dot" style="background:#B71C1C;"></span> Very High (&gt;80%)
              </div>
              <span style="color:#666; margin-left:auto;">Hover over a link to see detailed stats</span>
            </div>
        """)

        legend_tag = BeautifulSoup(legend_html, "lxml").find("div")
        body.insert(0, legend_tag)  # type: ignore[union-attr]

    # ------------------------------------------------------------------
    # Private: CTA text extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_link_text(a_tag: Tag) -> str:
        """Extract the human-readable CTA label from an <a> tag.

        Priority:
        1. Visible text content of the link (stripped).
        2. alt attribute of the first <img> inside the link.
        3. title attribute of the <a> tag itself.
        """
        text = a_tag.get_text(separator=" ", strip=True)
        if text:
            # Collapse internal whitespace and cap length
            text = " ".join(text.split())
            return text[:120] if len(text) <= 120 else text[:117] + "..."

        img = a_tag.find("img")
        if img:
            alt = (img.get("alt") or img.get("title") or "").strip()
            if alt:
                return alt

        title = (a_tag.get("title") or "").strip()
        return title

    # ------------------------------------------------------------------
    # Private: URL matching
    # ------------------------------------------------------------------

    def _resolve_stats(self, href: str) -> Optional[URLStats]:
        """Match a link href to its URLStats, trying exact then canonical."""
        if href in self._stats_by_url:
            return self._stats_by_url[href]
        base = self._canonical_url(href)
        return self._stats_by_base.get(base)

    @staticmethod
    def _canonical_url(url: str) -> str:
        """Strip query string + fragment for loose URL matching."""
        try:
            parsed = urlparse(url)
            return parsed._replace(query="", fragment="").geturl()
        except Exception:
            return url
