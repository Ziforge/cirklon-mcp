from pathlib import Path

import pytest

import cvio

FIXTURE = Path(__file__).parent / "fixtures" / "CVIO.CKC"   # saved by a Cirklon 2, 06-12-2026


def test_riga_layout_uses_only_the_units_keys():
    base = cvio.load(FIXTURE)
    cfg = cvio.build(base, cvio.RIGA_CVS, cvio.RIGA_GATES)
    b, c = base["cvio_config"], cfg["cvio_config"]
    assert set(b) == set(c)
    for key in b:
        if key.startswith("cv_") or c[key]["mode"] == "gate":
            assert set(b[key]) == set(c[key]), key
        else:   # clock gates carry ppqn in place of cv_num, as the unit writes them
            assert set(c[key]) == {"mode", "ppqn", "type"}, key


def test_cc_output_and_following_gate():
    cfg = cvio.build(cvio.load(FIXTURE), {5: dict(channel=1, note=0, ctrl=100, ctrl_num=16)}, {4: 9})
    cv5 = cfg["cvio_config"]["cv_5"]
    assert (cv5["channel"], cv5["note_amount"], cv5["ctrl_amount"], cv5["ctrl"]) == (1, 0, 100, 16)
    assert cfg["cvio_config"]["gate_4"] == {"mode": "gate", "cv_num": 9, "type": "norm"}


def test_bad_law_is_refused():
    with pytest.raises(ValueError):
        cvio.build(cvio.load(FIXTURE), {1: dict(channel=1, law="volts")}, {})


def test_base_file_is_not_modified():
    base = cvio.load(FIXTURE)
    before = repr(base)
    cvio.build(base, cvio.RIGA_CVS, cvio.RIGA_GATES)
    assert repr(base) == before


CLOCKS = Path(__file__).parent / "fixtures" / "CVIO_riga_clocks.CKC"   # Riga layout + clocks set on the unit


def test_generated_gates_match_what_the_unit_saved():
    # The unit-saved file has the first Riga layout; gates are unchanged since, so they must match exactly.
    cfg = cvio.build(cvio.load(FIXTURE), cvio.RIGA_CVS, cvio.RIGA_GATES)["cvio_config"]
    saved = cvio.load(CLOCKS)["cvio_config"]
    for g in range(1, 9):
        assert cfg[f"gate_{g}"] == saved[f"gate_{g}"]


def test_morphagene_pitch_and_slide():
    cfg = cvio.build(cvio.load(FIXTURE), cvio.RIGA_CVS, cvio.RIGA_GATES)["cvio_config"]
    assert (cfg["cv_12"]["channel"], cfg["cv_12"]["note_amount"], cfg["cv_12"]["ctrl_amount"]) == (6, 100, 0)
    assert (cfg["cv_6"]["channel"], cfg["cv_6"]["ctrl"], cfg["cv_6"]["ctrl_amount"]) == (6, 21, 100)


def test_run_is_refused_until_seen():
    with pytest.raises(ValueError):
        cvio.build(cvio.load(FIXTURE), {}, {6: {"clock": "run"}})
