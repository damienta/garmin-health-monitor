"""Discord morning message: wording, and that it never breaks the daily run."""

import json

import pytest
from conftest import FIXTURES, access_token, write_tokens

from sleep_collector import cli, garmin, notify, push
from sleep_collector.parse import parse_activity, parse_sleep

NIGHT = parse_sleep(json.loads((FIXTURES / "sleep_synthetic.json").read_text()))


def test_message_for_the_expected_night():
    msg = notify.night_message(NIGHT)
    assert msg.splitlines()[0] == "😴 **Last night** (Wed 30 Sep)"
    assert f"Score **{NIGHT.score}** · 7h20m asleep (" in msg
    assert "Deep 1h30m · REM 1h50m · Light 4h00m · Awake 0h20m" in msg
    assert "Recharge " in msg and "Breathing " in msg and "Sleep stress " in msg


def test_times_are_local():
    # 22:30 to 06:00 UTC, one hour ahead in summer.
    night = NIGHT.model_copy(
        update={"start_ts": 1790721000, "end_ts": 1790748000, "tz_offset_min": 60}
    )
    assert "(23:30 to 07:00)" in notify.night_message(night)


def test_message_skips_missing_vitals():
    night = NIGHT.model_copy(update={"hrv_avg": None, "resting_hr": None})
    msg = notify.night_message(night)
    assert "HRV" not in msg and "Resting HR" not in msg


@pytest.fixture
def run_env(fake_garmin, token_path, monkeypatch):
    monkeypatch.setattr(push, "push", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(push, "get_vitals", lambda *a, **k: [])
    monkeypatch.setattr(push, "write_note", lambda *a, **k: {})
    monkeypatch.setenv("INGEST_URL", "https://worker.test")
    monkeypatch.setenv("INGEST_TOKEN", "t")
    monkeypatch.setattr(garmin, "REQUEST_GAP_S", 0)
    # "Today" is 30 Sep, the morning the fixture's night ended.
    monkeypatch.setattr(garmin, "fetch_range", lambda *a: {"2026-09-30": fake_garmin.sleep_payload})
    stats = {**fake_garmin.stats_payload, "calendarDate": "2026-09-29"}
    monkeypatch.setattr(garmin, "fetch_stats_range", lambda *a: {"2026-09-29": stats})
    write_tokens(token_path, access_token(3600))
    return ["--tokenstore", str(token_path), "run", "--days", "2"]


def test_run_posts_to_discord_when_configured(run_env, monkeypatch):
    posts = []
    monkeypatch.setattr(notify, "post_discord", lambda url, content: posts.append((url, content)))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    assert cli.main(run_env) == 0
    ((url, content),) = posts
    assert url == "https://discord.test/hook" and "Last night" in content
    assert "👟" in content and "9,412 steps" in content


def test_only_the_first_run_to_see_the_night_posts(run_env, monkeypatch):
    monkeypatch.setattr(push, "get_vitals", lambda *a, **k: [{"date": "2026-09-30"}])
    monkeypatch.setattr(push, "write_note", lambda *a: pytest.fail("the note is already written"))
    monkeypatch.setattr(notify, "post_discord", lambda *a: pytest.fail("already sent today"))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    assert cli.main(run_env) == 0


def test_no_message_before_you_wake_up(run_env, fake_garmin, monkeypatch):
    # It's 1 Oct, but Garmin's newest night is still 30 Sep.
    raw = {
        "2026-09-30": fake_garmin.sleep_payload,
        "2026-10-01": {"dailySleepDTO": {"calendarDate": "2026-10-01"}},
    }
    monkeypatch.setattr(garmin, "fetch_range", lambda *a: raw)
    monkeypatch.setattr(notify, "post_discord", lambda *a: pytest.fail("not awake yet"))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    assert cli.main(run_env) == 0


def test_quiet_run_does_not_force_a_token_refresh(run_env, fake_garmin):
    assert cli.main([*run_env, "--quiet"]) == 0
    assert fake_garmin.refresh_calls == 0


def test_workout_line(fake_garmin):
    run = parse_activity(fake_garmin.activities_payload[0])
    assert notify.workout_line(run).startswith(f"🏃 {run.name}: ")
    bare = run.model_copy(update={"duration_s": None, "distance_m": None, "avg_hr": None})
    assert notify.workout_line(bare).endswith("no details")


def test_run_skips_discord_when_not_configured(run_env, monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    monkeypatch.setattr(notify, "post_discord", lambda *a: pytest.fail("should not post"))
    assert cli.main(run_env) == 0


def test_discord_failure_does_not_fail_the_run(run_env, monkeypatch, capsys):
    def boom(url, content):
        raise RuntimeError(f"cannot reach {url}")

    monkeypatch.setattr(notify, "post_discord", boom)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/secret-hook")
    assert cli.main(run_env) == 0
    err = capsys.readouterr().err
    assert "Discord message not sent: RuntimeError" in err
    assert "secret-hook" not in err


def test_run_adds_the_recovery_light(run_env, monkeypatch):
    # 30 steady nights up to and including the fixture's night (30 Sep).
    steady = {"hrv_avg": NIGHT.hrv_avg, "resting_hr": NIGHT.resting_hr}
    history = [{"date": f"2026-09-{i:02d}", **steady} for i in range(1, 31)]
    # The Worker only has today's night after this run has pushed it.
    answers = iter([history[:-1], history])
    monkeypatch.setattr(push, "get_vitals", lambda *a, **k: next(answers))
    posts = []
    monkeypatch.setattr(notify, "post_discord", lambda url, content: posts.append(content))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    assert cli.main(run_env) == 0
    assert "🟢 **Recovery: all clear**" in posts[0]


def test_recovery_failure_does_not_block_the_message(run_env, monkeypatch, capsys):
    def boom(*a, **k):
        raise ConnectionError("worker down")

    monkeypatch.setattr(push, "get_vitals", boom)
    posts = []
    monkeypatch.setattr(notify, "post_discord", lambda url, content: posts.append(content))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    assert cli.main(run_env) == 0
    assert "Last night" in posts[0] and "Recovery" not in posts[0]
    assert "recovery light skipped: ConnectionError" in capsys.readouterr().err


NOTE = {
    "date": "2026-09-30",
    "headline": "Well recovered, a good day to train.",
    "do_today": ["Do your planned workout.", "Be asleep by 23:30 tonight."],
    "why": "HRV is above your usual.",
}


def test_note_lines():
    assert notify.note_lines(NOTE) == (
        "📝 **Well recovered, a good day to train.**\n"
        "• Do your planned workout.\n"
        "• Be asleep by 23:30 tonight."
    )
    assert notify.note_lines({"headline": "", "do_today": []}) is None


def test_run_adds_the_ai_note(run_env, monkeypatch):
    monkeypatch.setattr(push, "write_note", lambda url, token, date: {**NOTE, "date": date})
    posts = []
    monkeypatch.setattr(notify, "post_discord", lambda url, content: posts.append(content))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    assert cli.main(run_env) == 0
    assert "📝 **Well recovered, a good day to train.**" in posts[0]
    assert "• Be asleep by 23:30 tonight." in posts[0]


def test_message_still_posts_without_a_note(run_env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("AI down")

    monkeypatch.setattr(push, "write_note", boom)
    posts = []
    monkeypatch.setattr(notify, "post_discord", lambda url, content: posts.append(content))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    assert cli.main(run_env) == 0
    assert "Last night" in posts[0] and "📝" not in posts[0]
