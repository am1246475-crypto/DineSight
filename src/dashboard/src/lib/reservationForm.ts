/** Form rules from the spec. Field names are the form's own, not the API's. Availability is always decided by the backend. */
export interface ReservationDraft { name: string; partySize: number; start: string; end: string; tableCapacity?: number }
export type ReservationError = "name" | "partySize" | "time" | "capacity";

export function validateReservation(d: ReservationDraft): ReservationError[] {
  const errors: ReservationError[] = [];
  if (!d.name.trim()) errors.push("name");
  if (!Number.isInteger(d.partySize) || d.partySize < 1) errors.push("partySize");
  if (!(Date.parse(d.end) > Date.parse(d.start))) errors.push("time");
  if (d.tableCapacity !== undefined && d.partySize > d.tableCapacity) errors.push("capacity");
  return errors;
}
