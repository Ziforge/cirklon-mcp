import copy
from pathlib import Path

import pytest

import cks

FIXTURE = Path(__file__).parent / "fixtures" / "RIG.CKS"


def small_song():
    p = cks.pattern([cks.bar(["C 5", "E 5", "G 5", "C 6"], velo=[40, 70, 100, 127] + [64] * 12)])
    sc = cks.scene({1: "rt"}, length=1)
    return cks.song("RTTEST", {1: "USB1"}, {"rt": p}, {"workscene": sc, "scene 1": dict(sc)})


def test_song_saved_by_the_cirklon_validates():
    assert cks.validate(cks.load(FIXTURE)) == []


def test_built_song_has_the_cirklons_keys():
    ref = next(iter(cks.load(FIXTURE)["song_data"].values()))
    mine = next(iter(small_song()["song_data"].values()))
    ref_p, my_p = next(iter(ref["patterns"].values())), mine["patterns"]["rt"]
    assert set(ref_p) == set(my_p)
    assert set(ref_p["bars"][0]) == set(my_p["bars"][0])
    assert cks.validate(small_song()) == []


def test_validate_catches_a_scene_pointing_at_a_missing_pattern():
    s = small_song()
    s["song_data"]["RTTEST"]["scenes"]["workscene"]["pattern_assignments"]["track_1"] = "nope"
    assert any("not in the song" in p for p in cks.validate(s))


def test_validate_catches_a_track_without_an_instrument():
    s = small_song()
    s["song_data"]["RTTEST"]["scenes"]["workscene"]["pattern_assignments"]["track_2"] = "rt"
    assert any("no instrument assignment" in p for p in cks.validate(s))


def test_validate_catches_short_step_arrays():
    s = small_song()
    s["song_data"]["RTTEST"]["patterns"]["rt"]["bars"][0]["velo"] = [100] * 8
    assert any("velo has 8 steps" in p for p in cks.validate(s))


def test_write_refuses_an_invalid_song(tmp_path):
    s = small_song()
    del s["song_data"]["RTTEST"]["scenes"]["workscene"]
    with pytest.raises(ValueError):
        cks.write(s, tmp_path)


def test_expected_notes_follow_gates_and_last_step():
    assert cks.expected_notes(small_song(), "workscene", 1) == [(60, 40), (64, 70), (67, 100), (72, 127)]


def test_compare_finds_rotation_and_octave_offset():
    expected = [(60, 40), (64, 70), (67, 100), (72, 127)]
    # capture starts on the third note, one octave up, and runs past one loop
    captured = [(79, 100), (84, 127), (72, 40), (76, 70), (79, 100)]
    r = cks.compare(expected, captured)
    assert r["ok"] and r["offset"] == 12 and r["rotation"] == 2


def test_compare_reports_a_wrong_velocity():
    expected = [(60, 40), (64, 70)]
    r = cks.compare(expected, [(60, 40), (64, 71)])
    assert not r["ok"] and "vel 71" in r["mismatches"][0]


def test_score_reads_the_cirklons_own_file():
    text = cks.score(cks.load(FIXTURE))
    assert "Scene 'workscene'" in text and "track_1" in text


def test_instrument_names_over_nine_characters_are_refused():
    s = small_song()
    s["song_data"]["RTTEST"]["instrument_assignments"]["track_1"]["output"] = "RG Spectra A"
    assert any("'RG Spectr'" in p for p in cks.validate(s))


def test_scene_numbers_skip_the_workscene():
    s = small_song()
    body = s["song_data"]["RTTEST"]
    body["scenes"]["intro"] = dict(body["scenes"]["workscene"])
    assert cks.scene_number(s, "scene 1") == 0 and cks.scene_number(s, "intro") == 1
