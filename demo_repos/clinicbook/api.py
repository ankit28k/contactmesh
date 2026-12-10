from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


class AppointmentResponse(BaseModel):
    id: str
    patient_name: str
    slot_start: str
    visit_mode: str
    insurance_policy_no: str | None = None


class AppointmentCreateRequest(BaseModel):
    patient_name: str
    slot_start: str
    doctor_id: str
    visit_mode: str = "telehealth"


@app.get("/api/appointments", response_model=AppointmentResponse)
def list_appointments():
    query = "SELECT id, patient_name, slot_start, visit_mode, insurance_policy_no FROM appointments"
    return query


@app.post("/api/appointments", response_model=AppointmentResponse)
def book_appointment(payload: AppointmentCreateRequest):
    query = "INSERT INTO appointments (patient_name, slot_start, doctor_id, visit_mode) VALUES (?, ?, ?, ?)"
    return query
