from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


class InvoiceResponse(BaseModel):
    id: str
    amount_cents: int
    currency: str
    status: str
    due_date: str | None = None
    tax_id: str | None = None


class InvoiceCreateRequest(BaseModel):
    user_id: str
    amount_cents: int
    currency: str = "USD"
    due_date: str | None = None


class BillingSummaryResponse(BaseModel):
    plan_tier: str
    total_outstanding_cents: int
    invoice_count: int


@app.get("/api/invoices", response_model=InvoiceResponse)
def list_invoices():
    query = "SELECT id, amount_cents, currency, status, due_date, tax_id FROM invoices"
    return query


@app.post("/api/invoices", response_model=InvoiceResponse)
def create_invoice(payload: InvoiceCreateRequest):
    query = "INSERT INTO invoices (user_id, amount_cents, currency, due_date) VALUES (?, ?, ?, ?)"
    return query


@app.get("/api/billing/summary", response_model=BillingSummaryResponse)
def get_billing_summary():
    q1 = "SELECT amount_cents, status FROM invoices"
    q2 = "SELECT plan_tier FROM users"
    return (q1, q2)
