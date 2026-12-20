"use client";

import type { KeySessionSketch, Milestone, Sport, WeekView } from "@/api/client";
import { SPORT_LABEL, minutes, monthDay, shortDate } from "./format";

export type Info =
  | { kind: "milestone"; milestone: Milestone }
  | { kind: "sketch"; sketch: KeySessionSketch; week: WeekView };

const KIND_LABEL: Record<Milestone["kind"], string> = {
  peak_week: "Peak week",
  key_session: "Key session",
  test: "Test",
  race_sim: "Race simulation",
  down_week: "Down week",
  race: "Race",
  custom: "Milestone",
};

// A milestone's targets as short phrases; every field is optional.
export function milestoneFacts(milestone: Milestone): string[] {
  const targets = milestone.targets ?? {};
  const facts: string[] = [];
  const hours = targets.hoursBySport;
  if (hours) {
    const total = Object.values(hours).reduce((sum, value) => sum + (value ?? 0), 0);
    const split = (Object.keys(SPORT_LABEL) as Sport[])
      .filter((sport) => hours[sport] != null)
      .map((sport) => `${SPORT_LABEL[sport]} ${hours[sport]}`)
      .join(", ");
    facts.push(`${total} h (${split})`);
  }
  if (targets.tss) facts.push(`${targets.tss} TSS`);
  if (targets.sport) facts.push(SPORT_LABEL[targets.sport]);
  if (targets.durationMin) facts.push(minutes(targets.durationMin));
  if (targets.distanceKm) facts.push(`${targets.distanceKm} km`);
  if (targets.intensity) facts.push(targets.intensity);
  return facts;
}

export function InfoPanel({ info, onClose }: { info: Info; onClose: () => void }) {
  if (info.kind === "milestone") {
    const milestone = info.milestone;
    const practice = milestone.targets?.practice ?? [];
    return (
      <section className="panel">
        <div className="panel-head">
          <div>
            <div className="sport-tag milestone-tag">⚑ {KIND_LABEL[milestone.kind]}</div>
            <h2>{milestone.title}</h2>
            <div className="muted">
              {milestone.day ? shortDate(milestone.day) : `Week of ${monthDay(milestone.weekStart)}`}
            </div>
          </div>
          <button className="plain" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <h3>Targets</h3>
        <p>{milestoneFacts(milestone).join(" · ") || "No numbers set."}</p>
        {practice.length > 0 && (
          <>
            <h3>Practice</h3>
            <ul>{practice.map((item) => <li key={item}>{item}</li>)}</ul>
          </>
        )}
        <h3>Why it is here</h3>
        <p>{milestone.rationale}</p>
        <p className="muted small">
          Milestones never move on their own. Ask the coach to move or resize one; the change comes back with its own check mark.
        </p>
      </section>
    );
  }
  const { sketch, week } = info;
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <div className={`sport-tag ${sketch.sport}`}>{SPORT_LABEL[sketch.sport]} · sketch</div>
          <h2>{sketch.title || sketch.kind}</h2>
          <div className="muted">
            {sketch.day ? `Likely ${shortDate(sketch.day)}` : `Week of ${monthDay(week.weekStart)}`}
          </div>
        </div>
        <button className="plain" onClick={onClose} aria-label="Close">✕</button>
      </div>
      <div className="stats">
        <span><b>{minutes(sketch.durationMin)}</b> planned</span>
        <span><b>{sketch.intensity}</b></span>
      </div>
      <p className="muted small">
        A sketch, not a session. The intervals are written when this week comes within two weeks, and the day may change.
      </p>
      {week.target && (
        <>
          <h3>This week's target</h3>
          <p>
            <b>{week.target.weekType}</b> week · <b>{week.target.tssTarget}</b> TSS · {week.totalHours.toFixed(1)} h
          </p>
          <p>{week.target.rationale}</p>
        </>
      )}
    </section>
  );
}
