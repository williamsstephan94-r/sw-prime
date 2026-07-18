# SW Prime — Commercial Operations Platform

A production-oriented commercial quoting application for Wire Harnesses, Hydraulics, OEM Fabrications, and Inter-Company Fabrications.

## Included
- Secure hashed-password login and role-based permissions
- Quote register, filters, status workflow, revisions, and audit logging
- Multi-level BOM structure
- Material and purchased-item burden
- Setup and run labor costing
- Lot-size pricing using `Selling Price = Unit Cost / (1 - Margin)`
- Customer-facing quote PDF
- Quote register CSV export
- SQLite for local use and PostgreSQL support for Render
- Render Blueprint (`render.yaml`)

## Local run
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000

Initial login: `admin` / `prime123`

Set `ADMIN_PASSWORD` before the first startup to choose a different initial password. Set a strong `SECRET_KEY` in production.

## Render
Push this folder to a GitHub repository. In Render, create a new Blueprint and select the repository. Render will provision the web service and PostgreSQL database from `render.yaml`.
