"use client";

import { useEffect, useRef } from "react";
import type { PlanView, WeekView } from "@/api/client";
import { minutes, parseDate } from "./format";

const BLOCK_COLORS = ["#2563eb", "#b45309", "#0f766e", "#7c3aed", "#be123c", "#4d7c0f"];
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

type Props = {
  plan: PlanView;
  selectedId: string | null;
  onSelect: (id: string) => void;
};

function Totals({ week }: { week: WeekView }) {
  if (week.tss === 0) return <div className="totals muted">-</div>;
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
      </div>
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

export function Calendar({ plan, selectedId, onSelect }: Props) {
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
        return (
          <div
            key={week.weekStart}
            className={`week${week.isCurrent ? " current" : ""}`}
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
                  {day.workouts.map((workout) => (
                    <button
                      key={workout.id}
                      className={`chip ${workout.sport}${workout.id === selectedId ? " selected" : ""}${workout.intensity === "hard" ? " hard" : ""}`}
                      onClick={() => onSelect(workout.id)}
                      title={`${workout.title} · TSS ${Math.round(workout.estTss)}`}
                    >
                      <span className="chip-title">
                        {workout.isKeySession && <span className="key" aria-label="Key session">★ </span>}
                        {workout.title}
                      </span>
                      <span className="chip-min">{minutes(workout.estDurationMin)}</span>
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
