CREATE TABLE doctors (
    id TEXT PRIMARY KEY NOT NULL,
    full_name TEXT NOT NULL,
    specialty TEXT NOT NULL
);

CREATE TABLE appointments (
    id TEXT PRIMARY KEY NOT NULL,
    patient_name TEXT NOT NULL,
    slot_start TEXT NOT NULL,
    doctor_id TEXT NOT NULL REFERENCES doctors(id),
    visit_mode TEXT NOT NULL DEFAULT 'telehealth',
    insurance_policy_no TEXT
);
