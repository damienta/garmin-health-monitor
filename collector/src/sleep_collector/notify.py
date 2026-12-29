"""The one Discord message a day, sent by the first run that sees last night's sleep.

Discord webhooks take a JSON body with a ``content`` string. The webhook URL is a
secret (anyone with it can post to the channel), so it only lives in GitHub secrets.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import requests

from .parse import Activity, Day, Night
from .recovery import Recovery


def _hm(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    h, m = divmod(round(seconds / 60), 60)
    return f"{h}h{m:02d}m"


def _day(iso: str) -> str:
    """'2026-10-06' -> 'Tue 6 Oct'."""
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}"


def _clock(ts: int, tz_offset_min: int) -> str:
    return f"{datetime.fromtimestamp(ts + tz_offset_min * 60, UTC):%H:%M}"


def night_message(night: Night) -> str:
    """Summary of last night. Missing values are skipped."""
    score = night.score if night.score is not None else "?"
    lines = [
        f"😴 **Last night** ({_day(night.date)})",
        f"Score **{score}** · {_hm(night.duration_s)} asleep "
        f"({_clock(night.start_ts, night.tz_offset_min)} to "
        f"{_clock(night.end_ts, night.tz_offset_min)})",
        f"Deep {_hm(night.deep_s)} · REM {_hm(night.rem_s)} · "
        f"Light {_hm(night.light_s)} · Awake {_hm(night.awake_s)}",
    ]
    vitals = []
    if night.hrv_avg is not None:
        vitals.append(f"HRV {night.hrv_avg:g} ms")
    if night.resting_hr is not None:
        vitals.append(f"Resting HR {night.resting_hr} bpm")
    if vitals:
        lines.append(" · ".join(vitals))
    extras = []
    if night.body_battery_change is not None:
        extras.append(f"Recharge {night.body_battery_change:+d}")
    if night.respiration_avg is not None:
        extras.append(f"Breathing {night.respiration_avg:g} a minute")
    if night.stress_avg is not None:
        extras.append(f"Sleep stress {night.stress_avg:.0f}")
    if night.awake_count is not None:
        extras.append(f"Woke {night.awake_count} time{'' if night.awake_count == 1 else 's'}")
    if extras:
        lines.append(" · ".join(extras))
    return "\n".join(lines)


def day_line(day: Day) -> str:
    """'👟 Tue 6 Oct: 9,412 steps · 7.1 km · stress 31 · ...'. Missing values skipped."""
    parts = []
    if day.steps is not None:
        parts.append(f"{day.steps:,} steps")
    if day.distance_m is not None:
        parts.append(f"{day.distance_m / 1000:.1f} km")
    if day.active_kcal is not None:
        parts.append(f"{day.active_kcal:,} active kcal")
    if day.stress_avg is not None:
        parts.append(f"stress {day.stress_avg}")
    if day.bb_low is not None and day.bb_high is not None:
        parts.append(f"Body Battery {day.bb_low}-{day.bb_high}")
    return f"👟 {_day(day.date)}: " + (" · ".join(parts) or "no activity data")


def workout_line(a: Activity) -> str:
    """'🏃 Morning Run: 0h32m · 5.2 km · 151 bpm'. Missing values skipped."""
    parts = [_hm(a.duration_s)] if a.duration_s is not None else []
    if a.distance_m:
        parts.append(f"{a.distance_m / 1000:.1f} km")
    if a.avg_hr is not None:
        parts.append(f"{a.avg_hr} bpm")
    return f"🏃 {a.name or a.type or 'Workout'}: " + (" · ".join(parts) or "no details")


_LIGHT = {
    "green": "🟢 **Recovery: all clear**",
    "yellow": "🟠 **Recovery: worth watching**",
    "red": "🔴 **Recovery: take it easy today**",
}


def recovery_line(r: Recovery) -> str | None:
    """'🟢 Recovery: all clear (HRV 42 ms, normal 41 · resting HR 55, normal 56)'."""
    if r.level not in _LIGHT:
        return None
    bits = []
    if r.hrv is not None and r.hrv_normal is not None:
        bits.append(f"HRV {r.hrv:.0f} ms, normal {r.hrv_normal:.0f}")
    if r.rhr is not None and r.rhr_normal is not None:
        bits.append(f"resting HR {r.rhr:.0f}, normal {r.rhr_normal:.0f}")
    return _LIGHT[r.level] + (f" ({' · '.join(bits)})" if bits else "")


def note_lines(note: dict) -> str | None:
    """The AI morning note: the headline in bold, then each thing to do today as a bullet."""
    headline = str(note.get("headline") or "").strip()
    actions = [str(a).strip() for a in note.get("do_today") or [] if str(a).strip()]
    if not headline and not actions:
        return None
    lines = [f"📝 **{headline}**"] if headline else []
    lines += [f"• {a}" for a in actions]
    return "\n".join(lines)


def post_discord(webhook_url: str, content: str) -> None:
    r = requests.post(webhook_url, json={"content": content}, timeout=10)
    r.raise_for_status()
