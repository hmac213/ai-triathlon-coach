"use client";

import type { WorkoutDetail } from "@/api/client";
import { SPORT_LABEL, minutes, shortDate } from "./format";

// The bar profile: width is duration, height is intensity. Both numbers
// come from the API.
function Bars({ detail }: { detail: WorkoutDetail }) {
  const total = detail.bars.reduce((sum, bar) => sum + bar.durationSec, 0);
  const peak = Math.max(1.2, ...detail.bars.map((bar) => bar.fraction));
  let x = 0;
  return (
    <svg className="bars" viewBox="0 0 400 80" preserveAspectRatio="none" role="img" aria-label="Interval profile">
      {detail.bars.map((bar, i) => {
        const width = (bar.durationSec / total) * 400;
        const height = Math.max(2, (bar.fraction / peak) * 80);
        const rect = (
          <rect
            key={i}
            x={x}
            y={80 - height}
            width={Math.max(width - 0.5, 0.5)}
            height={height}
            className={bar.hard ? "bar-hard" : `bar-${detail.workout.sport}`}
          />
        );
        x += width;
        return rect;
      })}
    </svg>
  );
}

export function WorkoutPanel({ detail, onClose }: { detail: WorkoutDetail; onClose: () => void }) {
  const workout = detail.workout;
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <div className={`sport-tag ${workout.sport}`}>{SPORT_LABEL[workout.sport]}</div>
          <h2>
            {workout.isKeySession && <span className="key">★ </span>}
            {workout.title}
          </h2>
          <div className="muted">
            {shortDate(workout.date)}
            {detail.blockName ? ` · ${detail.blockName}` : ""}
          </div>
        </div>
        <button className="plain" onClick={onClose} aria-label="Close">✕</button>
      </div>
      <div className="stats">
        <span><b>{minutes(workout.estDurationMin ?? 0)}</b> duration</span>
        <span><b>{Math.round(workout.estTss ?? 0)}</b> TSS</span>
        <span><b>{workout.intensity}</b></span>
        {workout.isKeySession && <span><b>key session</b></span>}
        {workout.locked && <span><b>🔒 locked</b></span>}
        {workout.missed && <span><b>missed</b></span>}
      </div>
      <h3>Purpose</h3>
      <p>{workout.purpose}</p>
      <h3>How and why</h3>
      <p>{workout.description}</p>
      <h3>Structure</h3>
      <Bars detail={detail} />
      <ol className="steps">
        {detail.steps.map((step, i) => (
          <li key={i} style={{ marginLeft: step.depth * 16 }} className={step.isRepeat ? "repeat" : ""}>
            {step.isRepeat ? (
              <b>{step.times} ×</b>
            ) : (
              <>
                <span className="step-length">{step.length}</span>
                <span className="step-target">{step.target}</span>
                {step.cadence && <span className="step-cadence">{step.cadence}</span>}
                {step.note && <span className="muted">{step.note}</span>}
              </>
            )}
          </li>
        ))}
      </ol>
      <p className="muted small">
        {workout.locked
          ? "Locked: the coach plans around it and cannot move or change it. Ask below to unlock it."
          : "Ask the coach below to change it, or to lock it in place."}
      </p>
    </section>
  );
}
