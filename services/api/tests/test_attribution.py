"""Credit a provider asks for wherever its data goes (its brand, and the device when the
provider names it), and plain words on where workouts are sent."""

from __future__ import annotations

from datetime import UTC, datetime

from app.coach.my_data import credited
from app.coach.sync_jobs import SyncJob
from app.data.observation import activity_to_observations
from app.models import ActivityKind, ActivitySummary


def _workout(provider: str, ext: str, device: str | None = None) -> ActivitySummary:
    start = datetime(2026, 12, 8, 18, tzinfo=UTC)
    return ActivitySummary(provider=provider, external_id=ext, start=start, day=start.date(),
                           kind=ActivityKind.cardio, name="Run", duration_seconds=1800, device=device)


def test_the_download_credits_the_brand_and_device_next_to_each_record():
    rows = [o for a in (_workout("garmin", "g1", "Forerunner 965"), _workout("garmin", "g2"),
                        _workout("garmin", "g3", "Garmin Venu 3"), _workout("health_connect", "h1"))
            for o in activity_to_observations(a, "u")]
    out = {r["external_id"]: r for r in credited(rows, {"garmin": "Garmin"})}
    assert out["g1"]["attribution"] == "Garmin Forerunner 965"
    assert out["g1"]["payload"]["device"] == "Forerunner 965"
    assert out["g2"]["attribution"] == "Garmin"
    assert out["g3"]["attribution"] == "Garmin Venu 3"  # never "Garmin Garmin Venu 3"
    assert "attribution" not in out["h1"]  # nobody asked for credit


def test_sending_names_the_account_workouts_go_to_not_a_watch():
    push = SyncJob.create("push", "u", target="Garmin Connect™")
    assert push.stages[0].label == "Send workouts to Garmin Connect™"
    assert push.to_dict()["target"] == "Garmin Connect™"
    sync = SyncJob.create("sync", "u", send=True, target="Garmin Connect™")
    assert sync.stages[-1].label == "Update workouts in Garmin Connect™"
    assert not any("watch" in s.label for s in push.stages + sync.stages)
