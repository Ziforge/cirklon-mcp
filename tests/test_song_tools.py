import asyncio
from types import SimpleNamespace

import pytest

import cks
import server
from config import CirklonConfig


def ctx_for(tmp_path):
    lifespan = {"config": CirklonConfig(song_dir=str(tmp_path)), "engine": None}
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=lifespan))


def run(coro):
    return asyncio.run(coro)


def test_build_a_song_with_the_tools(tmp_path):
    ctx = ctx_for(tmp_path)
    run(server.song_create(ctx, "DRONE", {"1": "RG DPO", "2": "RG Spectra A"}))
    run(server.song_add_pattern(ctx, "DRONE", "mel", [{"notes": ["E 4", "G 4", None, "B 4"], "velo": 90}]))
    run(server.song_add_pattern(ctx, "DRONE", "pad", [{"notes": ["E 3"], "last_step": 13}], creator_track=2))
    run(server.song_add_scene(ctx, "DRONE", "workscene", {"1": "mel", "2": "pad"}, length=8, mutes=[2]))
    run(server.song_add_scene(ctx, "DRONE", "scene 1", {"1": "mel", "2": "pad"}, length=8, mutes=[2]))

    assert "valid" in run(server.song_validate(ctx, "DRONE"))
    song = cks.load(tmp_path / "DRONE.CKS")
    assert cks.validate(song) == []
    assert cks.expected_notes(song, "workscene", 1) == [(52, 90), (55, 90), (59, 90)]
    assert "(muted)" in run(server.song_read(ctx, "DRONE"))


def test_add_scene_reports_a_missing_pattern(tmp_path):
    ctx = ctx_for(tmp_path)
    run(server.song_create(ctx, "X", {"1": "USB1"}))
    out = run(server.song_add_scene(ctx, "X", "workscene", {"1": "nothing"}))
    assert "not in the song" in out


def test_pattern_names_do_not_collide_silently(tmp_path):
    ctx = ctx_for(tmp_path)
    run(server.song_create(ctx, "X", {"1": "USB1"}))
    run(server.song_add_pattern(ctx, "X", "a", [{"notes": ["C 5"]}]))
    with pytest.raises(ValueError):
        run(server.song_add_pattern(ctx, "X", "a", [{"notes": ["D 5"]}]))
