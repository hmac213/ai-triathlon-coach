"use client";

import { useEffect, useRef } from "react";
import type { PlanView, WeekView } from "@/api/client";
import { minutes, parseDate } from "./format";
import type { Info } from "./InfoPanel";

const BLOCK_COLORS = ["#2563eb", "#b45309", "#0f766e", "#7c3aed", "#be123c", "#4d7c0f"];
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

type Props = {
  plan: PlanView;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onInfo: (info: Info) => void;
};

function Totals({ week }: { week: WeekView }) {
  if (week.tier === 3 || week.tss === 0) return <div className="totals muted">-</div>;
  const hours = week.hours;
  return (
    <div className="totals">
      <div className="totals-hours">
        <span className="swim-text">S {hours.swim?.toFixed(1)}</span>
        <span className="bike-text">B {hours.bike?.toFixed(1)}</span>
        <span className="run-text">R {hours.run?.toFixed(1)}</span>
        <span className="strength-text">St {hours.strength?.toFixed(1)}</span>
      </div>
      <div>
        <b>{week.totalHours.toFixed(1)} h</b> · TSS <b>{week.tss}</b>
        {week.target && <span className="target-mark" title={week.target.rationale}> target</span>}
      </div>
      {week.target && <div className="muted">{week.weekType} week</div>}
      <div className="muted">
        CTL {week.ctl ?? "-"}
        {week.ctlRamp != null && (
          <span> ({week.ctlRamp > 0 ? "+" : ""}{week.ctlRamp})</span>
        )}{" "}
        · TSB {week.tsb ?? "-"}
      </div>
    </div>
  );
}

export function Calendar({ plan, selectedId, onSelect, onInfo }: Props) {
  const currentRow = useRef<HTMLDivElement | null>(null);
  const scrolled = useRef(false);

  // Open on the current week, once.
  useEffect(() => {
    if (!scrolled.current && currentRow.current) {
      currentRow.current.scrollIntoView({ block: "start" });
      scrolled.current = true;
    }
  }, [plan]);

  const colorOf = new Map(
    plan.blocks.map((block, i) => [block.id, BLOCK_COLORS[i % BLOCK_COLORS.length]]),
  );

  return (
    <div className="calendar">
      <div className="week header-row">
        <div className="band-head">Block</div>
        {DAY_NAMES.map((name) => (
          <div key={name} className="day-head">{name}</div>
        ))}
        <div className="totals-head">Week totals</div>
      </div>
      {plan.weeks.map((week) => {
        const color = week.blockId ? colorOf.get(week.blockId) : undefined;
        const flags = (week.milestones ?? []).filter((milestone) => !milestone.raceName);
        return (
          <div
            key={week.weekStart}
            className={`week tier${week.tier ?? 1}${week.isCurrent ? " current" : ""}`}
            ref={week.isCurrent ? currentRow : undefined}
          >
            <div
              className="band"
              style={color ? { borderLeftColor: color, background: `${color}14` } : undefined}
            >
              {week.blockName && (
                <>
                  <div className="band-name" style={{ color }}>{week.blockName}</div>
                  <div className="muted">
                    {week.blockPurpose} · wk {week.weekOfBlock} · {week.pattern}
                  </div>
                </>
              )}
              {flags.map((milestone) => (
                <button key={milestone.id} className="flag" onClick={() => onInfo({ kind: "milestone", milestone })} title={milestone.rationale}>
                  ⚑ {milestone.title}
                </button>
              ))}
            </div>
            {week.days.map((day) => {
              const date = parseDate(day.date);
              const isToday = day.date === plan.today;
              const label =
                date.getDate() === 1 || date.getDay() === 1
                  ? date.toLocaleDateString("en-US", { month: "short", day: "numeric" })
                  : String(date.getDate());
              return (
                <div key={day.date} className={`day${isToday ? " today" : ""}`}>
                  <div className="day-date">{label}</div>
                  {day.races.map((race) => (
                    <div key={race.name} className={`race race-${race.priority}`} title={race.intent}>
                      <b>{race.priority}</b> {race.name}
                    </div>
                  ))}
                  {(day.milestones ?? [])
                    .filter((milestone) => !milestone.raceName)
                    .map((milestone) => (
                      <button key={milestone.id} className="flag" onClick={() => onInfo({ kind: "milestone", milestone })} title={milestone.rationale}>
                        ⚑ {milestone.title}
                      </button>
                    ))}
                  {day.workouts.map((workout) => (
                    <button
                      key={workout.id}
                      className={`chip ${workout.sport}${workout.id === selectedId ? " selected" : ""}${workout.intensity === "hard" ? " hard" : ""}${workout.missed ? " missed" : ""}`}
                      onClick={() => onSelect(workout.id)}
                      title={`${workout.title} · TSS ${Math.round(workout.estTss)}${workout.locked ? " · locked" : ""}${workout.missed ? " · missed" : ""}`}
                    >
                      <span className="chip-title">
                        {workout.locked && <span aria-label="Locked">🔒 </span>}
                        {workout.isKeySession && <span className="key" aria-label="Key session">★ </span>}
                        {workout.title}
                      </span>
                      <span className="chip-min">{minutes(workout.estDurationMin)}</span>
                    </button>
                  ))}
                  {(day.sketches ?? []).map((sketch, i) => (
                    <button
                      key={i}
                      className={`chip sketch ${sketch.sport}`}
                      onClick={() => onInfo({ kind: "sketch", sketch, week })}
                      title={`Sketch: ${sketch.intensity}. Written in full when this week is two weeks out.`}
                    >
                      <span className="chip-title">{sketch.title || sketch.kind}</span>
                      <span className="chip-min">{minutes(sketch.durationMin)}</span>
                    </button>
                  ))}
                </div>
              );
            })}
            <Totals week={week} />
          </div>
        );
      })}
    </div>
  );
}
