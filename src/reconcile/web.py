"""Local review page for the billing contractor."""
import secrets
from pathlib import Path

from flask import Flask, abort, g, redirect, render_template, request, url_for

from .storage import MonthStore


def create_app(database: Path) -> Flask:
    if not Path(database).exists():
        raise FileNotFoundError(f"{database} does not exist, run the import first")
    app = Flask(__name__)
    form_token = secrets.token_urlsafe(32)

    app.add_template_filter(lambda cents: f"{cents / 100:,.2f}", "money")
    app.add_template_filter(lambda text: text.replace("_", " "), "words")

    def store() -> MonthStore:
        if "store" not in g:
            g.store = MonthStore(database)
        return g.store

    @app.teardown_appcontext
    def close_store(_error) -> None:
        if "store" in g:
            g.pop("store").close()

    @app.before_request
    def check_request() -> None:
        # Other host names could be pointed at this computer by a foreign website.
        if request.host.partition(":")[0] not in ("127.0.0.1", "localhost"):
            abort(400)
        sent = request.form.get("token", "")
        if request.method == "POST" and not secrets.compare_digest(sent.encode(), form_token.encode()):
            abort(403)

    @app.after_request
    def forbid_framing(response):
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.errorhandler(LookupError)
    def not_found(error):
        return str(error), 404

    @app.context_processor
    def shared_values() -> dict:
        return {"token": form_token, "period": store().setting("period")}

    @app.get("/")
    def review():
        links = store().links()
        return render_template(
            "review.html", invoice=store().invoice(),
            accepted=sum(link.status != "suggested" for link in links.values()),
            suggestions={key: link for key, link in links.items() if link.status == "suggested"},
            remittances={r.remit_id: r for r in store().remittances()},
            deposits={d.deposit_id: d for d in store().deposits()},
            exceptions=store().exceptions(), follow_ups=store().follow_ups())

    @app.get("/invoice")
    def invoice():
        return render_template("invoice.html", invoice=store().invoice())

    @app.get("/log")
    def log():
        return render_template("log.html", entries=store().audit_log())

    @app.post("/links/<int:link_id>")
    def decide(link_id: int):
        decision = request.form.get("decision")
        if decision not in ("confirm", "reject"):
            abort(400)
        store().decide(link_id, accept=decision == "confirm")
        return redirect(url_for("review", _anchor="suggestions"))

    @app.post("/exceptions/<side>/<path:record_id>")
    def note(side: str, record_id: str):
        store().add_note(side, record_id, request.form.get("note", "").strip()[:500])
        return redirect(url_for("review", _anchor="exceptions"))

    return app
