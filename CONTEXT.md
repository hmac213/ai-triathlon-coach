# CONTEXT.md

Background for Claude Code on who this app is for and why it exists. Read this
alongside `SPEC.md`. The spec says what to build; this file says who it is for.

All athlete data is as of December 2026. Treat numbers as seed values for
`data/profile.json`, not as facts to hardcode in logic.

---

## 1. The project

**What:** an AI triathlon coach that plans training at the block level and
pushes back on bad ideas with reasons.

**Who it's for (v1.0):** one user, Henry. Later: serious triathletes who
can't afford a human coach.

**Success test:** would Henry use it to plan his real training, starting with
his VO2 block on Jan 4, 2027?

**Why it exists**

- Henry's #1 training problem is not knowing whether his blocks are
  structured right. Human coaches cost too much.
- AI training apps personalize the intake form, not the block structure.
  Macro changes (insert or reshape a 4–6 week block) are hard.
- Chat AI is a yes-man and inconsistent across chats. It can be steered
  anywhere, so it can't be trusted as a coach.

**Decisions already made**

- Blocks are the core planning object. Edits act on dates, so they can cross
  week and block boundaries.
- Templates plus parameters, with off-template requests composed from block
  attributes.
- Hard-rule violations never auto-fail. The critic rules on each one:
  EXCEPTION, LIFT, or FAIL. The athlete can override any ruling.
- v1.0 has its own barebones calendar UI: scroll weeks, select a workout. No
  completion tracking, no integrations.
- Stack: Next.js UI; core logic in Python (Google Python Style Guide) behind
  FastAPI.
- Henry's real plan lives on Intervals.icu. Never write to it. Integrations
  come later, starting with a sandbox account.
- Athletes don't want yet another data platform. Long term, the app should
  push into the tools they already use (Intervals.icu, Garmin).

---

## 2. The athlete

Henry, UCLA student (CS and Math), Waymo intern on simulation architecture.
Comfortable with power-duration modeling and data; wants reasoning, not just
prescriptions.

### History

| Date | Milestone |
| --- | --- |
| Feb 12, 2026 | Started running, no prior running background (~27 min 5K) |
| Apr 11, 2026 | First half marathon (~1:50) |
| May 2026 | Half marathon PR 1:43; Garmin VO2max 50 |
| After May 2026 | Added swimming |
| Late Jul 2026 | Added cycling |
| Oct 18, 2026 | Olympic-distance tri (ocean swim), rode 168 W with no power display |
| Dec 6, 2026 | First IRONMAN 70.3, La Quinta: 5:45 |

**La Quinta 70.3 (Dec 6, 2026):** swim 46:19, bike 2:49 (~160 W),
run ~1:58–1:59, transitions ~6 min each. Goals were 5:20 overall, 40 min swim,
175–180 W bike, 1:45 run. Aero position was better than expected.

### Current physiology (Dec 2026)

| Metric | Value | Notes |
| --- | --- | --- |
| Bike FTP | ~240 W (estimate) | Tests: 204 W early Sep, 227 W early Oct 2026. Indoor/outdoor gap possible, unconfirmed |
| Run threshold pace | ~7:40 /mi | Roughly flat since May; progress has slowed |
| Run threshold HR | 181–183 bpm | |
| Max HR | 200 bpm | |
| Swim CSS | ~2:07–2:09 /100 m | Re-testing mid-Dec 2026 as a baseline |
| Garmin run VO2max | 49 | 45 in Feb, 50 in May, 46 post-injury, 48 Oct |
| Weight / height | ~190 lb / 6'0"–6'1" | Weight cut paused due to low energy |

### Strengths and limiters

- **Run:** strongest discipline. Peak week 59 mi, several 50+ mi weeks.
- **Bike:** the identified limiter (newest sport). Currently feels limited by
  leg muscles more than aerobic capacity.
- **Swim:** weakest and least engaged. Sinking hips, asymmetric catch on the
  non-dominant arm, poor sighting in open water. Finds swimming boring and
  tends to cut swims short. Committed to not letting swimming slip in 2027.
- **Aerobic ceiling:** believes VO2max holds back his running. Wants to raise
  it quickly and is open to different approaches.

### Injury history and constraints

These matter for load rules, especially run ramp rate.

- Right hip pain mid-Jun 2026; ran through it ~1.5 weeks, then ~3 weeks off
  running. Rebuilt at 3–5 mi/week increments.
- Same hip pain in the left hip Sep 2026; returned Oct 4, 2026 pain-free.
  Both resolved with PEMF and hip strength work.
- Attributes past injuries mostly to too much intensity and too few runs per
  week for the mileage (e.g. 4 runs for 35 mi weeks).
- Right foot pain (outer underside), new in Dec 2026: flares unpredictably
  when walking, not while running.
- Significant arch collapse in the left foot when running.
- Does two leg strength sessions per week (started Dec 2026) for strength,
  stability, and injury prevention, not hypertrophy.

### Training setup and logistics

- Bike: Trek Speed Concept SLR 7 AXS, 160 mm cranks, Aeolus Pro 51 wheels.
  Pro bike fit planned for early Jan 2027.
- Trains mostly indoors on a Wahoo KICKR CORE 2 (with fan). Outdoor rides near
  UCLA, often Mandeville Canyon; avoids Sunset Blvd.
- On Mandeville climbs his easiest gear tops out ~8 mph, so he rides low
  cadence at moderate watts.
- Lives on a hill at school: runs start with ~1 mile downhill, which makes
  brick runs awkward.
- No bike access until Jan 4, 2027.

### Coaching preferences

- Dislikes RPE as a primary signal (inconsistent across people). Prefers
  power, pace, HR, and HR drift.
- Puts little weight on any single FTP number; cares about the trend.
- Default easy ride is ~60% FTP. Treats ~150 W as Z2 interval work, not
  baseline.
- Wants block-level control: in the driver's seat when he has a plan, the
  passenger seat when he doesn't.
- Wants every workout to have a clear purpose and explanation.
- Wants pushback with specific reasons, not agreement.

---

## 3. The 2027 season

| Date | Race | Priority | Intent |
| --- | --- | --- | --- |
| Feb 21, 2027 | Ventura Half Marathon | C | Fitness test at the end of the VO2 block |
| May 23, 2027 | IRONMAN 70.3 Northern California (hilly bike) | B | Mini taper; check sub-10 progress |
| Jul 2027 | SF Marathon | C | Steady long run, mini run-only taper |
| ~Oct 2027 | IRONMAN California (Sacramento) | A | First full Ironman, goal sub-10 |
| Late 2027 | La Quinta 70.3 or CIM | A (undecided) | Second A race |

**Season structure:** easy run and swim until Jan 4 → 6-week VO2 block to
Ventura → 70.3 build → Ironman build.

**IRONMAN California goals**

| | Swim | T1 | Bike | T2 | Run | Total |
| --- | --- | --- | --- | --- | --- | --- |
| Plan | 0:55 | | 5:00 | | 3:50 | ~10:00 (~15 min transitions) |
| A+ day | 0:50 | 0:05 | 4:55 | 0:05 | 3:40 | ~9:35 |

- Bike target 200 W. FTP goal 300 W by race day.
- Sees the bike as the biggest stretch; the run as very doable.

**Long-term ambitions:** sub-3 marathon, sub-6:00/mi half marathon, sub-4:15
70.3, sub-9 Ironman, eventually a 1:20–1:30 /100 m Ironman swim.

---

## 4. The VO2 block (eval 1 benchmark)

Henry's own plan. The coach's version is compared against it.

- **Dates:** starts Jan 4, 2027; 6 weeks, leading into Ventura (Feb 21).
- **Week 1 — test week:** 5K time trial and FTP test; keep a 2 h long ride
  and a 90 min long run.
- **Week 2:** front-loaded bike VO2, 4–5 bike VO2 sessions.
- **Week 3:** down week with a touch of run VO2.
- **Weeks 4–6:** one run VO2 and one bike VO2 session per week.
- **Weekly volume:** bike ~7–8 h, run 5–6 h, swim 2–3 h. The one VO2 run, VO2
  ride, and hard swim per week are the hard sessions inside that volume.
- **Swim return:** ~2 h/week for the first month, aiming for 4 swims/week,
  then gradually more volume.
- **Strength:** 2 leg sessions per week throughout.
- Expected to be his only dedicated VO2 block of 2027, with VO2 touches kept
  afterward.

**Other 2027 training goals:** build to 120 g carbs/hour on the bike, test
run carb limits, set electrolyte and caffeine timing, take nutrition in aero
with either hand, develop open-water skills (sighting).

---

## 5. Related ideas (out of scope for v1.0)

- **Race power model:** predict a narrow 70.3/Ironman bike power target from
  an FTP anchor plus the last 2–4 weeks of hardest efforts (power-duration
  curve), using HR and HR drift instead of RPE, with confidence bands. Also a
  metric for bike intensity that tracks remaining running potential.
- **Race prediction, pacing, nutrition, race strategy:** planned for v2.
