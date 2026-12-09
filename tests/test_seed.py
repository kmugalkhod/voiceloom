"""scripts/seed.py (T-32): demo data for every mockup state, repeatable, health-checked against the app."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]


def _load_seed():
    spec = importlib.util.spec_from_file_location("voiceloom_seed", ROOT / "scripts" / "seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _status_by_title(store):
    return {r["title"]: r["status"] for r in store.fetch_all("SELECT title, status FROM generations")}


def test_seed_creates_every_mockup_state(settings, store, blobs, client, capsys):
    seed = _load_seed()
    out = seed.main(["http://127.0.0.1:7860", "--data", str(settings.data)], http=client)
    assert "API ok" in capsys.readouterr().out  # the optional health check reached the app fixture

    statuses = _status_by_title(store)
    assert statuses["Skerryvore – episode 1"] == "done"
    assert statuses["Release notes v0.9, read-through"] == "generating"
    assert statuses["Chapter 2 – The keepers’ log"] == "partial"
    assert statuses["Podcast intro, take B"] == "failed"
    assert statuses["Onboarding video – scene 3"] == "cancelled"
    assert statuses["Test: abbreviations (Dr., e.g., U.S.)"] == "queued"
    assert len(statuses) >= 8  # enough History rows

    voices = {v["name"]: v for v in store.list_voices() if v["kind"] == "cloned"}
    assert voices["Kunal – studio mic"]["status"] == "ready"
    assert voices["Kunal – laptop"]["status"] == "preparing"
    assert voices["Grandad reading"]["status"] == "failed" and voices["Grandad reading"]["error"]

    # Done segments have real, playable audio of the recorded duration.
    done = [s for s in store.list_segments(out["generations"][0]) if s["status"] == "done"]
    assert len(done) == 14
    info = sf.info(str(blobs.local_path(done[0]["audio_blob"])))
    assert abs(info.duration - done[0]["duration_s"]) < 0.01
    assert blobs.exists(f"voices/{voices['Kunal – studio mic']['id']}/ref.wav")

    # In-progress items have jobs, so a worker with VOICELOOM_FAKE_DELAY_S keeps them moving.
    kinds = [r["kind"] for r in store.fetch_all("SELECT kind FROM jobs WHERE status = 'queued'")]
    assert kinds.count("prepare_voice") == 1
    assert kinds.count("generate_segment") == 13 + 3  # release notes (1 generating + 12 queued) + abbreviations


def test_seed_is_repeatable_and_leaves_other_data_alone(settings, store):
    seed = _load_seed()
    mine, _ = store.insert_generation(title="My own narration", text="Mine.", voice_id="fake_a", segments=["Mine."])
    seed.main(["--data", str(settings.data), "--no-jobs"])
    seed.main(["--data", str(settings.data), "--no-jobs"])
    titles = [r["title"] for r in store.fetch_all("SELECT title FROM generations")]
    assert titles.count("Skerryvore – episode 1") == 1
    assert "My own narration" in titles and store.get_generation(mine["id"]) is not None
    assert len([v for v in store.list_voices() if v["kind"] == "cloned"]) == 3
    assert store.fetch_one("SELECT COUNT(*) AS n FROM jobs")["n"] == 0


def test_seed_without_a_running_api_still_seeds(settings, store, capsys):
    seed = _load_seed()
    seed.main(["http://127.0.0.1:9", "--data", str(settings.data), "--no-jobs"])
    assert "not reachable" in capsys.readouterr().out
    assert _status_by_title(store)["Skerryvore – episode 1"] == "done"
