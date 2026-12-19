// Thin typed wrappers around the API. All types come from the generated
// schema; nothing here knows anything about training.
import type { components } from "./schema";

type Schemas = components["schemas"];
export type PlanView = Schemas["PlanView"];
export type WeekView = Schemas["WeekView"];
export type DayView = Schemas["DayView"];
export type WorkoutChip = Schemas["WorkoutChip"];
export type WorkoutDetail = Schemas["WorkoutDetail"];
export type Proposal = Schemas["Proposal"];
export type Violation = Schemas["Violation"];
export type Ruling = Schemas["Ruling"];
export type WorkoutBrief = Schemas["WorkoutBrief"];
export type Sport = Schemas["WorkoutChip"]["sport"];

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json" },
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // Keep the status text.
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

const post = <T>(path: string, body: unknown = {}) =>
  call<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  plan: () => call<PlanView>("/api/plan"),
  workout: (id: string) => call<WorkoutDetail>(`/api/workouts/${id}`),
  request: (text: string) => post<Proposal>("/api/requests", { text }),
  accept: (id: string, overrideReason = "") =>
    post<Proposal>(`/api/proposals/${id}/accept`, { overrideReason }),
  reject: (id: string) => post<Proposal>(`/api/proposals/${id}/reject`),
  undo: () => post<PlanView>("/api/undo"),
  reset: (seed: boolean) => post<PlanView>("/api/reset", { seed }),
};
