"""QA for S-4 (T-10/T-11): script-split edge cases and pacing API edges beyond the developer's tests."""

from __future__ import annotations

import pytest

from voiceloom.text.split import split_script

AC9 = "The Ganga. It flows east.\nWhy?\n\nIt waits... and then it floods. Done."


@pytest.mark.parametrize(
    "text, expected",
    [
        ("", []),
        ("   \n\n  ", []),
        ("Hello", [("Hello", "end")]),
        ("Wait… what?", [("Wait…", "ellipsis"), ("what?", "end")]),
        ("Wait...what?", [("Wait...what?", "end")]),  # no whitespace after the ellipsis: not a break
        ("One.\r\n\r\nTwo.\rThree.", [("One.", "paragraph"), ("Two.", "line"), ("Three.", "end")]),
        ("So...\n\nNext.", [("So...", "paragraph"), ("Next.", "end")]),
        ("A... B... C.", [("A...", "ellipsis"), ("B...", "ellipsis"), ("C.", "end")]),
        ("Dr. Smith went to the U.S. in 2019. He left.", [("Dr. Smith went to the U.S. in 2019. He left.", "end")]),
    ],
)
def test_split_script_edges(text, expected):
    assert [(p.text, p.brk) for p in split_script(text)] == expected


def test_one_long_word_is_cut_into_clauses_of_at_most_300():
    pieces = split_script("x" * 650)
    assert [len(p.text) for p in pieces] == [300, 300, 50]
    assert [p.brk for p in pieces] == ["clause", "clause", "end"]


@pytest.mark.parametrize("pause_ms", [5000, 2001, -1])
def test_pause_ms_out_of_range_is_rejected(client, pause_ms):
    r = client.post("/api/generations", json={"text": AC9, "voice_id": "fake_a", "settings": {"pause_ms": pause_ms}})
    assert r.status_code == 422


@pytest.mark.parametrize("pause_ms", [0, 2000])
def test_pause_ms_bounds_are_accepted(client, pause_ms):
    r = client.post("/api/generations", json={"text": AC9, "voice_id": "fake_a", "settings": {"pause_ms": pause_ms}})
    assert r.status_code == 201
    segs = client.get(f"/api/generations/{r.json()['id']}").json()["segments"]
    assert [(s["brk"], s["pause_after_ms"]) for s in segs] == [
        ("line", pause_ms),
        ("paragraph", 900),
        ("ellipsis", 800),
        ("end", 0),
    ]


def test_edit_with_a_blank_line_is_not_re_split_and_line_kind_is_kept(client, settings, store, blobs, queue):
    from test_api_segments import drain

    gen = client.post("/api/generations", json={"text": AC9, "voice_id": "fake_a"}).json()
    drain(settings, store, blobs, queue)
    segs = client.get(f"/api/generations/{gen['id']}").json()["segments"]
    first, last = segs[0], segs[-1]
    # a `line` boundary is kept even when the edit ends in "?" (FR-18)
    r = client.patch(f"/api/generations/{gen['id']}/segments/{first['id']}", json={"text": "Does it flow east?"})
    assert r.status_code == 200
    r = client.patch(f"/api/generations/{gen['id']}/segments/{last['id']}", json={"text": "And then.\n\nIt floods?"})
    assert r.status_code == 200
    after = client.get(f"/api/generations/{gen['id']}").json()["segments"]
    assert len(after) == 4
    assert (after[0]["brk"], after[0]["pause_after_ms"]) == ("line", 350)
    assert (after[-1]["brk"], after[-1]["pause_after_ms"]) == ("end", 0)
