import asyncio
from types import SimpleNamespace

import pytest

import card
import cks
import patterns
import server
from config import CirklonConfig


def ctx_for(tmp_path):
    lifespan = {"config": CirklonConfig(song_dir=str(tmp_path)), "engine": None}
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=lifespan))


def run(coro):
    return asyncio.run(coro)


def base_song():
    p = cks.pattern([cks.bar(["C 5", "E 5", "G 5", "C 6"])])
    return cks.song("T", {1: "USB1"}, {"p": p}, {"workscene": cks.scene({1: "p"}), "scene 1": cks.scene({1: "p"})})


def test_aux_values_set_their_flags():
    b = cks.bar(["C 5"] * 4, aux={"A": {1: 12, 3: -5}, "d": {2: 60}})
    assert b["aux_A_value"][:4] == [12, 0, -5, 0] and b["aux_A_flag"][:4] == [1, 0, 1, 0]
    assert b["aux_D_flag"][1] == 1


def test_unknown_aux_event_is_flagged_not_blocked():
    p = cks.pattern([cks.bar(["C 5"])], aux=["cc #74", "Rnd mask gate", "Made up event", "cc #1"])
    s = cks.song("T", {1: "USB1"}, {"p": p}, {"workscene": cks.scene({1: "p"}), "scene 1": cks.scene({1: "p"})})
    assert cks.validate(s) == []
    warn = cks.aux_warnings(s)
    assert len(warn) == 1 and "Made up event" in warn[0]


def test_ck_patterns_validate_and_give_notes():
    s = base_song()
    s["song_data"]["T"]["patterns"]["ck"] = {
        "type": "CK", "creator_track": 1, "saved": True, "last_step": 16, "bar_length": 1,
        "sig_tbase": " 16", "view_tbase": " 16",
        "event_list": [{"time": 48, "evt": "90", "d1": 38, "d2": 64, "dur": 6},
                       {"time": 0, "evt": "90", "d1": 36, "d2": 100, "dur": 6},
                       {"time": 96, "evt": "80", "d1": 36, "d2": 64, "dur": 6}],
    }
    s["song_data"]["T"]["scenes"]["workscene"]["pattern_assignments"]["track_1"] = "ck"
    assert cks.validate(s) == []
    assert cks.expected_notes(s, "workscene", 1) == [(36, 100), (38, 64)]


def test_edit_steps_and_bar_values():
    s = base_song()
    cks.edit_steps(s, "p", 1, {2: {"note": "D 5", "velo": 77}, 4: {"gate": 0}, 1: {"aux_B": 9}})
    cks.set_bar(s, "p", 1, last_step=3, tbase=8)
    b = s["song_data"]["T"]["patterns"]["p"]["bars"][0]
    assert b["note"][1] == "D 5" and b["velo"][1] == 77 and b["gate"][3] == 0
    assert b["aux_B_flag"][0] == 1 and b["last_step"] == 3 and b["tbase"] == "  8"
    assert cks.validate(s) == []


def test_copy_pattern_refuses_to_overwrite():
    a, b = base_song(), base_song()
    cks.copy_pattern(a, "p", b, "p2")
    assert "p2" in b["song_data"]["T"]["patterns"]
    with pytest.raises(ValueError):
        cks.copy_pattern(a, "p", b, "p2")


def test_euclid_hits_and_permute_keep_the_notes():
    assert sum(patterns.euclid(5, 16)) == 5 and len(patterns.euclid(5, 16)) == 16
    assert [int(x) for x in patterns.euclid(3, 8)] == [1, 0, 0, 1, 0, 0, 1, 0]
    shuffled = patterns.permute(["E 4", "G 4", "B 4", "D 5"], steps=4, mode="shuffle", seed=3)
    assert sorted(shuffled) == sorted(["E 4", "G 4", "B 4", "D 5"])
    assert patterns.permute(["E 4", "G 4", "B 4"], steps=4, mode="shuffle", seed=3) == \
        patterns.permute(["E 4", "G 4", "B 4"], steps=4, mode="shuffle", seed=3)


def test_generated_pattern_tool_writes_a_valid_song(tmp_path):
    ctx = ctx_for(tmp_path)
    run(server.song_create(ctx, "GEN", {"1": "RG DPO"}))
    out = run(server.song_add_generated_pattern(ctx, "GEN", "e", "euclid",
                                                {"notes": ["E 4", "G 4", "B 4"], "hits": 5, "steps": 13}))
    assert "13 steps" in out
    run(server.song_add_scene(ctx, "GEN", "workscene", {"1": "e"}))
    run(server.song_add_scene(ctx, "GEN", "scene 1", {"1": "e"}))
    song = cks.load(tmp_path / "GEN.CKS")
    assert cks.validate(song) == []
    assert len(cks.expected_notes(song, "workscene", 1)) == 5


def test_card_write_and_backup(tmp_path):
    fake_card = tmp_path / "CIRKLON"
    fake_card.mkdir()
    song_dir = tmp_path / "songs"
    cks.write(base_song(), song_dir.mkdir() or song_dir)
    done = card.write_files([song_dir / "T.CKS"], fake_card)
    assert done[0].read_text() == (song_dir / "T.CKS").read_text()
    dest, count = card.backup(fake_card, tmp_path / "backups")
    assert count == 1 and (dest / "T.CKS").exists() and (dest / "checksums.md5").exists()


def test_card_write_refuses_an_invalid_song(tmp_path, monkeypatch):
    ctx = ctx_for(tmp_path)
    run(server.song_create(ctx, "BAD", {"1": "USB1"}))   # no scenes yet
    monkeypatch.setattr(card, "find_card", lambda name=None: tmp_path)
    with pytest.raises(ValueError):
        run(server.card_write(ctx, ["BAD"]))
