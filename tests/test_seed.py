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
    from voiceloom.config import mark_dev_data

    seed = _load_seed()
    mark_dev_data(settings.data)  # a dev/QA folder (the devserver marks its own) with someone's narration in it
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


def test_seed_refuses_the_user_library(tmp_path, monkeypatch, capsys):
    import pytest

    from voiceloom.config import user_library

    seed = _load_seed()
    fake_home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(fake_home))  # Path.home(): the "library" is a temp folder in this test
    library = user_library()
    assert str(library).startswith(str(fake_home))
    for argv, env in ((["--data", str(library)], None), ([], str(library))):
        if env:
            monkeypatch.setenv("VOICELOOM_DATA", env)
        with pytest.raises(SystemExit) as exc:
            seed.main(argv)
        assert exc.value.code == 2
        assert "refusing to write demo data into your real Voiceloom library" in capsys.readouterr().err
    assert not (library / "voiceloom.db").exists()

    seed.main(["--data", str(library), "--no-jobs", "--i-really-mean-the-user-library"])
    assert (library / "voiceloom.db").exists()


def test_seed_default_is_the_devserver_data_dir(monkeypatch):
    from voiceloom.config import dev_data_dir, is_user_library

    seed = _load_seed()
    monkeypatch.delenv("VOICELOOM_DATA", raising=False)
    assert seed.resolve_data(None) == dev_data_dir() == ROOT / "data"
    assert not is_user_library(seed.resolve_data(None))
    assert seed.resolve_data(None, {"VOICELOOM_DATA": "/tmp/x"}) == Path("/tmp/x")
    assert seed.resolve_data(Path("d"), {"VOICELOOM_DATA": "/tmp/x"}) == Path("d")


def test_seed_refuses_an_unmarked_folder_with_data_unless_forced(settings, store, capsys):
    import pytest

    seed = _load_seed()
    store.insert_generation(title="Real work", text="Mine.", voice_id="fake_a", segments=["Mine."])
    with pytest.raises(SystemExit) as exc:
        seed.main(["--data", str(settings.data), "--no-jobs"])
    assert exc.value.code == 2 and "not marked as dev data" in capsys.readouterr().err
    assert "Skerryvore – episode 1" not in _status_by_title(store)

    seed.main(["--data", str(settings.data), "--no-jobs", "--force"])
    assert _status_by_title(store)["Skerryvore – episode 1"] == "done"
    assert (settings.data / ".voiceloom-dev").exists()  # marked now: later runs need no --force
    seed.main(["--data", str(settings.data), "--no-jobs"])


def test_user_library_reached_through_a_symlink_is_still_refused(tmp_path, monkeypatch, capsys):
    import pytest

    from voiceloom.config import is_user_library, user_library

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    library = user_library()
    library.mkdir(parents=True)
    link = tmp_path / "innocent-looking"
    link.symlink_to(library)
    alias = tmp_path / "alias"
    alias.mkdir()
    (alias / "lib").symlink_to(library)
    assert is_user_library(link) and is_user_library(alias / "lib")
    assert not is_user_library(tmp_path / "elsewhere")
    other_case = Path(str(library).swapcase())
    if other_case.exists():  # a case-insensitive volume (the macOS default): same folder, different spelling
        assert is_user_library(other_case)
    seed = _load_seed()
    with pytest.raises(SystemExit) as exc:
        seed.main(["--data", str(link), "--no-jobs"])
    assert exc.value.code == 2 and "real Voiceloom library" in capsys.readouterr().err


def test_foreign_data_check_handles_uri_special_characters_in_the_path(tmp_path):
    from voiceloom.store.sqlite import SqliteMetadataStore

    seed = _load_seed()
    odd = tmp_path / "data?mode=rwc#100%"
    odd.mkdir()
    st = SqliteMetadataStore(odd / "voiceloom.db")
    st.init_schema()
    st.insert_generation(title="Real work", text="Mine.", voice_id="fake_a", segments=["Mine."])
    st.close()
    assert seed.foreign_data(odd) is True
    assert not (tmp_path / "data").exists()  # the path was not cut at `?` or `#`
