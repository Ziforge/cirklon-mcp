# cirklon-mcp

MCP server for controlling a [Sequentix Cirklon](https://www.sequentix.com/) hardware MIDI sequencer from [Claude Code](https://claude.ai/code) (or any MCP client) over USB MIDI.

The Cirklon is a class-compliant USB MIDI device with 6 ports — no drivers needed.

## Features

- **Transport** — Start, Stop, Continue, MIDI Clock sender
- **Scene/Song** — Select scenes (0-127), transpose, program change with bank select
- **Notes & CCs** — Send notes, chords, CCs, pitch bend, aftertouch to any channel
- **Musical Helpers** — Chord sender, CC sweep/ramp, NRPN/RPN, raw MIDI
- **Recording** — Send timed note sequences and CC automation streams for real-time recording
- **SysEx** — Send/receive raw SysEx, full memory dump backup
- **Monitor** — Log and filter incoming MIDI from the Cirklon
- **Safety** — All Notes Off, full MIDI panic (reset all channels + stop)
- **Song files** — Build, read and validate Cirklon `.CKS` songs (patterns, scenes, mutes, Force-To-Scale), then check what the Cirklon actually plays against the file
- **Pattern generators** — Euclidean rhythms, scale-degree lines, and same-notes-new-order permutations for phasing
- **SD card** — Copy songs and instrument files to the card with verification, back the card up, eject

45 tools across 12 categories.

## Requirements

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)
- Sequentix Cirklon connected via USB

## Setup

```bash
# Clone
git clone https://github.com/Ziforge/cirklon-mcp.git
cd cirklon-mcp

# Install dependencies
uv sync

# Configure (optional — can also connect manually via tools)
cp .env.example .env
# Edit .env with your port names
```

## Register with Claude Code

```bash
claude mcp add --scope user cirklon-midi -- uv run --directory ~/Dev/cirklon-mcp server.py
```

## Usage

Once registered, use natural language in Claude Code:

```
"List available MIDI ports"
"Connect to the Cirklon"
"Start playback"
"Select scene 5"
"Send a C major chord on channel 1"
"Sweep filter cutoff (CC74) from 0 to 127 over 2 seconds on channel 3"
"Start monitoring MIDI input"
"Show me the last 20 MIDI messages"
"MIDI panic — kill all notes"
"Back up the Cirklon via SysEx dump"
"What's the current status?"
```

## Tools Reference

| Category | Tool | Description |
|----------|------|-------------|
| Connection | `list_midi_ports` | List available MIDI I/O ports |
| | `connect_cirklon` | Connect by port name or index |
| | `disconnect_cirklon` | Disconnect |
| Transport | `transport_start` | MIDI Start (0xFA) |
| | `transport_stop` | MIDI Stop (0xFC) |
| | `transport_continue` | MIDI Continue (0xFB) |
| | `send_clock` | Send MIDI clock at BPM |
| Scene | `select_scene` | Program Change on remote channel (saved scenes count from 0) |
| | `select_scene_by_name` | Select a scene by its name in the song file |
| | `set_transpose` | Note On on remote channel |
| | `send_program_change` | PC + optional bank select |
| Note/CC | `send_note` | Note On, wait, Note Off |
| | `send_cc` | Control Change message |
| | `send_pitch_bend` | 14-bit pitch bend |
| | `send_aftertouch` | Channel pressure |
| | `send_poly_aftertouch` | Per-note pressure |
| Recording | `record_notes` | Timed note sequence |
| | `record_cc_stream` | CC automation stream |
| SysEx | `send_sysex` | Raw SysEx (auto-frames F0/F7) |
| | `receive_sysex` | Listen for incoming SysEx |
| | `sysex_dump_receive` | Full memory dump to .syx file |
| Monitor | `start_midi_monitor` | Begin logging input |
| | `stop_midi_monitor` | Stop logging |
| | `get_midi_log` | Retrieve recent messages |
| Safety | `all_notes_off` | CC#123 on one or all channels |
| | `midi_panic` | Full reset: notes off + controllers + stop |
| Status | `query_status` | Connection, monitor, clock, config |
| Helpers | `send_chord` | Multiple notes simultaneously |
| | `sweep_cc` | Ramp CC from start to end value |
| | `send_nrpn` | Non-Registered Parameter Number |
| | `send_rpn` | Registered Parameter Number |
| | `send_raw` | Raw MIDI bytes (power users) |
| Song files | `song_create` | New song: name + track instruments |
| | `song_add_pattern` | P3 pattern from bars of notes |
| | `song_add_scene` | Scene: track patterns, length, mutes, FTS |
| | `song_read` | Readable score of any `.CKS`, including ones the Cirklon saved |
| | `song_validate` | Check a song against the structure the Cirklon writes |
| | `song_verify` | Listen to the Cirklon and compare note for note with the file |
| | `song_add_generated_pattern` | Euclid / permute / scale pattern |
| | `song_edit_steps` | Change steps, aux values and bar settings in an existing pattern |
| | `song_copy_pattern` | Copy a pattern between songs |
| SD card | `card_write` | Copy .CKS/.CKI/.CKC to the card (songs validated first, copies verified) |
| | `card_backup` | Whole card to a dated folder with md5 checksums |
| | `card_eject` | Eject the card |

## Cirklon Configuration

Set the remote control channel in Cirklon: `GLOBAL > MIDI > REMOTE CH` (default: 16).

For SysEx dumps: on the SONG, SCENE or TRACK page press MENU, then encoder 10 (Card/Sysex).
Press encoder 11 to pick USB, start `sysex_dump_receive`, then press encoder 10 ("sysex send").
The manual recommends the faster card backup instead: Card/Sysex > SAVE > Save Raw SYX Dump.
Don't name a backup `CK2OS.SYX`; that name is reserved for firmware updates.

## Song files

The Cirklon has no MIDI commands for editing patterns, but it saves and loads songs
as JSON (`.CKS`) on the SD card. The song tools write that format; the key sets
are checked against a file saved by a Cirklon 2 (`tests/fixtures/RIG.CKS`,
anonymised: names and notes replaced, structure untouched).
Sequentix has not published a schema, so treat a new kind of field as unproven
until a song using it has loaded and passed `song_verify`.

1. Build: `song_create`, `song_add_pattern`, `song_add_scene` (files go to `CIRKLON_SONG_DIR`).
2. Check: `song_validate`, `song_read`.
3. Copy `NAME.CKS` to the card, load it on the Cirklon (Card/Sysex > LOAD).
4. Verify: `song_verify` with the track's port and channel, then press PLAY.
   It also reports the octave offset between file note names and MIDI notes.

Aux rows take `cc #N` or an aux event name as the Cirklon shows it. Event names not yet
seen in a Cirklon-saved file are reported by `song_validate` as unproven, not refused.
CK (recorded) patterns are read and validated; the builder writes P3 patterns.

`song_verify` models forward bars, reps, last step, gate and skip. Ties, delays,
aux events, accumulators, Force-To-Scale and transpose are not modelled, so tracks
that use them will not match note for note.

## License

MIT
