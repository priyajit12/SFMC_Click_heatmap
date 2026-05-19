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


@app.route("/api/debug/html/<job_id>")
def debug_html(job_id: str):
    """Debug endpoint: run each HTML-retrieval step individually and report results."""
    try:
        service = get_service()
        from sfmc_heatmap.api.email_studio import EmailStudioAPI
        filter_xml = (
            "<Filter xsi:type=\"SimpleFilterPart\">"
            "<Property>ID</Property>"
            "<SimpleOperator>equals</SimpleOperator>"
            f"<Value>{job_id}</Value>"
            "</Filter>"
        )
        props = ["ID", "Email.ID", "EmailName", "Subject", "SendDate",
                 "NumberSent", "NumberDelivered", "UniqueOpens", "UniqueClicks",
                 "FromName", "FromAddress", "Status", "PreviewURL"]
        raw_sends = service._soap.retrieve("Send", props, filter_xml)
        if not raw_sends:
            return jsonify({"error": f"No Send found for Job ID {job_id}"}), 404

        raw = raw_sends[0]
        email_node = raw.get("Email") or {}
        email_id = (email_node.get("ID") if isinstance(email_node, dict) else None) or ""
        preview_url = raw.get("PreviewURL") or ""

        report = {
            "job_id": job_id,
            "email_id": email_id,
            "email_name": raw.get("EmailName", ""),
            "preview_url": preview_url or "(empty)",
            "steps": {},
        }

        # Step 1: SOAP Email HTMLBody
        step1 = {"method": "SOAP Email.HTMLBody (QueryAllAccounts=true)"}
        try:
            f = (
                "<Filter xsi:type=\"SimpleFilterPart\">"
                "<Property>ID</Property>"
                "<SimpleOperator>equals</SimpleOperator>"
                f"<Value>{email_id}</Value>"
                "</Filter>"
            )
            results = service._soap.retrieve("Email", ["ID", "Name", "HTMLBody"], f, query_all_accounts=True)
            if results:
                html = results[0].get("HTMLBody")
                step1["status"] = "found" if html else "found_but_empty"
                step1["html_length"] = len(html) if html else 0
            else:
                step1["status"] = "not_found"
        except Exception as e:
            step1["status"] = "error"
            step1["error"] = str(e)
        report["steps"]["1_soap_htmlbody"] = step1

        # Step 2: CB REST direct by ID
        step2 = {"method": f"REST /asset/v1/content/assets/{email_id}"}
        try:
            data = service._rest.get(f"asset/v1/content/assets/{email_id}")
            asset_type = data.get("assetType", {}).get("name", "unknown")
            html = EmailStudioAPI._extract_html_from_cb_asset(data)
            step2["status"] = "found" if html else "found_but_no_html"
            step2["asset_type"] = asset_type
            step2["html_length"] = len(html) if html else 0
            step2["available_keys"] = list(data.get("views", {}).get("html", {}).keys())
        except Exception as e:
            step2["status"] = "error"
            step2["error"] = str(e)
        report["steps"]["2_cb_direct"] = step2

        # Step 3: CB REST legacyId filter
        step3 = {"method": f"REST legacyData.legacyId eq {email_id}"}
        try:
            data = service._rest.get(
                "asset/v1/content/assets",
                params={"$filter": f"legacyData.legacyId eq {email_id}", "$pageSize": 1},
            )
            items = data.get("items", [])
            if items:
                asset_type = items[0].get("assetType", {}).get("name", "unknown")
                html = EmailStudioAPI._extract_html_from_cb_asset(items[0])
                step3["status"] = "found" if html else "found_but_no_html"
                step3["asset_type"] = asset_type
                step3["html_length"] = len(html) if html else 0
                step3["available_keys"] = list(items[0].get("views", {}).get("html", {}).keys())
            else:
                step3["status"] = "not_found"
                step3["total_items"] = data.get("count", 0)
        except Exception as e:
            step3["status"] = "error"
            step3["error"] = str(e)
        report["steps"]["3_cb_legacyid"] = step3

        # Step 4: PreviewURL fetch
        step4 = {"method": f"HTTP GET PreviewURL: {preview_url or '(empty)'}"}
        if preview_url:
            try:
                from sfmc_heatmap.utils.http import make_session
                resp = make_session().get(preview_url, timeout=30)
                step4["status"] = "found" if (resp.ok and resp.text) else "failed"
                step4["http_status"] = resp.status_code
                step4["html_length"] = len(resp.text) if resp.ok else 0
            except Exception as e:
                step4["status"] = "error"
                step4["error"] = str(e)
        else:
            step4["status"] = "skipped_no_url"
        report["steps"]["4_preview_url"] = step4

        return jsonify(report)
    except Exception as exc:
        logger.exception("Debug HTML check failed for Job ID %s", job_id)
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
