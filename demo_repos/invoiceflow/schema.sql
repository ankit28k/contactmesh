CREATE TABLE users (
    id TEXT PRIMARY KEY NOT NULL,
    email TEXT NOT NULL,
    plan_tier TEXT NOT NULL DEFAULT 'starter',
    stripe_customer_id TEXT
);

CREATE TABLE invoices (
    id TEXT PRIMARY KEY NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id),
    amount_cents INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    status TEXT NOT NULL DEFAULT 'draft',
    due_date TEXT,
    tax_id TEXT
);
