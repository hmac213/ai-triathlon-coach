"""M0: all data files validate against the schemas."""

from coach import blocks, library


def test_profile_validates(loaded):
    assert loaded.profile.thresholds.bike_ftp_w == 240
    assert loaded.profile.thresholds.swim_css_sec_per_100m == 128
    assert {r.priority for r in loaded.season.races} == {"A", "B", "C"}


def test_eight_templates(lib):
    assert set(lib.templates) == {
        "base",
        "build",
        "vo2_front_loaded",
        "vo2_even",
        "bike_strength",
        "swim_focus",
        "taper",
        "recovery",
    }


def test_about_thirty_library_workouts(lib):
    assert len(lib.workouts) >= 30
    for workout in lib.workouts.values():
        assert workout.purpose.strip()
        assert workout.description.strip()


def test_template_sessions_exist_in_library(lib):
    for template in lib.templates.values():
        weekly = template.week_key_sessions or []
        specs = [*template.key_session_specs, *(s for w in weekly for s in w)]
        for spec in specs:
            assert lib.of_kind(spec.sport, spec.kind), (template.id, spec)


def test_library_kinds_match_hardness(loaded, lib, ctx):
    from tests import conftest

    for source in lib.workouts.values():
        workout = conftest.make_workout(ctx, source.id, loaded.season.start)
        if source.sport == "strength":
            continue
        assert blocks.is_hard_kind(source.kind) == (
            workout.intensity == "hard"
        ), source.id


def test_seed_plan_validates(seed_plan):
    assert len(seed_plan.blocks) == 1
    assert len(seed_plan.workouts) > 80
    assert all(w.description for w in seed_plan.workouts)


def test_scaling_hits_target_duration(loaded, lib, ctx):
    source = lib.workouts["bike_endurance_z2"]
    workout = library.instantiate(
        source, loaded.season.start, ctx.athlete, ctx.rules, duration_min=95
    )
    assert workout.est_duration_min == 95
