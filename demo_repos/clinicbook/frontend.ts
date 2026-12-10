export interface ScheduleCalendarItem {
  id: string;
  patient_name: string;
  slot_start: string;
  visit_mode: string;
}

export interface BookingFormPayload {
  patient_name: string;
  slot_start: string;
  doctor_id: string;
  visit_mode: string;
}

export async function ScheduleCalendar() {
  const res = await fetch("/api/appointments");
  const rows: ScheduleCalendarItem[] = await res.json();
  return rows.map((r) => ({
    id: r.id,
    patient_name: r.patient_name,
    slot_start: r.slot_start,
    visit_mode: r.visit_mode,
  }));
}

export async function BookingForm(payload: BookingFormPayload) {
  return fetch("/api/appointments", {
    method: "POST",
    body: JSON.stringify({
      patient_name: payload.patient_name,
      slot_start: payload.slot_start,
      doctor_id: payload.doctor_id,
      visit_mode: payload.visit_mode,
    }),
  });
}
