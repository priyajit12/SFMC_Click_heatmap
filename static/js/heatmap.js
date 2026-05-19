/**
 * heatmap.js — client-side helpers for the heatmap view.
 *
 * Responsibilities:
 *   - Highlight the matching row in the URL table when a link in the
 *     iframe heatmap is hovered (cross-frame communication via postMessage).
 *   - Sort the URL stats table by clicking column headers.
 */

(function () {
  "use strict";

  // ── Table sorting ────────────────────────────────────────────────────────────

  /**
   * Make all <th> elements in a table sortable on click.
   * @param {HTMLTableElement} table
   */
  function makeSortable(table) {
    if (!table) return;
    const headers = table.querySelectorAll("thead th");
    headers.forEach(function (th, colIdx) {
      th.style.cursor = "pointer";
      th.title = "Click to sort";
      let ascending = true;

      th.addEventListener("click", function () {
        const tbody = table.querySelector("tbody");
        const rows = Array.from(tbody.querySelectorAll("tr"));

        rows.sort(function (a, b) {
          const aText = (a.cells[colIdx] ? a.cells[colIdx].textContent : "").trim();
          const bText = (b.cells[colIdx] ? b.cells[colIdx].textContent : "").trim();

          // Numeric sort when possible
          const aNum = parseFloat(aText.replace(/[,%]/g, ""));
          const bNum = parseFloat(bText.replace(/[,%]/g, ""));
          if (!isNaN(aNum) && !isNaN(bNum)) {
            return ascending ? aNum - bNum : bNum - aNum;
          }
          return ascending
            ? aText.localeCompare(bText)
            : bText.localeCompare(aText);
        });

        rows.forEach(function (row) { tbody.appendChild(row); });

        // Reset indicators
        headers.forEach(function (h) { h.dataset.sort = ""; });
        th.dataset.sort = ascending ? "asc" : "desc";
        ascending = !ascending;
      });
    });
  }

  // ── Init on DOMContentLoaded ─────────────────────────────────────────────────

  document.addEventListener("DOMContentLoaded", function () {
    makeSortable(document.getElementById("urlTable"));
    makeSortable(document.getElementById("emailTable"));
  });
})();
