"use client";

import { useState } from "react";
import type { Proposal, WorkoutBrief } from "@/api/client";
import { SPORT_LABEL, minutes, monthDay, shortDate } from "./format";

type Props = {
  proposal: Proposal;
  busy: boolean;
  onAccept: (overrideReason?: string) => void;
  onReject: () => void;
  onClose: () => void;
};

function WorkoutLine({ workout }: { workout: WorkoutBrief }) {
  return (
    <>
      <span className="muted">{shortDate(workout.date)}</span>{" "}
      <span className={`${workout.sport}-text`}>{SPORT_LABEL[workout.sport]}</span>{" "}
      {workout.isKeySession ? "★ " : ""}
      {workout.title} · {minutes(workout.estDurationMin)}
    </>
  );
}

function WorkoutList({ title, sign, items }: { title: string; sign: string; items: WorkoutBrief[] }) {
  if (items.length === 0) return null;
  return (
    <details open={items.length <= 12}>
      <summary>{title} ({items.length})</summary>
      <ul className={`difflist ${sign === "+" ? "added" : "removed"}`}>
        {items.map((workout) => (
          <li key={workout.id}>{sign} <WorkoutLine workout={workout} /></li>
        ))}
      </ul>
    </details>
  );
}

export function DiffPanel({ proposal, busy, onAccept, onReject, onClose }: Props) {
  const [overriding, setOverriding] = useState(false);
  const [reason, setReason] = useState("");
  const diff = proposal.diff ?? {};
  const violations = proposal.violations ?? [];
  const rulings = proposal.rulings ?? [];
  const notes = proposal.notes ?? [];
  const rulingFor = new Map(rulings.map((ruling) => [ruling.violationId, ruling]));
  const hasFail = rulings.some((ruling) => ruling.ruling === "FAIL" && !ruling.overridden);
  const open = proposal.status === "pending" || proposal.status === "failed";
  const statusText: Record<Proposal["status"], string> = {
    pending: "Proposed change",
    failed: "Proposal failed: a FAIL ruling stands",
    answer: "Coach's answer",
    accepted: "Accepted",
    rejected: "Rejected",
  };

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <div className={`status status-${proposal.status}`}>{statusText[proposal.status]}</div>
          <div className="muted small">“{proposal.request}”</div>
        </div>
        <button className="plain" onClick={onClose} aria-label="Close">✕</button>
      </div>

      <h3>Coach</h3>
      <p>{proposal.reply}</p>

      {violations.length > 0 && (
        <>
          <h3>Rule violations and rulings</h3>
          <ul className="rulings">
            {violations.map((violation) => {
              const ruling = rulingFor.get(violation.id);
              const kind = ruling?.ruling ?? "FAIL";
              return (
                <li key={violation.id} className={`ruling ruling-${kind}`}>
                  <div>
                    <span className="badge">{kind}</span>
                    {ruling?.overridden && <span className="badge badge-override">OVERRIDDEN</span>}{" "}
                    {violation.message}
                  </div>
                  <div className="ruling-reason">{ruling?.reason ?? "No ruling given; counts as FAIL."}</div>
                </li>
              );
            })}
          </ul>
        </>
      )}

      {(notes.length > 0 || proposal.criticSummary) && (
        <>
          <h3>Critic's notes</h3>
          {proposal.criticSummary && <p className="muted">{proposal.criticSummary}</p>}
          <ul className="notes">
            {notes.map((note, i) => (
              <li key={i} className={`note note-${note.severity}`}>
                <span className="badge">{note.severity}</span> {note.message}
                {note.suggestedFix && <div className="ruling-reason">Suggested fix: {note.suggestedFix}</div>}
              </li>
            ))}
          </ul>
        </>
      )}

      {proposal.status !== "answer" && (
        <>
          <h3>Diff</h3>
          {(diff.blocksAdded ?? []).map((block) => (
            <div key={block.id} className="block-diff added">
              + Block <b>{block.name}</b> ({monthDay(block.start)} to {monthDay(block.end)}, {block.purpose})
              {block.offTemplate && <span className="badge badge-off">off-template</span>}
              <div className="ruling-reason">{block.rationale}</div>
            </div>
          ))}
          {(diff.blocksRemoved ?? []).map((block) => (
            <div key={block.id} className="block-diff removed">
              - Block <b>{block.name}</b> ({monthDay(block.start)} to {monthDay(block.end)})
            </div>
          ))}
          {(diff.blocksChanged ?? []).map((change) => (
            <div key={change.after.id} className="block-diff">
              ~ Block <b>{change.after.name}</b>: {monthDay(change.before.start)} to {monthDay(change.before.end)} → {monthDay(change.after.start)} to {monthDay(change.after.end)}
            </div>
          ))}

          {(diff.weeklyTss ?? []).length > 0 && (
            <table className="tss">
              <thead>
                <tr><th>Week of</th><th>TSS before</th><th>TSS after</th><th>Change</th></tr>
              </thead>
              <tbody>
                {(diff.weeklyTss ?? []).map((week) => (
                  <tr key={week.weekStart}>
                    <td>{monthDay(week.weekStart)}</td>
                    <td>{week.before}</td>
                    <td>{week.after}</td>
                    <td>{week.after - week.before > 0 ? "+" : ""}{week.after - week.before}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <WorkoutList title="Added" sign="+" items={diff.added ?? []} />
          <WorkoutList title="Removed" sign="-" items={diff.removed ?? []} />
          {(diff.changed ?? []).length > 0 && (
            <details open={(diff.changed ?? []).length <= 12}>
              <summary>Changed ({(diff.changed ?? []).length})</summary>
              <ul className="difflist">
                {(diff.changed ?? []).map((change) => (
                  <li key={change.after.id}>
                    ~ <WorkoutLine workout={change.after} /> <span className="muted">({change.what})</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}

      {open && (
        <div className="actions">
          <button className="primary" disabled={busy || hasFail} onClick={() => onAccept()} title={hasFail ? "A FAIL ruling stands. Override it or reject." : ""}>
            Accept
          </button>
          <button disabled={busy} onClick={onReject}>Reject</button>
          <button disabled={busy} onClick={() => setOverriding(!overriding)}>Accept with override</button>
        </div>
      )}
      {open && overriding && (
        <form
          className="override"
          onSubmit={(event) => {
            event.preventDefault();
            if (reason.trim()) onAccept(reason.trim());
          }}
        >
          <input
            autoFocus
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder="One line: why are you overriding the coach?"
          />
          <button className="danger" disabled={busy || !reason.trim()}>Override and accept</button>
        </form>
      )}
      {open && overriding && <p className="muted small">Overrides are logged in the edit history.</p>}
    </section>
  );
}
