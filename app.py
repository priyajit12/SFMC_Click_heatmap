"""Flask entry point for the SFMC Email Click Heatmap application."""

import logging
import os
from pathlib import Path
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, send_file, jsonify,
)

from config import Config
from sfmc_heatmap.services import HeatmapService
from sfmc_heatmap.services.heatmap_service import ConfigurationError, JobNotFoundError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.secret_key = Config.SECRET_KEY

# Lazy-initialised service (created on first use after config is confirmed valid)
_service: HeatmapService | None = None


def get_service() -> HeatmapService:
    global _service
    if _service is None:
        _service = HeatmapService(Config)
    return _service


# ------------------------------------------------------------------
# Routes
# ------------------------------------------------------------------

@app.route("/")
def index():
    missing = Config.validate()
    return render_template("index.html", missing_config=missing)


@app.route("/emails")
def email_list():
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    limit = int(request.args.get("limit", 200))

    try:
        service = get_service()
        emails = service.list_emails(
            start_date=start_date or None,
            end_date=end_date or None,
            limit=limit,
        )
        return render_template(
            "email_list.html",
            emails=emails,
            start_date=start_date or "",
            end_date=end_date or "",
            limit=limit,
        )
    except ConfigurationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("index"))
    except Exception as exc:
        logger.exception("Error fetching email list")
        flash(f"Error fetching emails: {exc}", "error")
        return redirect(url_for("index"))


@app.route("/heatmap/<job_id>")
def heatmap_view(job_id: str):
    try:
        service = get_service()
        result = service.generate_heatmap(job_id)
        # Cache result in session (lightweight — only IDs, not the HTML)
        session[f"result_{job_id}"] = {
            "email_name": result.email_send.email_name,
            "subject": result.email_send.subject,
        }
        return render_template(
            "heatmap_view.html",
            result=result,
            job_id=job_id,
            url_stats=[s.to_dict() for s in result.url_stats],
            email_send=result.email_send.to_dict(),
        )
    except JobNotFoundError as exc:
        flash(str(exc), "error")
        return redirect(url_for("email_list"))
    except Exception as exc:
        logger.exception("Error generating heatmap for Job ID %s", job_id)
        flash(f"Error generating heatmap: {exc}", "error")
        return redirect(url_for("email_list"))


@app.route("/heatmap/<job_id>/iframe")
def heatmap_iframe(job_id: str):
    """Return just the heatmap HTML for embedding in an iframe."""
    try:
        service = get_service()
        result = service.generate_heatmap(job_id)
        return result.heatmap_html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as exc:
        return f"<p style='color:red;'>Error: {exc}</p>", 500


@app.route("/export/excel/<job_id>")
def export_excel(job_id: str):
    try:
        service = get_service()
        result = service.generate_heatmap(job_id)
        filepath = service.export_excel(result)
        return send_file(
            filepath,
            as_attachment=True,
            download_name=f"heatmap_{job_id}.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        logger.exception("Excel export failed for Job ID %s", job_id)
        flash(f"Excel export failed: {exc}", "error")
        return redirect(url_for("heatmap_view", job_id=job_id))


@app.route("/export/pdf/<job_id>")
def export_pdf(job_id: str):
    try:
        service = get_service()
        result = service.generate_heatmap(job_id)
        filepath = service.export_pdf(result)
        return send_file(
            filepath,
            as_attachment=True,
            download_name=f"heatmap_{job_id}.pdf",
            mimetype="application/pdf",
        )
    except Exception as exc:
        logger.exception("PDF export failed for Job ID %s", job_id)
        flash(f"PDF export failed: {exc}", "error")
        return redirect(url_for("heatmap_view", job_id=job_id))


@app.route("/api/emails")
def api_emails():
    """JSON endpoint for email list (AJAX use)."""
    try:
        service = get_service()
        emails = service.list_emails(limit=200)
        return jsonify([e.to_dict() for e in emails])
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/heatmap/<job_id>")
def api_heatmap(job_id: str):
    """JSON endpoint for URL stats (AJAX use)."""
    try:
        service = get_service()
        result = service.generate_heatmap(job_id)
        return jsonify({
            "email_send": result.email_send.to_dict(),
            "url_stats": [s.to_dict() for s in result.url_stats],
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ------------------------------------------------------------------
# Error handlers
# ------------------------------------------------------------------

@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", error_code=404, message="Page not found"), 404


@app.errorhandler(500)
def server_error(e):
    return render_template("error.html", error_code=500, message="Internal server error"), 500


if __name__ == "__main__":
    Path(Config.EXPORT_DIR).mkdir(parents=True, exist_ok=True)
    app.run(host="0.0.0.0", port=5000, debug=Config.DEBUG)
