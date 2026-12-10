export interface InvoiceTableProps {
  id: string;
  amount_cents: number;
  status: string;
  due_date?: string;
}

export interface CreateInvoiceModalPayload {
  user_id: string;
  amount_cents: number;
  currency: string;
}

export interface BillingOverviewCardData {
  plan_tier: string;
  total_outstanding_cents: number;
}

export async function InvoiceTable() {
  const res = await fetch("/api/invoices");
  const data: InvoiceTableProps[] = await res.json();
  return data.map((row) => ({
    id: row.id,
    amount_cents: row.amount_cents,
    status: row.status,
    due_date: row.due_date,
  }));
}

export async function CreateInvoiceModal(body: CreateInvoiceModalPayload) {
  return fetch("/api/invoices", {
    method: "POST",
    body: JSON.stringify({
      user_id: body.user_id,
      amount_cents: body.amount_cents,
      currency: body.currency,
    }),
  });
}

export async function BillingOverviewCard() {
  const res = await fetch("/api/billing/summary");
  const data: BillingOverviewCardData = await res.json();
  return {
    plan_tier: data.plan_tier,
    total_outstanding_cents: data.total_outstanding_cents,
  };
}
