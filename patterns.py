"""Pattern generators that return note lists ready for cks.bar().

Notes come back as Cirklon names ("E 4") or None for rests, 16 steps or fewer.
"""

import random

import cks

SCALES = {
    "major": [0, 2, 4, 5, 7, 9, 11],
    "minor": [0, 2, 3, 5, 7, 8, 10],
    "dorian": [0, 2, 3, 5, 7, 9, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10],
    "lydian": [0, 2, 4, 6, 7, 9, 11],
    "mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "locrian": [0, 1, 3, 5, 6, 8, 10],
    "minor pentatonic": [0, 3, 5, 7, 10],
    "major pentatonic": [0, 2, 4, 7, 9],
    "harmonic minor": [0, 2, 3, 5, 7, 8, 11],
    "whole tone": [0, 2, 4, 6, 8, 10],
    "chromatic": list(range(12)),
}


def euclid(hits, steps=16, rotate=0):
    """Bjorklund pattern as a list of booleans, e.g. euclid(5, 16)."""
    if not 0 <= hits <= steps <= cks.STEPS:
        raise ValueError(f"need 0 <= hits <= steps <= {cks.STEPS}")
    pattern = [((i * hits) % steps) < hits for i in range(steps)]
    # the formula above starts each run on a hit; rotate so step 1 is a hit
    first = pattern.index(True) if hits else 0
    pattern = pattern[first:] + pattern[:first]
    rotate %= steps or 1
    return pattern[-rotate:] + pattern[:-rotate] if rotate else pattern


def scale_notes(root, scale, octaves=1):
    """Ascending scale degrees as Cirklon note numbers, starting at root ("E 4")."""
    if scale not in SCALES:
        raise ValueError(f"unknown scale {scale!r}; choose from {sorted(SCALES)}")
    base = cks.note_number(cks.note_name(root))
    return [base + 12 * o + d for o in range(octaves) for d in SCALES[scale]]


def _name(number):
    return f"{cks.NOTE_NAMES[number % 12]}{number // 12}"


def rhythm(notes, hits, steps=16, rotate=0):
    """Place a note cycle on a Euclidean rhythm: the notes repeat in order on the hits."""
    pulses = euclid(hits, steps, rotate)
    out, k = [], 0
    for on in pulses:
        if on:
            out.append(cks.note_name(notes[k % len(notes)]))
            k += 1
        else:
            out.append(None)
    return out


def permute(notes, steps=16, mode="rotate", amount=1, seed=None):
    """Barbieri-style variation: the same notes, a different order.

    rotate: shift the cycle by `amount`; reverse; pingpong (there and back);
    shuffle: a fixed random order from `seed` (same seed, same order).
    """
    names = [cks.note_name(n) for n in notes]
    if mode == "rotate":
        names = names[amount % len(names):] + names[:amount % len(names)]
    elif mode == "reverse":
        names = names[::-1]
    elif mode == "pingpong":
        names = names + names[-2:0:-1]
    elif mode == "shuffle":
        random.Random(seed).shuffle(names)
    else:
        raise ValueError("mode must be rotate, reverse, pingpong or shuffle")
    return [names[i % len(names)] for i in range(steps)]


def from_scale(root, scale, degrees, steps=16, octaves=2):
    """Notes picked by scale degree (0 = root); None in `degrees` is a rest."""
    pool = scale_notes(root, scale, octaves)
    out = [None if d is None else _name(pool[d % len(pool)]) for d in degrees]
    return (out * (steps // max(len(out), 1) + 1))[:steps]


def generate(kind, **params):
    """Dispatch used by the MCP tool. Returns (notes, last_step)."""
    steps = int(params.pop("steps", 16))
    if kind == "euclid":
        notes = rhythm(params["notes"], int(params["hits"]), steps, int(params.get("rotate", 0)))
    elif kind == "permute":
        notes = permute(params["notes"], steps, params.get("mode", "rotate"),
                        int(params.get("amount", 1)), params.get("seed"))
    elif kind == "scale":
        notes = from_scale(params["root"], params["scale"], params["degrees"], steps, int(params.get("octaves", 2)))
    else:
        raise ValueError("kind must be euclid, permute or scale")
    return notes, steps
