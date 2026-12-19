"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type PlanView, type Proposal, type WorkoutDetail } from "@/api/client";
import { Calendar } from "@/components/Calendar";
import { DiffPanel } from "@/components/DiffPanel";
import { WorkoutPanel } from "@/components/WorkoutPanel";

export default function Page() {
  const [plan, setPlan] = useState<PlanView | null>(null);
  const [detail, setDetail] = useState<WorkoutDetail | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = useCallback(async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }, []);

  const reload = useCallback(async () => setPlan(await api.plan()), []);

  useEffect(() => {
    void run(reload);
  }, [run, reload]);

  const select = (id: string) =>
    run(async () => {
      setDetail(await api.workout(id));
    });

  const submit = () =>
    run(async () => {
      const made = await api.request(text.trim());
      setProposal(made);
      setDetail(null);
      setText("");
    });

  const accept = (overrideReason?: string) =>
    run(async () => {
      if (!proposal) return;
      setProposal(await api.accept(proposal.id, overrideReason));
      setDetail(null);
      await reload();
    });

  const reject = () =>
    run(async () => {
      if (!proposal) return;
      setProposal(await api.reject(proposal.id));
    });

  const undo = () =>
    run(async () => {
      setPlan(await api.undo());
      setDetail(null);
      setProposal(null);
    });

  const reset = (seed: boolean) =>
    run(async () => {
      const what = seed ? "Replace the plan with the seed plan" : "Clear the plan";
      if (!window.confirm(`${what} and erase the edit history?`)) return;
      setPlan(await api.reset(seed));
      setDetail(null);
      setProposal(null);
    });

  if (!plan) {
    return <main className="loading">{error ?? "Loading the plan…"}</main>;
  }
  const t = plan.thresholds;
  const pace = (seconds: number) =>
    `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}`;

  return (
    <main className="app">
      <header>
        <h1>AI Triathlon Coach</h1>
        <span className="muted">
          {plan.athleteName} · FTP {t.bikeFtpW} W · run threshold {pace(t.runThresholdPaceSecPerMi)}/mi · CSS {pace(t.swimCssSecPer100m)}/100m
        </span>
        <span className="spacer" />
        <span className={`backend backend-${plan.llmBackend}`} title="Which LLM backend the API is using">
          LLM: {plan.llmBackend}
        </span>
        <button disabled={busy || !plan.canUndo} onClick={undo}>Undo last change</button>
        <button disabled={busy} onClick={() => reset(true)}>Load seed plan</button>
        <button disabled={busy} onClick={() => reset(false)}>Clear</button>
      </header>

      <div className="body">
        <Calendar plan={plan} selectedId={detail?.workout.id ?? null} onSelect={select} />
        <aside>
          {detail ? (
            <WorkoutPanel detail={detail} onClose={() => setDetail(null)} />
          ) : proposal ? (
            <DiffPanel proposal={proposal} busy={busy} onAccept={accept} onReject={reject} onClose={() => setProposal(null)} />
          ) : (
            <section className="panel empty">
              <h2>Nothing selected</h2>
              <p>Click a workout to see its purpose, description and intervals.</p>
              <p>Or ask the coach for a change below. Every request comes back as a proposed diff with the coach's concerns; you accept, reject, or override.</p>
              <p className="muted small">Try: “Jan 4–Feb 14 is a 6-week VO2 block. Week 1 is a test week. Front-load bike VO2 in week 2.”</p>
            </section>
          )}
        </aside>
      </div>

      <form
        className="request"
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() && !busy) void submit();
        }}
      >
        {error && <div className="error" role="alert">{error}</div>}
        <div className="request-row">
          <input
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder="Ask the coach: add a block, reshuffle a week, change emphasis, or ask it to choose…"
            disabled={busy}
            aria-label="Request"
          />
          <button className="primary" disabled={busy || !text.trim()}>
            {busy ? "Working…" : "Send"}
          </button>
        </div>
      </form>
    </main>
  );
}
