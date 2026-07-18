from __future__ import annotations

import csv
import io
import os
from datetime import datetime
from decimal import Decimal
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import UniqueConstraint, func
from werkzeug.security import check_password_hash, generate_password_hash

ROOT = Path(__file__).resolve().parent
DIVISIONS = ["Wire Harnesses", "Hydraulics", "OEM Fabrications", "Inter-Company Fabrications"]
ROLES = ["Administrator", "Manager", "Estimator", "Viewer"]

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-only-change-me")
database_url = os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'instance' / 'swprime.db'}")
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://") and "+psycopg" not in database_url:
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "warning"


def money(value):
    return f"${float(value or 0):,.2f}"

app.jinja_env.filters["money"] = money


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class User(UserMixin, TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    display_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160))
    role = db.Column(db.String(40), default="Estimator", nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)

    @property
    def is_active(self):
        return self.active

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Customer(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False)
    name = db.Column(db.String(160), nullable=False)
    division = db.Column(db.String(80), nullable=False)
    contact = db.Column(db.String(120))
    email = db.Column(db.String(160))
    default_margin = db.Column(db.Float, default=0.25, nullable=False)
    default_burden = db.Column(db.Float, default=0.08, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Part(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    part_number = db.Column(db.String(80), unique=True, nullable=False)
    description = db.Column(db.String(240), nullable=False)
    part_type = db.Column(db.String(60), default="Manufactured Part", nullable=False)
    division = db.Column(db.String(80), nullable=False)
    uom = db.Column(db.String(20), default="EA", nullable=False)
    revision = db.Column(db.String(20), default="A", nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Material(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(80), unique=True, nullable=False)
    description = db.Column(db.String(240), nullable=False)
    division = db.Column(db.String(80), nullable=False)
    uom = db.Column(db.String(20), nullable=False)
    unit_cost = db.Column(db.Float, default=0, nullable=False)
    vendor = db.Column(db.String(160))
    active = db.Column(db.Boolean, default=True, nullable=False)


class PurchasedItem(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(80), unique=True, nullable=False)
    description = db.Column(db.String(240), nullable=False)
    division = db.Column(db.String(80), nullable=False)
    uom = db.Column(db.String(20), nullable=False)
    unit_cost = db.Column(db.Float, default=0, nullable=False)
    vendor = db.Column(db.String(160))
    active = db.Column(db.Boolean, default=True, nullable=False)


class Process(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(80), unique=True, nullable=False)
    name = db.Column(db.String(160), nullable=False)
    division = db.Column(db.String(80), nullable=False)
    work_center = db.Column(db.String(100))
    hourly_rate = db.Column(db.Float, default=0, nullable=False)
    default_setup = db.Column(db.Float, default=0, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Quote(TimestampMixin, db.Model):
    __table_args__ = (UniqueConstraint("quote_number", "revision", name="uq_quote_revision"),)
    id = db.Column(db.Integer, primary_key=True)
    quote_number = db.Column(db.String(40), nullable=False, index=True)
    revision = db.Column(db.String(20), default="A", nullable=False)
    status = db.Column(db.String(30), default="Draft", nullable=False)
    division = db.Column(db.String(80), nullable=False)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"), nullable=False)
    selling_part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False)
    customer_part = db.Column(db.String(100))
    description = db.Column(db.String(300))
    lead_weeks = db.Column(db.Float, default=0)
    eau = db.Column(db.Float, default=0)
    margin = db.Column(db.Float, default=0.25, nullable=False)
    burden = db.Column(db.Float, default=0.08, nullable=False)
    estimator = db.Column(db.String(120))
    revision_notes = db.Column(db.Text)
    valid_days = db.Column(db.Integer, default=30)
    customer = db.relationship("Customer")
    selling_part = db.relationship("Part")


class BomItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quote_id = db.Column(db.Integer, db.ForeignKey("quote.id", ondelete="CASCADE"), nullable=False)
    parent_part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False)
    component_part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False)
    qty = db.Column(db.Float, default=1, nullable=False)
    total_qty = db.Column(db.Float, default=1, nullable=False)
    scrap = db.Column(db.Float, default=0, nullable=False)
    notes = db.Column(db.String(300))
    parent_part = db.relationship("Part", foreign_keys=[parent_part_id])
    component_part = db.relationship("Part", foreign_keys=[component_part_id])


class QuoteMaterial(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quote_id = db.Column(db.Integer, db.ForeignKey("quote.id", ondelete="CASCADE"), nullable=False)
    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False)
    material_id = db.Column(db.Integer, db.ForeignKey("material.id"), nullable=False)
    qty = db.Column(db.Float, default=1, nullable=False)
    scrap = db.Column(db.Float, default=0, nullable=False)
    unit_cost = db.Column(db.Float, default=0, nullable=False)
    burden = db.Column(db.Float, default=0, nullable=False)
    total_qty = db.Column(db.Float, default=1, nullable=False)
    notes = db.Column(db.String(300))
    part = db.relationship("Part")
    material = db.relationship("Material")


class QuotePurchased(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quote_id = db.Column(db.Integer, db.ForeignKey("quote.id", ondelete="CASCADE"), nullable=False)
    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False)
    purchased_item_id = db.Column(db.Integer, db.ForeignKey("purchased_item.id"), nullable=False)
    qty = db.Column(db.Float, default=1, nullable=False)
    scrap = db.Column(db.Float, default=0, nullable=False)
    unit_cost = db.Column(db.Float, default=0, nullable=False)
    burden = db.Column(db.Float, default=0, nullable=False)
    total_qty = db.Column(db.Float, default=1, nullable=False)
    notes = db.Column(db.String(300))
    part = db.relationship("Part")
    purchased_item = db.relationship("PurchasedItem")


class QuoteLabor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quote_id = db.Column(db.Integer, db.ForeignKey("quote.id", ondelete="CASCADE"), nullable=False)
    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False)
    sequence = db.Column(db.Integer, default=10, nullable=False)
    process_id = db.Column(db.Integer, db.ForeignKey("process.id"), nullable=False)
    hourly_rate = db.Column(db.Float, default=0, nullable=False)
    run_hours = db.Column(db.Float, default=0, nullable=False)
    setup_hours = db.Column(db.Float, default=0, nullable=False)
    total_qty = db.Column(db.Float, default=1, nullable=False)
    notes = db.Column(db.String(300))
    part = db.relationship("Part")
    process = db.relationship("Process")


class LotSize(db.Model):
    __table_args__ = (UniqueConstraint("quote_id", "lot_size", name="uq_quote_lot"),)
    id = db.Column(db.Integer, primary_key=True)
    quote_id = db.Column(db.Integer, db.ForeignKey("quote.id", ondelete="CASCADE"), nullable=False)
    lot_size = db.Column(db.Float, nullable=False)
    margin = db.Column(db.Float, default=0.25, nullable=False)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    user_name = db.Column(db.String(120), nullable=False)
    action = db.Column(db.String(100), nullable=False)
    entity_type = db.Column(db.String(80), nullable=False)
    entity_id = db.Column(db.Integer)
    details = db.Column(db.String(400))


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def role_required(*roles):
    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorator


def num(name, default=0.0):
    try:
        return float(request.form.get(name, default) or default)
    except (TypeError, ValueError):
        return float(default)


def audit(action, entity_type, entity_id=None, details=None):
    db.session.add(AuditLog(user_name=current_user.display_name, action=action, entity_type=entity_type, entity_id=entity_id, details=details))


def quote_rollup(quote):
    materials = QuoteMaterial.query.filter_by(quote_id=quote.id).all()
    purchased = QuotePurchased.query.filter_by(quote_id=quote.id).all()
    labor = QuoteLabor.query.filter_by(quote_id=quote.id).order_by(QuoteLabor.part_id, QuoteLabor.sequence).all()
    bom = BomItem.query.filter_by(quote_id=quote.id).all()
    lots = LotSize.query.filter_by(quote_id=quote.id).order_by(LotSize.lot_size).all()
    material_cost = sum(x.qty * (1 + x.scrap) * x.unit_cost * (1 + x.burden) * x.total_qty for x in materials)
    purchased_cost = sum(x.qty * (1 + x.scrap) * x.unit_cost * (1 + x.burden) * x.total_qty for x in purchased)
    run_cost = sum(x.hourly_rate * x.run_hours * x.total_qty for x in labor)
    setup_cost = sum(x.hourly_rate * x.setup_hours * x.total_qty for x in labor)
    pricing = []
    for lot in lots:
        setup_unit = setup_cost / lot.lot_size if lot.lot_size else 0
        unit_cost = material_cost + purchased_cost + run_cost + setup_unit
        sell_unit = unit_cost / (1 - lot.margin) if lot.margin < 1 else 0
        pricing.append({"id": lot.id, "lot_size": lot.lot_size, "margin": lot.margin, "setup_unit": setup_unit, "unit_cost": unit_cost, "sell_unit": sell_unit, "extended": sell_unit * lot.lot_size})
    return {"bom": bom, "materials": materials, "purchased": purchased, "labor": labor, "lots": pricing, "costs": {"material": material_cost, "purchased": purchased_cost, "run": run_cost, "setup": setup_cost, "total_before_setup": material_cost + purchased_cost + run_cost}}


def seed_data():
    if User.query.count():
        return
    admin = User(username="admin", display_name="Stephan Williams", email="", role="Administrator")
    admin.set_password(os.getenv("ADMIN_PASSWORD", "prime123"))
    db.session.add(admin)
    customers = [
        Customer(code="CUST-001", name="Sample Harness Customer", division="Wire Harnesses", contact="Jane Buyer", email="jane@example.com", default_margin=.25, default_burden=.08),
        Customer(code="CUST-002", name="Sample Hydraulic OEM", division="Hydraulics", contact="John Buyer", email="john@example.com", default_margin=.28, default_burden=.08),
        Customer(code="CUST-003", name="Sample OEM Customer", division="OEM Fabrications", contact="Sam Buyer", email="sam@example.com", default_margin=.25, default_burden=.08),
        Customer(code="CUST-004", name="Sample Intercompany Plant", division="Inter-Company Fabrications", contact="Plant Buyer", email="plant@example.com", default_margin=.15, default_burden=.06),
    ]
    db.session.add_all(customers)
    parts = [
        Part(part_number="HF-1000", description="Sample Selling Fabrication", part_type="Selling Part", division="OEM Fabrications"),
        Part(part_number="HF-WELD-10", description="Welded Frame", part_type="Subassembly", division="OEM Fabrications"),
        Part(part_number="HF-BRKT-20", description="Machined Bracket", part_type="Manufactured Part", division="OEM Fabrications"),
        Part(part_number="HYD-1000", description="Sample Hydraulic Cylinder", part_type="Selling Part", division="Hydraulics"),
        Part(part_number="WH-1000", description="Sample Wire Harness", part_type="Selling Part", division="Wire Harnesses"),
        Part(part_number="IC-1000", description="Sample Intercompany Fabrication", part_type="Selling Part", division="Inter-Company Fabrications"),
    ]
    db.session.add_all(parts)
    db.session.add_all([
        Material(code="RM-A36-PL", description="A36 Plate", division="OEM Fabrications", uom="LB", unit_cost=.72, vendor="Steel Supplier"),
        Material(code="RM-DOM-TUBE", description="DOM Tube", division="Hydraulics", uom="FT", unit_cost=18.5, vendor="Tube Supplier"),
        Material(code="RM-COPPER", description="Copper Wire", division="Wire Harnesses", uom="FT", unit_cost=.21, vendor="Wire Supplier"),
    ])
    db.session.add_all([
        PurchasedItem(code="PUR-SEAL", description="Cylinder Seal Kit", division="Hydraulics", uom="EA", unit_cost=42.5, vendor="Seal Supplier"),
        PurchasedItem(code="PUR-CONN", description="Electrical Connector", division="Wire Harnesses", uom="EA", unit_cost=3.25, vendor="Electrical Supplier"),
        PurchasedItem(code="PUR-BOLT", description="Hardware Kit", division="OEM Fabrications", uom="EA", unit_cost=8.9, vendor="Hardware Supplier"),
    ])
    db.session.add_all([
        Process(code="OEM-LASER", name="Laser Cutting", division="OEM Fabrications", work_center="Laser", hourly_rate=125, default_setup=.5),
        Process(code="OEM-WELD", name="Welding", division="OEM Fabrications", work_center="Weld", hourly_rate=78, default_setup=1),
        Process(code="OEM-MACH", name="Machining", division="OEM Fabrications", work_center="Machine", hourly_rate=110, default_setup=.75),
        Process(code="HYD-ASSY", name="Cylinder Assembly", division="Hydraulics", work_center="Assembly", hourly_rate=68, default_setup=.4),
        Process(code="WH-CRIMP", name="Crimp / Terminate", division="Wire Harnesses", work_center="Crimp", hourly_rate=58, default_setup=.25),
    ])
    db.session.commit()
    customer = Customer.query.filter_by(code="CUST-003").first()
    selling = Part.query.filter_by(part_number="HF-1000").first()
    q = Quote(quote_number="Q-0001", revision="A", status="Draft", division="OEM Fabrications", customer_id=customer.id, selling_part_id=selling.id, description="Sample selling fabrication", lead_weeks=6, eau=250, margin=.25, burden=.08, estimator="Stephan Williams", revision_notes="Initial quote")
    db.session.add(q); db.session.flush()
    for lot in (1, 10, 25, 50, 100):
        db.session.add(LotSize(quote_id=q.id, lot_size=lot, margin=.25))
    bracket = Part.query.filter_by(part_number="HF-BRKT-20").first()
    frame = Part.query.filter_by(part_number="HF-WELD-10").first()
    mat = Material.query.filter_by(code="RM-A36-PL").first()
    pur = PurchasedItem.query.filter_by(code="PUR-BOLT").first()
    laser = Process.query.filter_by(code="OEM-LASER").first()
    weld = Process.query.filter_by(code="OEM-WELD").first()
    db.session.add_all([
        BomItem(quote_id=q.id, parent_part_id=selling.id, component_part_id=frame.id, qty=2, total_qty=2, notes="Nested assembly"),
        BomItem(quote_id=q.id, parent_part_id=selling.id, component_part_id=bracket.id, qty=4, total_qty=4, notes="Piece part"),
        QuoteMaterial(quote_id=q.id, part_id=selling.id, material_id=mat.id, qty=100, scrap=.05, unit_cost=mat.unit_cost, burden=q.burden, total_qty=1),
        QuotePurchased(quote_id=q.id, part_id=selling.id, purchased_item_id=pur.id, qty=1, unit_cost=pur.unit_cost, burden=q.burden, total_qty=1),
        QuoteLabor(quote_id=q.id, part_id=selling.id, sequence=10, process_id=laser.id, hourly_rate=laser.hourly_rate, run_hours=.2, setup_hours=.5, total_qty=1),
        QuoteLabor(quote_id=q.id, part_id=selling.id, sequence=20, process_id=weld.id, hourly_rate=weld.hourly_rate, run_hours=1.5, setup_hours=1, total_qty=1),
    ])
    db.session.commit()


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        user = User.query.filter(func.lower(User.username) == request.form.get("username", "").strip().lower()).first()
        if user and user.check_password(request.form.get("password", "")) and user.active:
            login_user(user, remember=bool(request.form.get("remember")))
            return redirect(request.args.get("next") or url_for("dashboard"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    division = request.args.get("division", "All")
    status = request.args.get("status", "All")
    search = request.args.get("q", "").strip()
    query = Quote.query.join(Customer).join(Part, Quote.selling_part_id == Part.id)
    if division != "All": query = query.filter(Quote.division == division)
    if status != "All": query = query.filter(Quote.status == status)
    if search:
        token = f"%{search}%"
        query = query.filter(db.or_(Quote.quote_number.ilike(token), Customer.name.ilike(token), Part.part_number.ilike(token), Quote.description.ilike(token)))
    quotes = query.order_by(Quote.updated_at.desc()).all()
    stats = {
        "quotes": Quote.query.count(),
        "draft": Quote.query.filter_by(status="Draft").count(),
        "submitted": Quote.query.filter_by(status="Submitted").count(),
        "customers": Customer.query.filter_by(active=True).count(),
    }
    return render_template("dashboard.html", quotes=quotes, divisions=DIVISIONS, division=division, status=status, search=search, stats=stats)


@app.route("/quotes/new", methods=["GET", "POST"])
@role_required("Administrator", "Manager", "Estimator")
def new_quote():
    if request.method == "POST":
        next_no = (db.session.query(func.max(Quote.id)).scalar() or 0) + 1
        q = Quote(
            quote_number=request.form.get("quote_number") or f"Q-{next_no:05d}", revision=request.form.get("revision", "A").upper(),
            status="Draft", division=request.form["division"], customer_id=int(request.form["customer_id"]), selling_part_id=int(request.form["selling_part_id"]),
            customer_part=request.form.get("customer_part"), description=request.form.get("description"), lead_weeks=num("lead_weeks"), eau=num("eau"),
            margin=num("margin", 25)/100, burden=num("burden", 8)/100, estimator=current_user.display_name, revision_notes=request.form.get("revision_notes"), valid_days=int(num("valid_days", 30)),
        )
        db.session.add(q); db.session.flush()
        for lot in (1, 10, 25, 50, 100): db.session.add(LotSize(quote_id=q.id, lot_size=lot, margin=q.margin))
        audit("Created", "Quote", q.id, f"{q.quote_number} Rev {q.revision}")
        db.session.commit()
        flash("Quote created.", "success")
        return redirect(url_for("quote_detail", quote_id=q.id))
    return render_template("new_quote.html", customers=Customer.query.filter_by(active=True).order_by(Customer.name).all(), parts=Part.query.filter_by(active=True).order_by(Part.part_number).all(), divisions=DIVISIONS)


@app.route("/quotes/<int:quote_id>")
@login_required
def quote_detail(quote_id):
    q = db.get_or_404(Quote, quote_id)
    return render_template("quote.html", q=q, rollup=quote_rollup(q), parts=Part.query.filter_by(active=True).order_by(Part.part_number).all(), materials=Material.query.filter_by(active=True).order_by(Material.code).all(), purchased=PurchasedItem.query.filter_by(active=True).order_by(PurchasedItem.code).all(), processes=Process.query.filter_by(active=True).order_by(Process.code).all())


@app.post("/quotes/<int:quote_id>/status")
@role_required("Administrator", "Manager", "Estimator")
def quote_status(quote_id):
    q = db.get_or_404(Quote, quote_id)
    q.status = request.form["status"]
    audit("Status changed", "Quote", q.id, q.status)
    db.session.commit(); flash("Quote status updated.", "success")
    return redirect(url_for("quote_detail", quote_id=q.id))


@app.post("/quotes/<int:quote_id>/add/<kind>")
@role_required("Administrator", "Manager", "Estimator")
def add_quote_item(quote_id, kind):
    q = db.get_or_404(Quote, quote_id)
    part_id = int(request.form.get("part_id", q.selling_part_id))
    total_qty = num("total_qty", 1)
    if kind == "bom":
        db.session.add(BomItem(quote_id=q.id, parent_part_id=part_id, component_part_id=int(request.form["item_id"]), qty=num("qty", 1), total_qty=total_qty, scrap=num("scrap")/100, notes=request.form.get("notes")))
    elif kind == "material":
        item = db.get_or_404(Material, int(request.form["item_id"]))
        db.session.add(QuoteMaterial(quote_id=q.id, part_id=part_id, material_id=item.id, qty=num("qty",1), total_qty=total_qty, scrap=num("scrap")/100, unit_cost=item.unit_cost, burden=q.burden, notes=request.form.get("notes")))
    elif kind == "purchased":
        item = db.get_or_404(PurchasedItem, int(request.form["item_id"]))
        db.session.add(QuotePurchased(quote_id=q.id, part_id=part_id, purchased_item_id=item.id, qty=num("qty",1), total_qty=total_qty, scrap=num("scrap")/100, unit_cost=item.unit_cost, burden=q.burden, notes=request.form.get("notes")))
    elif kind == "labor":
        proc = db.get_or_404(Process, int(request.form["item_id"]))
        db.session.add(QuoteLabor(quote_id=q.id, part_id=part_id, sequence=int(num("sequence", 10)), process_id=proc.id, hourly_rate=proc.hourly_rate, run_hours=num("run_hours"), setup_hours=num("setup_hours", proc.default_setup), total_qty=total_qty, notes=request.form.get("notes")))
    else: abort(404)
    audit("Added item", "Quote", q.id, kind)
    db.session.commit(); flash(f"{kind.title()} item added.", "success")
    return redirect(url_for("quote_detail", quote_id=q.id))


@app.post("/quotes/<int:quote_id>/delete/<kind>/<int:item_id>")
@role_required("Administrator", "Manager", "Estimator")
def delete_quote_item(quote_id, kind, item_id):
    models = {"bom": BomItem, "material": QuoteMaterial, "purchased": QuotePurchased, "labor": QuoteLabor, "lot": LotSize}
    model = models.get(kind)
    if not model: abort(404)
    item = db.session.get(model, item_id)
    if not item or item.quote_id != quote_id: abort(404)
    db.session.delete(item); audit("Deleted item", "Quote", quote_id, kind); db.session.commit()
    flash("Item removed.", "success")
    return redirect(url_for("quote_detail", quote_id=quote_id))


@app.post("/quotes/<int:quote_id>/lots")
@role_required("Administrator", "Manager", "Estimator")
def add_lot(quote_id):
    q = db.get_or_404(Quote, quote_id)
    lot = LotSize(quote_id=q.id, lot_size=num("lot_size"), margin=num("margin", q.margin*100)/100)
    db.session.add(lot)
    try: db.session.commit(); flash("Lot size added.", "success")
    except Exception: db.session.rollback(); flash("That lot size already exists.", "warning")
    return redirect(url_for("quote_detail", quote_id=q.id))


@app.post("/quotes/<int:quote_id>/revision")
@role_required("Administrator", "Manager", "Estimator")
def create_revision(quote_id):
    old = db.get_or_404(Quote, quote_id)
    new = Quote(quote_number=old.quote_number, revision=request.form["revision"].upper(), status="Draft", division=old.division, customer_id=old.customer_id, selling_part_id=old.selling_part_id, customer_part=old.customer_part, description=old.description, lead_weeks=old.lead_weeks, eau=old.eau, margin=old.margin, burden=old.burden, estimator=current_user.display_name, revision_notes=request.form.get("notes"), valid_days=old.valid_days)
    db.session.add(new); db.session.flush()
    for x in BomItem.query.filter_by(quote_id=old.id): db.session.add(BomItem(quote_id=new.id,parent_part_id=x.parent_part_id,component_part_id=x.component_part_id,qty=x.qty,total_qty=x.total_qty,scrap=x.scrap,notes=x.notes))
    for x in QuoteMaterial.query.filter_by(quote_id=old.id): db.session.add(QuoteMaterial(quote_id=new.id,part_id=x.part_id,material_id=x.material_id,qty=x.qty,scrap=x.scrap,unit_cost=x.unit_cost,burden=x.burden,total_qty=x.total_qty,notes=x.notes))
    for x in QuotePurchased.query.filter_by(quote_id=old.id): db.session.add(QuotePurchased(quote_id=new.id,part_id=x.part_id,purchased_item_id=x.purchased_item_id,qty=x.qty,scrap=x.scrap,unit_cost=x.unit_cost,burden=x.burden,total_qty=x.total_qty,notes=x.notes))
    for x in QuoteLabor.query.filter_by(quote_id=old.id): db.session.add(QuoteLabor(quote_id=new.id,part_id=x.part_id,sequence=x.sequence,process_id=x.process_id,hourly_rate=x.hourly_rate,run_hours=x.run_hours,setup_hours=x.setup_hours,total_qty=x.total_qty,notes=x.notes))
    for x in LotSize.query.filter_by(quote_id=old.id): db.session.add(LotSize(quote_id=new.id,lot_size=x.lot_size,margin=x.margin))
    audit("Created revision", "Quote", new.id, f"From {old.revision} to {new.revision}")
    db.session.commit(); flash("New revision created.", "success")
    return redirect(url_for("quote_detail", quote_id=new.id))


@app.route("/quotes/<int:quote_id>/pdf")
@login_required
def quote_pdf(quote_id):
    q = db.get_or_404(Quote, quote_id); rollup = quote_rollup(q)
    buf = io.BytesIO(); doc = SimpleDocTemplate(buf, pagesize=letter, rightMargin=.55*inch, leftMargin=.55*inch, topMargin=.55*inch, bottomMargin=.55*inch)
    styles = getSampleStyleSheet(); story = [Paragraph("SW Prime — Commercial Quotation", styles["Title"]), Spacer(1, 10)]
    info = [["Quote", f"{q.quote_number} Rev {q.revision}", "Status", q.status], ["Customer", q.customer.name, "Division", q.division], ["Part", q.selling_part.part_number, "Lead Time", f"{q.lead_weeks:g} weeks"], ["Description", q.description or "", "Estimator", q.estimator or ""]]
    t = Table(info, colWidths=[.8*inch, 2.4*inch, .8*inch, 2.4*inch]); t.setStyle(TableStyle([("GRID",(0,0),(-1,-1),.25,colors.grey),("BACKGROUND",(0,0),(0,-1),colors.HexColor("#e8edf3")),("BACKGROUND",(2,0),(2,-1),colors.HexColor("#e8edf3")),("VALIGN",(0,0),(-1,-1),"TOP"),("FONTNAME",(0,0),(-1,-1),"Helvetica"),("FONTSIZE",(0,0),(-1,-1),9)])); story += [t, Spacer(1,14), Paragraph("Lot Pricing", styles["Heading2"])]
    data = [["Lot", "Margin", "Unit Cost", "Unit Price", "Extended"]] + [[f"{x['lot_size']:g}", f"{x['margin']:.1%}", money(x['unit_cost']), money(x['sell_unit']), money(x['extended'])] for x in rollup["lots"]]
    p = Table(data, repeatRows=1, colWidths=[.8*inch,1*inch,1.2*inch,1.2*inch,1.4*inch]); p.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#17324d")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.25,colors.grey),("ALIGN",(1,1),(-1,-1),"RIGHT"),("FONTSIZE",(0,0),(-1,-1),9)])); story += [p, Spacer(1,12), Paragraph(f"Material: {money(rollup['costs']['material'])} &nbsp;&nbsp; Purchased: {money(rollup['costs']['purchased'])} &nbsp;&nbsp; Run labor: {money(rollup['costs']['run'])} &nbsp;&nbsp; Setup: {money(rollup['costs']['setup'])}", styles["BodyText"]), Spacer(1,10), Paragraph(f"Pricing valid for {q.valid_days} days. Lead time is subject to confirmation at order entry.", styles["BodyText"])]
    doc.build(story); buf.seek(0)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"{q.quote_number}_Rev_{q.revision}.pdf")


@app.route("/quotes/export.csv")
@login_required
def export_quotes():
    buf = io.StringIO(); writer = csv.writer(buf); writer.writerow(["Quote", "Revision", "Status", "Division", "Customer", "Part", "Description", "Estimator", "Updated"])
    for q in Quote.query.order_by(Quote.updated_at.desc()): writer.writerow([q.quote_number,q.revision,q.status,q.division,q.customer.name,q.selling_part.part_number,q.description,q.estimator,q.updated_at.isoformat()])
    data = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    return send_file(data, mimetype="text/csv", as_attachment=True, download_name="sw_prime_quotes.csv")


@app.route("/master-data")
@login_required
def master_data():
    return render_template("master_data.html", customers=Customer.query.order_by(Customer.name).all(), parts=Part.query.order_by(Part.part_number).all(), materials=Material.query.order_by(Material.code).all(), purchased=PurchasedItem.query.order_by(PurchasedItem.code).all(), processes=Process.query.order_by(Process.code).all())


@app.route("/admin/users", methods=["GET", "POST"])
@role_required("Administrator")
def users():
    if request.method == "POST":
        user = User(username=request.form["username"].strip(), display_name=request.form["display_name"].strip(), email=request.form.get("email"), role=request.form["role"])
        user.set_password(request.form["password"]); db.session.add(user); audit("Created", "User", details=user.username)
        try: db.session.commit(); flash("User created.", "success")
        except Exception: db.session.rollback(); flash("Username already exists.", "danger")
    return render_template("users.html", users=User.query.order_by(User.display_name).all(), roles=ROLES)


@app.errorhandler(403)
def forbidden(_): return render_template("error.html", code=403, message="You do not have permission to perform this action."), 403
@app.errorhandler(404)
def not_found(_): return render_template("error.html", code=404, message="The requested record could not be found."), 404


with app.app_context():
    (ROOT / "instance").mkdir(exist_ok=True)
    db.create_all()
    seed_data()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
