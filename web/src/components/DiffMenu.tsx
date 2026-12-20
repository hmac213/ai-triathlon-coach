"use client";

import { useEffect, useState } from "react";
import type {
  Milestone,
  MilestoneChange,
  Proposal,
  SessionChange,
  StepView,
  WeekDiff,
  WeekTarget,
  WeekTotals,
} from "@/api/client";
import { SPORT_LABEL, minutes, monthDay, parseDate, shortDate } from "./format";
import { milestoneFacts } from "./InfoPanel";

type Props = {
  proposal: Proposal;
  busy: boolean;
  error: string | null;
  onAccept: (overrideReason: string, approved: string[]) => void;
  onReject: () => void;
  onClose: () => void;
};

const SOURCE: Record<NonNullable<Proposal["source"]>, string> = {
  request: "Your request",
  weekly_roll: "Weekly roll",
  profile_change: "Profile change",
};
const STATUS: Record<Proposal["status"], string> = {
  pending: "Proposed change",
  failed: "Proposed change, with a FAIL ruling",
  answer: "Coach's answer",
  accepted: "Accepted",
  rejected: "Rejected",
};
const SPORTS = ["swim", "bike", "run", "strength"] as const;
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function Steps({ steps }: { steps: StepView[] }) {
  return (
    <ol className="steps">
      {steps.map((step, i) => (
        <li key={i} style={{ marginLeft: step.depth * 12 }} className={step.isRepeat ? "repeat" : ""}>
          {step.isRepeat ? (
            <b>{step.times} ×</b>
          ) : (
            <>
              <span className="step-length">{step.length}</span>
              <span className="step-target">{step.target}</span>
              {step.cadence && <span className="step-cadence">{step.cadence}</span>}
            </>
          )}
        </li>
      ))}
    </ol>
  );
}

function Totals({ before, after }: { before: WeekTotals; after: WeekTotals }) {
  const cell = (a: number, b: number, digits: number) => {
    const same = a.toFixed(digits) === b.toFixed(digits);
    return same ? <span>{b.toFixed(digits)}</span> : (
      <span><span className="was">{a.toFixed(digits)}</span> → <b>{b.toFixed(digits)}</b></span>
    );
  };
  return (
    <div className="dm-totals">
      {SPORTS.map((sport) => (
        <span key={sport} className={`${sport}-text`}>
          {SPORT_LABEL[sport]} {cell(before.hours[sport] ?? 0, after.hours[sport] ?? 0, 1)} h
        </span>
      ))}
      <span>Total {cell(before.totalHours, after.totalHours, 1)} h</span>
      <span>TSS {cell(before.tss, after.tss, 0)}</span>
    </div>
  );
}

function TargetCard({ target, label }: { target: WeekTarget | null | undefined; label: string }) {
  if (!target) {
    return <div className="dm-target empty"><div className="dm-side">{label}</div><span className="muted">No target</span></div>;
  }
  return (
    <div className="dm-target">
      <div className="dm-side">{label}</div>
      <div>
        <b>{target.weekType}</b> week · <b>{target.tssTarget}</b> TSS ·{" "}
        {SPORTS.map((sport) => `${SPORT_LABEL[sport]} ${(target.hoursBySport[sport] ?? 0).toFixed(1)} h`).join(" · ")}
      </div>
      {target.keySessions.map((sketch, i) => (
        <div key={i} className={`chip sketch ${sketch.sport}`}>
          <span className="chip-title">
            {sketch.day ? `${DAYS[(parseDate(sketch.day).getDay() + 6) % 7]} · ` : ""}
            {sketch.title || sketch.kind} · {sketch.intensity}
          </span>
          <span className="chip-min">{minutes(sketch.durationMin)}</span>
        </div>
      ))}
      <div className="ruling-reason">{target.rationale}</div>
    </div>
  );
}

function SessionChip({ change, open, onToggle }: { change: SessionChange; open: boolean; onToggle: () => void }) {
  const workout = change.after ?? change.before;
  if (!workout) return null;
  const expandable = change.status === "changed";
  const body = (
    <>
      <span className="chip-title">
        {change.status !== "unchanged" && <span className={`tag tag-${change.status}`}>{change.status}</span>}
        {workout.locked && <span aria-label="Locked">🔒 </span>}
        {workout.isKeySession && <span className="key">★ </span>}
        {workout.title}
      </span>
      <span className="chip-min">{minutes(workout.estDurationMin ?? 0)}</span>
    </>
  );
  const className = `chip ${workout.sport} dm-${change.status}${open ? " selected" : ""}`;
  return expandable ? (
    <button className={className} onClick={onToggle} title={`${change.what}. Click for before and after.`}>{body}</button>
  ) : (
    <div className={className} title={workout.purpose}>{body}</div>
  );
}

function Week({ week }: { week: WeekDiff }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const sessions = week.sessions ?? [];
  const byDay: SessionChange[][] = DAYS.map(() => []);
  for (const change of sessions) {
    const workout = change.after ?? change.before;
    if (workout) byDay[(parseDate(workout.date).getDay() + 6) % 7].push(change);
  }
  const opened = sessions.find((change) => (change.after ?? change.before)?.id === openId);
  const targetChanged = JSON.stringify(week.targetBefore ?? null) !== JSON.stringify(week.targetAfter ?? null);
  const start = parseDate(week.weekStart);
  return (
    <div className="dm-week">
      <div className="dm-week-head">
        <b>Week of {monthDay(week.weekStart)}</b>
        {week.blockName && <span className="muted"> · {week.blockName}</span>}
        <span className={`tier tier-${week.tier}`}>{week.tier === 1 ? "sessions" : week.tier === 2 ? "week target" : "outline"}</span>
      </div>
      <Totals before={week.totalsBefore} after={week.totalsAfter} />
      {sessions.length > 0 && (
        <div className="dm-grid">
          {DAYS.map((name, i) => {
            const date = new Date(start);
            date.setDate(start.getDate() + i);
            return (
              <div key={name} className="dm-day">
                <div className="day-date">{name} {date.getDate()}</div>
                {byDay[i].map((change) => {
                  const id = (change.after ?? change.before)?.id ?? "";
                  return (
                    <SessionChip
                      key={`${change.status}-${id}`}
                      change={change}
                      open={openId === id}
                      onToggle={() => setOpenId(openId === id ? null : id)}
                    />
                  );
                })}
              </div>
            );
          })}
        </div>
      )}
      {opened && opened.before && opened.after && (
        <div className="dm-compare">
          <div>
            <div className="dm-side">Before</div>
            <b>{opened.before.title}</b> · {shortDate(opened.before.date)} · {minutes(opened.before.estDurationMin ?? 0)} · TSS {Math.round(opened.before.estTss ?? 0)}
            <Steps steps={opened.beforeSteps ?? []} />
          </div>
          <div>
            <div className="dm-side">After <span className="muted">({opened.what})</span></div>
            <b>{opened.after.title}</b> · {shortDate(opened.after.date)} · {minutes(opened.after.estDurationMin ?? 0)} · TSS {Math.round(opened.after.estTss ?? 0)}
            <Steps steps={opened.afterSteps ?? []} />
          </div>
        </div>
      )}
      {targetChanged && (
        <div className="dm-compare">
          <TargetCard target={week.targetBefore} label="Target before" />
          <TargetCard target={week.targetAfter} label={week.targetAfter ? "Target after" : "After: sessions written"} />
        </div>
      )}
    </div>
  );
}

function MilestoneSide({ milestone }: { milestone: Milestone }) {
  return (
    <div>
      <b>{milestone.title}</b>{" "}
      <span className="muted">
        {milestone.day ? shortDate(milestone.day) : `week of ${monthDay(milestone.weekStart)}`}
      </span>
      <div className="small">{milestoneFacts(milestone).join(" · ") || "No targets set"}</div>
    </div>
  );
}

function MilestoneRow({
  change,
  checked,
  open,
  onToggle,
}: {
  change: MilestoneChange;
  checked: boolean;
  open: boolean;
  onToggle: () => void;
}) {
  const coach = change.origin === "coach";
  const tickable = open && (change.needsCheck || coach);
  const label = coach ? "Apply the coach's suggestion" : "Approve this change";
  return (
    <li className={`milestone-change${coach ? " coach" : ""}${checked ? " checked" : ""}`}>
      <div className="mc-head">
        <span className="badge">{change.op}</span>
        {coach && <span className="badge badge-off">coach suggests</span>}
        {change.needsCheck && <span className="badge badge-need">needs your check</span>}
        <span className="spacer" />
        {tickable && (
          <label className="mc-check">
            <input type="checkbox" checked={checked} onChange={onToggle} /> {label}
          </label>
        )}
      </div>
      <div className="mc-sides">
        {change.before && <MilestoneSide milestone={change.before} />}
        {change.before && change.after && <span className="arrow">→</span>}
        {change.after ? <MilestoneSide milestone={change.after} /> : <span className="muted">removed</span>}
      </div>
      {change.reason && <div className="ruling-reason">{change.reason}</div>}
      {coach && !change.applied && open && (
        <div className="muted small">Not part of the change unless you tick it.</div>
      )}
    </li>
  );
}

export function DiffMenu({ proposal, busy, error, onAccept, onReject, onClose }: Props) {
  const [showRulings, setShowRulings] = useState(false);
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [overriding, setOverriding] = useState(false);
  const [reason, setReason] = useState("");

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const violations = proposal.violations ?? [];
  const rulings = proposal.rulings ?? [];
  const notes = proposal.notes ?? [];
  const changes = proposal.milestoneChanges ?? [];
  const weeks = proposal.weeks ?? [];
  const diff = proposal.diff ?? {};
  const open = proposal.status === "pending" || proposal.status === "failed";
  const isAnswer = proposal.status === "answer";

  // Which FAILs still stand is decided by the API's own links: a ticked
  // suggestion lists the violations it settles.
  const settled = new Set(
    changes.filter((change) => ticked.has(change.id)).flatMap((change) => change.resolves ?? []),
  );
  const messageOf = new Map(violations.map((violation) => [violation.id, violation.message]));
  const count = (kind: string) => rulings.filter((ruling) => ruling.ruling === kind).length;
  const fails = rulings.filter((ruling) => ruling.ruling === "FAIL");
  const others = rulings.filter((ruling) => ruling.ruling !== "FAIL");
  const standing = fails.filter((ruling) => !ruling.overridden && !settled.has(ruling.violationId));
  const unchecked = changes.filter((change) => change.needsCheck && !ticked.has(change.id));
  const blocked = standing.length > 0 || unchecked.length > 0;
  const toggle = (id: string) => {
    const next = new Set(ticked);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setTicked(next);
  };
  const approved = [...ticked];
  const blocks = [
    ...(diff.blocksAdded ?? []).map((block) => ({ sign: "+", block, note: block.rationale })),
    ...(diff.blocksRemoved ?? []).map((block) => ({ sign: "-", block, note: "" })),
    ...(diff.blocksChanged ?? []).map((change) => ({
      sign: "~",
      block: change.after,
      note: `was ${monthDay(change.before.start)} to ${monthDay(change.before.end)}`,
    })),
  ];
  const rulingItem = (ruling: (typeof rulings)[number]) => (
    <li key={ruling.violationId} className={`ruling ruling-${ruling.ruling}`}>
      <div>
        <span className="badge">{ruling.ruling}</span>
        {ruling.overridden && <span className="badge badge-override">OVERRIDDEN</span>}
        {settled.has(ruling.violationId) && <span className="badge badge-settled">settled by your tick</span>}{" "}
        {messageOf.get(ruling.violationId)}
      </div>
      <div className="ruling-reason">{ruling.reason}</div>
    </li>
  );

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-label="Proposed change" onClick={onClose}>
      <div className="diff-menu" onClick={(event) => event.stopPropagation()}>
        <div className="dm-head">
          <div>
            <div className={`status status-${proposal.status}`}>
              {STATUS[proposal.status]}
              <span className="source">{SOURCE[proposal.source ?? "request"]}</span>
            </div>
            {proposal.source !== "weekly_roll" && <div className="muted small">“{proposal.request}”</div>}
          </div>
          <button className="plain" onClick={onClose} aria-label="Close">✕</button>
        </div>

        <div className="dm-body">
          <p className="dm-summary">{isAnswer ? proposal.reply : proposal.summary || proposal.reply}</p>
          {!isAnswer && proposal.reply && proposal.reply !== proposal.summary && (
            <details>
              <summary>The coach's full reply</summary>
              <p>{proposal.reply}</p>
            </details>
          )}

          {!isAnswer && (
            <>
              <button className="rulings-line" onClick={() => setShowRulings(!showRulings)} aria-expanded={showRulings}>
                {rulings.length === 0 ? (
                  <span>No rule violations</span>
                ) : (
                  <span>
                    {rulings.length} ruling{rulings.length === 1 ? "" : "s"}:{" "}
                    <b className={count("FAIL") ? "fail-text" : ""}>{count("FAIL")} FAIL</b>, {count("EXCEPTION")} EXCEPTION, {count("LIFT")} LIFT
                  </span>
                )}
                {notes.length > 0 && <span className="muted"> · {notes.length} note{notes.length === 1 ? "" : "s"}</span>}
                <span className="muted"> {showRulings ? "▾ hide" : "▸ show"}</span>
              </button>
              {fails.length > 0 && <ul className="rulings">{fails.map(rulingItem)}</ul>}
              {showRulings && (
                <>
                  {others.length > 0 && <ul className="rulings">{others.map(rulingItem)}</ul>}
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

              {changes.length > 0 && (
                <>
                  <h3>Milestone changes</h3>
                  <ul className="milestone-changes">
                    {changes.map((change) => (
                      <MilestoneRow
                        key={change.id}
                        change={change}
                        open={open}
                        checked={ticked.has(change.id) || (!open && Boolean(change.applied))}
                        onToggle={() => toggle(change.id)}
                      />
                    ))}
                  </ul>
                </>
              )}

              {blocks.length > 0 && (
                <>
                  <h3>Blocks</h3>
                  {blocks.map(({ sign, block, note }) => (
                    <div key={`${sign}${block.id}`} className={`block-diff${sign === "+" ? " added" : sign === "-" ? " removed" : ""}`}>
                      {sign} <b>{block.name}</b> ({monthDay(block.start)} to {monthDay(block.end)}, {block.purpose})
                      {block.offTemplate && <span className="badge badge-off">off-template</span>}
                      {note && <div className="ruling-reason">{note}</div>}
                    </div>
                  ))}
                </>
              )}

              <h3>Affected weeks ({weeks.length})</h3>
              {weeks.length === 0 && <p className="muted">No sessions or week targets change.</p>}
              {weeks.map((week) => <Week key={week.weekStart} week={week} />)}
            </>
          )}
        </div>

        {open && (
          <div className="dm-foot">
            {error && <div className="error" role="alert">{error}</div>}
            {unchecked.length > 0 && (
              <div className="muted small">
                Tick each milestone change marked “needs your check” before accepting.
              </div>
            )}
            <div className="actions">
              <button className="primary" disabled={busy || blocked} onClick={() => onAccept("", approved)}>
                Accept
              </button>
              <button disabled={busy} onClick={onReject}>Reject</button>
              {standing.length > 0 && (
                <button disabled={busy || unchecked.length > 0} onClick={() => setOverriding(!overriding)}>
                  Accept with override
                </button>
              )}
            </div>
            {standing.length > 0 && overriding && (
              <form
                className="override"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (reason.trim()) onAccept(reason.trim(), approved);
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
            {standing.length > 0 && overriding && <p className="muted small">Overrides are logged in the edit history.</p>}
          </div>
        )}
      </div>
    </div>
  );
}
