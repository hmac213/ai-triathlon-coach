"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type PlanView, type Proposal, type WorkoutDetail } from "@/api/client";
import { Calendar } from "@/components/Calendar";
import { DiffMenu } from "@/components/DiffMenu";
import { InfoPanel, type Info } from "@/components/InfoPanel";
import { WorkoutPanel } from "@/components/WorkoutPanel";

export default function Page() {
  const [plan, setPlan] = useState<PlanView | null>(null);
  const [detail, setDetail] = useState<WorkoutDetail | null>(null);
  const [info, setInfo] = useState<Info | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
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

  const show = (made: Proposal) => {
    setProposal(made);
    setDetail(null);
    setInfo(null);
    setNotice(null);
  };

  const select = (id: string) =>
    run(async () => {
      setDetail(await api.workout(id));
      setInfo(null);
    });

  const submit = () =>
    run(async () => {
      show(await api.request(text.trim()));
      setText("");
      await reload();
    });

  const roll = () =>
    run(async () => {
      show(await api.roll());
      await reload();
    });

  const review = () =>
    run(async () => {
      if (plan?.pendingProposalId) show(await api.proposal(plan.pendingProposalId));
    });

  const accept = (overrideReason: string, approved: string[]) =>
    run(async () => {
      if (!proposal) return;
      const done = await api.accept(proposal.id, overrideReason, approved);
      setProposal(null);
      setNotice(`Accepted: ${done.summary || done.request}`);
      await reload();
    });

  const reject = () =>
    run(async () => {
      if (!proposal) return;
      await api.reject(proposal.id);
      setProposal(null);
      setNotice("Rejected. The plan is unchanged.");
      await reload();
    });

  const undo = () =>
    run(async () => {
      setPlan(await api.undo());
      setDetail(null);
      setNotice("Undid the last accepted change.");
    });

  const reset = (seed: boolean) =>
    run(async () => {
      const what = seed ? "Replace the plan with the seed plan" : "Clear the plan";
      if (!window.confirm(`${what} and erase the edit history?`)) return;
      setPlan(await api.reset(seed));
      setDetail(null);
      setInfo(null);
      setNotice(null);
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
        {plan.pendingProposalId && !proposal && (
          <button className="attention" disabled={busy} onClick={review}>Review pending proposal</button>
        )}
        <button
          className={plan.rollDue ? "attention" : ""}
          disabled={busy || plan.blocks.length === 0}
          onClick={roll}
          title="Move the plan forward one week: write the next week's sessions from its target and add a target at the far end."
        >
          Roll now{plan.rollDue ? " · due" : ""}
        </button>
        <button disabled={busy || !plan.canUndo} onClick={undo}>Undo last change</button>
        <button disabled={busy} onClick={() => reset(true)}>Load seed plan</button>
        <button disabled={busy} onClick={() => reset(false)}>Clear</button>
      </header>

      <div className="body">
        <Calendar
          plan={plan}
          selectedId={detail?.workout.id ?? null}
          onSelect={select}
          onInfo={(next) => {
            setInfo(next);
            setDetail(null);
          }}
        />
        <aside>
          {detail ? (
            <WorkoutPanel detail={detail} onClose={() => setDetail(null)} />
          ) : info ? (
            <InfoPanel info={info} onClose={() => setInfo(null)} />
          ) : (
            <section className="panel empty">
              <h2>Nothing selected</h2>
              <p>Click a workout to see its purpose, description and intervals. Click a ⚑ milestone or a dashed sketch to see what it is for.</p>
              <p>Sessions are written for the next two weeks. The four weeks after that show week targets with sketched key sessions; later weeks show only blocks and milestones.</p>
              <p>Ask the coach for a change below. Every change, including the weekly roll, comes back as one proposal to accept or reject.</p>
              <p className="muted small">Try: “Lock a 100-mile ride with my dad on Sat May 1.” or “I was sick and missed the last 10 days.”</p>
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
        {error && !proposal && <div className="error" role="alert">{error}</div>}
        {notice && !error && <div className="notice" role="status">{notice}</div>}
        <div className="request-row">
          <input
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder="Ask the coach: add a block, lock a session, move a milestone, report missed days, or ask a question…"
            disabled={busy}
            aria-label="Request"
          />
          <button className="primary" disabled={busy || !text.trim()}>
            {busy ? "Working…" : "Send"}
          </button>
        </div>
      </form>

      {proposal && (
        <DiffMenu
          key={proposal.id}
          proposal={proposal}
          busy={busy}
          error={error}
          onAccept={accept}
          onReject={reject}
          onClose={() => {
            setProposal(null);
            setError(null);
          }}
        />
      )}
    </main>
  );
}
