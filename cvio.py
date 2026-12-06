"""Build CVIO config files (.CKC) from one the Cirklon saved.

Only fields and spellings present in a unit-saved file are written. Gate
clock modes (ppqn, run, rst) and channel-following gates ("chan") are not in
the factory file, so they are refused until a saved file shows their spelling.
"""

import copy
import json
from pathlib import Path

import cks

LAWS = {"V/oct", "Hz/V", "gate", "env"}           # manual ch. 8
SLIDES = {"off", "a-lin", "a-exp", "lin", "exp"}  # manual ch. 8
GATE_TYPES = {"norm", "S-trig", "inverse"}        # manual ch. 8


def load(path):
    data = json.loads(Path(path).read_text())
    if "cvio_config" not in data:
        raise ValueError(f"{path} is not a CVIO config file")
    return data


def set_cv(cfg, output, channel, note=100, velo=0, ctrl=0, ctrl_num=1, law="V/oct",
           base_note=None, top_note=None, slide="off", slide_rate=0):
    """One CV output: note / velocity / CC amounts in percent, as on the CVIO page."""
    if not 1 <= output <= 16:
        raise ValueError("CV output must be 1-16")
    if law not in LAWS or slide not in SLIDES:
        raise ValueError(f"law must be one of {sorted(LAWS)}, slide one of {sorted(SLIDES)}")
    cv = cfg["cvio_config"][f"cv_{output}"]
    cv.update({"channel": channel, "ctrl": ctrl_num, "law": law, "note_amount": note,
               "velo_amount": velo, "ctrl_amount": ctrl, "slide_mode": slide, "slide_rate": slide_rate})
    for key, value in (("base_note", base_note), ("top_note", top_note)):
        if value is not None:
            cv[key] = value
    return cfg


def set_gate_follow(cfg, gate, cv_num, gate_type="norm"):
    """Gate output that opens with notes on a CV output's channel and range."""
    if not 1 <= gate <= 8 or not 1 <= cv_num <= 16:
        raise ValueError("gate must be 1-8 and cv_num 1-16")
    if gate_type not in GATE_TYPES:
        raise ValueError(f"type must be one of {sorted(GATE_TYPES)}")
    cfg["cvio_config"][f"gate_{gate}"] = {"mode": "gate", "cv_num": cv_num, "type": gate_type}
    return cfg


def build(base, cvs, gates):
    """cvs: {output: kwargs for set_cv}; gates: {gate: cv_num}. Unlisted outputs keep the base values."""
    cfg = copy.deepcopy(base)
    for output, kwargs in cvs.items():
        set_cv(cfg, int(output), **kwargs)
    for gate, cv_num in gates.items():
        set_gate_follow(cfg, int(gate), int(cv_num))
    return cfg


def write(cfg, path):
    Path(path).write_text(json.dumps(cfg, indent="\t") + "\n")
    return Path(path)


def describe(cfg):
    lines = []
    for n in range(1, 17):
        cv = cfg["cvio_config"][f"cv_{n}"]
        if cv["note_amount"] and not cv["ctrl_amount"]:
            what = "note"
        elif cv["ctrl_amount"] and not cv["note_amount"]:
            what = f"ctrl {cv['ctrl']}"
        else:
            what = f"note {cv['note_amount']}% + ctrl {cv['ctrl']} {cv['ctrl_amount']}%"
        lines.append(f"CV {n:>2}: ch {cv['channel']:>2}  {what:<10} {cv['law']}")
    for n in range(1, 9):
        g = cfg["cvio_config"][f"gate_{n}"]
        desc = f"follows CV {g['cv_num']}" if g.get("mode") == "gate" and "cv_num" in g else json.dumps(g)
        lines.append(f"Gate {n}: {desc}")
    return "\n".join(lines)


# The Riga layout (see the note "Riga — CVIO CV & Gate list").
RIGA_CVS = {
    1: dict(channel=1),                                  # DPO VCO B pitch
    2: dict(channel=1),                                  # DPO VCO A pitch
    3: dict(channel=3),                                  # Spectraphon A pitch
    4: dict(channel=4),                                  # Spectraphon B pitch
    5: dict(channel=1, note=0, ctrl=100, ctrl_num=16),   # DPO Fold
    6: dict(channel=1, note=0, ctrl=100, ctrl_num=19),   # DPO FM Bus Index
    7: dict(channel=3, note=0, ctrl=100, ctrl_num=16),   # Spectraphon A Slide
    8: dict(channel=4, note=0, ctrl=100, ctrl_num=16),   # Spectraphon B Slide
    9: dict(channel=7),                                  # Wiard Classic VCO 1
    10: dict(channel=7),                                 # Wiard Classic VCO 2 (8 for its own line)
    11: dict(channel=6, note=0, ctrl=100, ctrl_num=16),  # Morphagene Organize
    12: dict(channel=6, note=0, ctrl=100, ctrl_num=17),  # Morphagene Vari-Speed
    13: dict(channel=3, note=0, ctrl=100, ctrl_num=17),  # Spectraphon A Focus
    14: dict(channel=3, note=0, ctrl=100, ctrl_num=18),  # Spectraphon A Partials
    15: dict(channel=4, note=0, ctrl=100, ctrl_num=17),  # Spectraphon B Focus
    16: dict(channel=7, note=0, ctrl=100, ctrl_num=16),  # Wiard Borg
}
# gate -> CV output whose channel it follows
RIGA_GATES = {1: 1, 2: 3, 3: 4, 4: 9, 5: 11}   # DPO strike, Spectra clocks A/B, Wiard Envelator, Morphagene play
