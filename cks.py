"""Build Cirklon .CKS song files.

A .CKS file is the JSON the Cirklon writes when it saves a song to the card.
The layout here mirrors files saved by a Cirklon 2 (songs, patterns with
16-step bars, and scenes), so a song built on the laptop can be copied to the
card and loaded on the unit.
"""

import json
import re
from pathlib import Path

STEPS = 16
NOTE_NAMES = ["C ", "C#", "D ", "D#", "E ", "F ", "F#", "G ", "G#", "A ", "A#", "B "]


def note_name(note):
    """MIDI number or name -> Cirklon spelling ("C 5", "F#3")."""
    if isinstance(note, str):
        m = re.fullmatch(r"([A-Ga-g])(#?)\s*(-?\d)", note.strip())
        if not m:
            raise ValueError(f"bad note name: {note!r}")
        name = (m.group(1).upper() + (m.group(2) or " "))
        return f"{name}{m.group(3)}"
    if not 0 <= note <= 127:
        raise ValueError(f"note out of range: {note}")
    # Cirklon names MIDI 60 as "C 5" (measured with song_verify, 06-12-2026)
    return f"{NOTE_NAMES[note % 12]}{note // 12}"


def _accumulator_config():
    acc = {"limit": 127, "mode": "rtz", "out": "clip"}
    return {"note": dict(acc), "velo": dict(acc), "auxD": dict(acc), "RoPS": True, "XdAcD": False}


def bar(notes, velo=100, length=24, gate=None, last_step=None, direction="forward", tbase=16,
        aux=None, tie=None, skip=None, reps=1):
    """One 16-step bar. `notes` is a list of up to 16 notes; None is a rest.

    aux: {"A": {step: value}, ...} with 1-based steps; each listed step gets
    its flag set, the way editing an aux value on the unit does.
    tie, skip: lists of 1-based steps.
    """
    if len(notes) > STEPS:
        raise ValueError(f"a bar holds {STEPS} steps, got {len(notes)}")
    steps = list(notes) + [None] * (STEPS - len(notes))
    gates = gate if gate is not None else [0 if n is None else 1 for n in steps]
    if len(gates) != STEPS:
        raise ValueError(f"gate list must have {STEPS} entries")
    velos = velo if isinstance(velo, list) else [velo] * STEPS
    lengths = length if isinstance(length, list) else [length] * STEPS
    zeros = [0] * STEPS
    b = {
        "direction": direction,
        "tbase": f"{tbase:>3}",
        "last_step": last_step or max(len(notes), 1),
        "xpos": 0,
        "reps": reps,
        "gbar": False,
        "note": [note_name(n) if n is not None else "C 5" for n in steps],
        "velo": velos,
        "length": lengths,
        "delay": list(zeros),
        "gate": gates,
        "tie": list(zeros),
        "skip": list(zeros),
        "note_X": list(zeros),
    }
    for lane in "ABCD":
        b[f"aux_{lane}_value"] = list(zeros)
        b[f"aux_{lane}_flag"] = list(zeros)
    for lane, steps_values in (aux or {}).items():
        lane = lane.upper()
        if lane not in "ABCD" or len(lane) != 1:
            raise ValueError(f"aux lane must be A-D, got {lane!r}")
        for step, value in steps_values.items():
            i = _step_index(step)
            b[f"aux_{lane}_value"][i] = int(value)
            b[f"aux_{lane}_flag"][i] = 1
    for key, steps_on in (("tie", tie), ("skip", skip)):
        for step in steps_on or ():
            b[key][_step_index(step)] = 1
    return b


def _step_index(step):
    step = int(step)
    if not 1 <= step <= STEPS:
        raise ValueError(f"step must be 1-{STEPS}, got {step}")
    return step - 1


def pattern(bars, creator_track=1, aux=("cc #1",) * 4):
    return {
        "type": "P3",
        "creator_track": creator_track,
        "saved": True,
        "bar_count": len(bars),
        "loop_start": 1,
        "loop_end": len(bars),
        "aux_A": aux[0], "aux_B": aux[1], "aux_C": aux[2], "aux_D": aux[3],
        "accumulator_config": _accumulator_config(),
        "bars": bars,
    }


def scene(assignments, length=4, mutes=(), fts_root="C", fts_scale="all notes", advance="auto", gbar=16):
    s = {
        "gbar": gbar,
        "length": length,
        "advance": advance,
        "FTS_root": fts_root,
        "FTS_scale": fts_scale,
        "xpos": 0,
        "xpos_fts": "off",
        "pattern_assignments": {f"track_{t}": p for t, p in assignments.items()},
    }
    if mutes:
        s["initial_mutes"] = [f"track_{t}" for t in mutes]
    return s


def song(name, instruments, patterns, scenes):
    """instruments: {track: instrument name}; scenes: ordered {scene name: scene()}."""
    if not re.fullmatch(r"[A-Z0-9_]{1,8}", name):
        raise ValueError("song name must be 1-8 characters, A-Z 0-9 _ (it becomes the filename)")
    for sc_name, sc in scenes.items():
        for track, pat in sc["pattern_assignments"].items():
            if pat not in patterns:
                raise ValueError(f"scene {sc_name!r}: {track} uses unknown pattern {pat!r}")
    return {"song_data": {name: {
        "instrument_assignments": {f"track_{t}": {"output": i} for t, i in instruments.items()},
        "patterns": patterns,
        "scenes": scenes,
    }}}


def write(song_obj, folder):
    """Write <NAME>.CKS with the same tab indentation the Cirklon uses."""
    problems = validate(song_obj)
    if problems:
        raise ValueError("song does not validate:\n  " + "\n  ".join(problems))
    name = next(iter(song_obj["song_data"]))
    path = Path(folder) / f"{name}.CKS"
    path.write_text(json.dumps(song_obj, indent="\t") + "\n")
    return path


def load(path):
    return json.loads(Path(path).read_text())


# ---------------------------------------------------------------------------
# Reading and checking songs
# ---------------------------------------------------------------------------

# Key sets from files a Cirklon 2 saved itself (tests/fixtures/RIG.CKS).
PATTERN_KEYS = {"type", "creator_track", "saved", "bar_count", "loop_start", "loop_end",
                "aux_A", "aux_B", "aux_C", "aux_D", "accumulator_config", "bars"}
BAR_KEYS = {"direction", "tbase", "last_step", "xpos", "reps", "gbar", "note", "velo", "length",
            "delay", "gate", "tie", "skip", "note_X",
            "aux_A_value", "aux_A_flag", "aux_B_value", "aux_B_flag",
            "aux_C_value", "aux_C_flag", "aux_D_value", "aux_D_flag"}
STEP_ARRAYS = BAR_KEYS - {"direction", "tbase", "last_step", "xpos", "reps", "gbar"}
SCENE_KEYS = {"gbar", "length", "advance", "FTS_root", "FTS_scale", "xpos", "xpos_fts", "pattern_assignments"}
NOTE_RE = re.compile(r"[A-G][ #]-?\d")
# The Cirklon keeps the first 9 characters of an instrument name (06-12-2026:
# "RG Spectra A" and "RG Spectra B" both loaded as "RG Spectr").
MAX_INSTRUMENT_NAME = 9
CC_AUX_RE = re.compile(r"cc #(\d{1,3})")
CK_KEYS = {"type", "creator_track", "saved", "last_step", "bar_length", "sig_tbase", "view_tbase", "event_list"}

# Aux event names seen in .CKS files (the Cirklon writes them as shown on its
# screen). Anything else is reported as unproven until a file from the unit
# shows that spelling.
SEEN_AUX_EVENTS = {"Rnd mask gate", "aux note rel", "offset note rel"}


def aux_warnings(song_obj):
    """Aux lane names that are not CCs and not yet seen in a Cirklon-saved file."""
    song = next(iter(song_obj["song_data"].values()))
    out = []
    for pname, p in song["patterns"].items():
        if p.get("type") != "P3":
            continue
        for lane in "ABCD":
            name = p.get(f"aux_{lane}", "")
            m = CC_AUX_RE.fullmatch(name)
            if m:
                if int(m.group(1)) > 127:
                    out.append(f"pattern {pname!r} aux {lane}: CC {m.group(1)} is above 127")
            elif name not in SEEN_AUX_EVENTS:
                out.append(f"pattern {pname!r} aux {lane}: {name!r} is unproven (not seen in a Cirklon-saved file)")
    return out


# CK patterns store raw MIDI note numbers. note_number() counts C 0 = 0, which
# matches MIDI: the 06-12-2026 round trip on a Cirklon 2 measured "C 5" = MIDI 60.
CK_TO_CIRKLON = 0


def note_number(name):
    """Cirklon spelling -> semitone count in Cirklon's own octave numbering (C 0 = 0)."""
    if not NOTE_RE.fullmatch(name):
        raise ValueError(f"bad note {name!r}")
    return NOTE_NAMES.index(name[:2]) + 12 * int(name[2:])


def validate(song_obj):
    """Return a list of problems; empty means the file has the shape the Cirklon writes."""
    problems = []
    data = song_obj.get("song_data")
    if not isinstance(data, dict) or len(data) != 1:
        return ["top level must be {\"song_data\": {<one song name>: ...}}"]
    name, song = next(iter(data.items()))
    if not re.fullmatch(r"[A-Z0-9_]{1,8}", name):
        problems.append(f"song name {name!r}: use 1-8 characters A-Z 0-9 _ (it becomes the filename)")
    for key in ("instrument_assignments", "patterns", "scenes"):
        if key not in song:
            problems.append(f"missing {key!r}")
    if problems:
        return problems

    tracks = song["instrument_assignments"]
    for t, v in tracks.items():
        if not re.fullmatch(r"track_([1-9]|[1-5]\d|6[0-4])", t):
            problems.append(f"instrument_assignments: bad track key {t!r}")
        if not isinstance(v, dict) or not v.get("output"):
            problems.append(f"instrument_assignments.{t}: needs an 'output' instrument name")
        elif len(v["output"]) > MAX_INSTRUMENT_NAME:
            problems.append(f"instrument_assignments.{t}: {v['output']!r} is over {MAX_INSTRUMENT_NAME} characters; "
                            f"the Cirklon stores only {v['output'][:MAX_INSTRUMENT_NAME]!r}")

    for pname, p in song["patterns"].items():
        where = f"pattern {pname!r}"
        if p.get("type") == "CK":
            missing = CK_KEYS - set(p)
            if missing:
                problems.append(f"{where}: missing {sorted(missing)}")
            continue
        if p.get("type") != "P3":
            problems.append(f"{where}: unknown pattern type {p.get('type')!r}")
            continue
        missing = PATTERN_KEYS - set(p)
        if missing:
            problems.append(f"{where}: missing {sorted(missing)}")
            continue
        if p["bar_count"] != len(p["bars"]):
            problems.append(f"{where}: bar_count {p['bar_count']} but {len(p['bars'])} bars")
        if not 1 <= p["loop_start"] <= p["loop_end"] <= len(p["bars"]):
            problems.append(f"{where}: loop {p['loop_start']}-{p['loop_end']} outside {len(p['bars'])} bars")
        for i, b in enumerate(p["bars"], 1):
            bw = f"{where} bar {i}"
            missing = BAR_KEYS - set(b)
            if missing:
                problems.append(f"{bw}: missing {sorted(missing)}")
                continue
            for k in STEP_ARRAYS:
                if len(b[k]) != STEPS:
                    problems.append(f"{bw}: {k} has {len(b[k])} steps, needs {STEPS}")
            if not 1 <= b["last_step"] <= STEPS:
                problems.append(f"{bw}: last_step {b['last_step']} outside 1-{STEPS}")
            for n in b["note"]:
                if not NOTE_RE.fullmatch(n):
                    problems.append(f"{bw}: bad note {n!r}")
                    break
            if any(not 0 <= v <= 127 for v in b["velo"]):
                problems.append(f"{bw}: velocity outside 0-127")

    if "workscene" not in song["scenes"]:
        problems.append("no 'workscene' (every song the Cirklon saves has one)")
    for sname, s in song["scenes"].items():
        where = f"scene {sname!r}"
        missing = SCENE_KEYS - set(s)
        if missing:
            problems.append(f"{where}: missing {sorted(missing)}")
            continue
        for t, pat in s["pattern_assignments"].items():
            if pat not in song["patterns"]:
                problems.append(f"{where}: {t} uses pattern {pat!r}, which is not in the song")
            if t not in tracks:
                problems.append(f"{where}: {t} has no instrument assignment")
        for t in s.get("initial_mutes", []):
            if t not in s["pattern_assignments"]:
                problems.append(f"{where}: mutes {t}, which plays nothing in this scene")
    return problems


def expected_notes(song_obj, scene_name, track):
    """Notes one loop of a track plays in a scene: [(cirklon note number, velocity)], in order.

    Covers forward bars, reps, last step, gate and skip. Ties, delays, aux
    events, accumulators, FTS and transpose are not modelled; tracks that use
    them will not match note for note.
    """
    song = next(iter(song_obj["song_data"].values()))
    pat_name = song["scenes"][scene_name]["pattern_assignments"].get(f"track_{track}")
    if pat_name is None:
        return []
    p = song["patterns"][pat_name]
    if p["type"] == "CK":
        ons = [e for e in p["event_list"] if e["evt"] == "90" and e["d2"] > 0]
        return [(e["d1"] - CK_TO_CIRKLON, e["d2"]) for e in sorted(ons, key=lambda e: e["time"])]
    out = []
    for b in p["bars"][p["loop_start"] - 1:p["loop_end"]]:
        if b["direction"] != "forward":
            raise ValueError(f"pattern {pat_name!r}: direction {b['direction']!r} is not modelled")
        for _ in range(b["reps"]):
            for i in range(b["last_step"]):
                if b["gate"][i] and not b["skip"][i]:
                    out.append((note_number(b["note"][i]), b["velo"][i]))
    return out


def compare(expected, captured):
    """Match a captured note stream [(midi note, velocity)] against one expected loop.

    The capture may start anywhere in the loop and run for several loops, so
    every rotation is tried. Returns a dict with the best rotation, the MIDI
    offset of Cirklon's octave numbering (MIDI = cirklon + offset), and the
    mismatches.
    """
    if not expected:
        return {"ok": not captured, "matched": 0, "checked": len(captured), "offset": None, "mismatches": []}
    if not captured:
        return {"ok": False, "matched": 0, "checked": 0, "offset": None, "mismatches": ["nothing captured"]}
    best = None
    n = len(expected)
    for rot in range(n):
        offset = captured[0][0] - expected[rot][0]
        bad = []
        for k, (note, vel) in enumerate(captured):
            exp_note, exp_vel = expected[(rot + k) % n]
            if note != exp_note + offset or vel != exp_vel:
                bad.append(f"event {k + 1}: got note {note} vel {vel}, expected note {exp_note + offset} vel {exp_vel}")
        if best is None or len(bad) < len(best[2]):
            best = (rot, offset, bad)
    rot, offset, bad = best
    return {"ok": not bad, "matched": len(captured) - len(bad), "checked": len(captured),
            "rotation": rot, "offset": offset, "mismatches": bad[:10]}


def score(song_obj):
    """A readable text score: scenes, then each track's pattern bar by bar."""
    name, song = next(iter(song_obj["song_data"].items()))
    lines = [f"Song {name}"]
    for t, v in song["instrument_assignments"].items():
        lines.append(f"  {t}: {v.get('output')}")
    for sname, s in song["scenes"].items():
        mutes = set(s.get("initial_mutes", []))
        lines.append(f"\nScene {sname!r}: length {s['length']}, {s['advance']}, scale {s['FTS_root']} {s['FTS_scale']}")
        for t, pat in s["pattern_assignments"].items():
            p = song["patterns"].get(pat)
            lines.append(f"  {t} -> {pat}{' (muted)' if t in mutes else ''}")
            if p is None:
                lines.append("    (missing pattern)")
                continue
            if p["type"] == "CK":
                ons = sorted((e["time"], e["d1"], e["d2"]) for e in p["event_list"] if e["evt"] == "90")
                lines.append(f"    CK pattern, {len(ons)} notes: " + " ".join(f"{t}:{n}/{v}" for t, n, v in ons[:24])
                             + (" ..." if len(ons) > 24 else ""))
                continue
            for i, b in enumerate(p["bars"], 1):
                steps = []
                for k in range(b["last_step"]):
                    if b["skip"][k]:
                        steps.append(" .. ")
                    elif b["gate"][k]:
                        steps.append(b["note"][k] + ("~" if b["tie"][k] else " "))
                    else:
                        steps.append(" -  ")
                lines.append(f"    bar {i} ({b['direction']}, 1/{b['tbase'].strip()}, x{b['reps']}): " + "".join(steps))
                for lane in "ABCD":
                    flagged = [f"{k + 1}:{b[f'aux_{lane}_value'][k]}" for k in range(STEPS) if b[f"aux_{lane}_flag"][k]]
                    if flagged:
                        lines.append(f"      aux {lane} [{p[f'aux_{lane}']}] " + " ".join(flagged))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------

EDITABLE = {"note", "velo", "length", "delay", "gate", "tie", "skip"}


def edit_steps(song_obj, pattern_name, bar_number, changes):
    """Change individual steps: changes = {step: {"note": "D 5", "velo": 90, "gate": 1, ...}}.

    Aux values: {"aux_A": 12} sets the value and its flag; {"aux_A": None} clears it.
    """
    song = next(iter(song_obj["song_data"].values()))
    p = song["patterns"][pattern_name]
    if p["type"] != "P3":
        raise ValueError(f"pattern {pattern_name!r} is a {p['type']} pattern; only P3 steps can be edited")
    b = p["bars"][bar_number - 1]
    for step, fields in changes.items():
        i = _step_index(step)
        for key, value in fields.items():
            if key in EDITABLE:
                b[key][i] = note_name(value) if key == "note" else int(value)
            elif re.fullmatch(r"aux_[A-D]", key):
                b[f"{key}_value"][i] = 0 if value is None else int(value)
                b[f"{key}_flag"][i] = 0 if value is None else 1
            else:
                raise ValueError(f"cannot edit {key!r}; editable: {sorted(EDITABLE)} and aux_A-D")
    return song_obj


def set_bar(song_obj, pattern_name, bar_number, **fields):
    """Bar-level values: last_step, direction, tbase, reps, xpos."""
    song = next(iter(song_obj["song_data"].values()))
    b = song["patterns"][pattern_name]["bars"][bar_number - 1]
    for key, value in fields.items():
        if key == "tbase":
            b[key] = f"{int(value):>3}"
        elif key in ("last_step", "reps", "xpos"):
            b[key] = int(value)
        elif key == "direction":
            b[key] = value
        else:
            raise ValueError(f"cannot set {key!r} on a bar")
    return song_obj


def copy_pattern(src_obj, pattern_name, dst_obj, new_name=None):
    src = next(iter(src_obj["song_data"].values()))
    dst = next(iter(dst_obj["song_data"].values()))
    name = new_name or pattern_name
    if name in dst["patterns"]:
        raise ValueError(f"pattern {name!r} already exists in the destination")
    dst["patterns"][name] = json.loads(json.dumps(src["patterns"][pattern_name]))
    return dst_obj


def scene_number(song_obj, scene_name):
    """Program Change number that selects a scene: saved scenes count from 0, the workscene is not counted.

    Measured 06-12-2026: PC 2 on the remote channel selected the third saved scene.
    """
    song = next(iter(song_obj["song_data"].values()))
    saved = [n for n in song["scenes"] if n != "workscene"]
    if scene_name not in saved:
        raise ValueError(f"no scene {scene_name!r}; scenes: {saved}")
    return saved.index(scene_name)
