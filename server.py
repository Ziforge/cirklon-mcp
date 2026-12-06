"""Cirklon MCP Server — control a Sequentix Cirklon over USB MIDI."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import rtmidi
from mcp.server.mcpserver import Context, MCPServer

import card as card_mod
import cks
import cvio
import patterns

from config import CirklonConfig
from midi_engine import MidiEngine

# ---------------------------------------------------------------------------
# Lifespan: initialize engine + optional auto-connect
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(server: MCPServer) -> AsyncIterator[dict]:
    config = CirklonConfig.from_env()
    engine = MidiEngine()

    if config.auto_connect and config.output_port:
        try:
            result = engine.connect(
                output_port=config.output_port,
                input_port=config.input_port or config.output_port,
            )
            print(f"[cirklon-mcp] Auto-connected: {result}")
        except Exception as e:
            print(f"[cirklon-mcp] Auto-connect failed: {e}")

    yield {"engine": engine, "config": config, "clock_task": None}

    # Cleanup
    engine.disconnect()


mcp = MCPServer(
    "cirklon-midi",
    instructions="Control a Sequentix Cirklon hardware MIDI sequencer",
    lifespan=lifespan,
)


def _engine(ctx: Context) -> MidiEngine:
    return ctx.request_context.lifespan_context["engine"]


def _config(ctx: Context) -> CirklonConfig:
    return ctx.request_context.lifespan_context["config"]


def _require_connection(ctx: Context) -> MidiEngine:
    engine = _engine(ctx)
    if not engine.connected:
        raise ValueError(
            "Not connected to Cirklon. Use connect_cirklon first."
        )
    return engine


# ===================================================================
# 1. CONNECTION TOOLS (3)
# ===================================================================


@mcp.tool()
async def list_midi_ports(ctx: Context) -> str:
    """List all available MIDI input and output ports."""
    engine = _engine(ctx)
    loop = asyncio.get_event_loop()
    out_ports = await loop.run_in_executor(None, engine.list_output_ports)
    in_ports = await loop.run_in_executor(None, engine.list_input_ports)

    lines = ["=== Output Ports ==="]
    for i, p in enumerate(out_ports):
        lines.append(f"  [{i}] {p}")
    if not out_ports:
        lines.append("  (none)")

    lines.append("\n=== Input Ports ===")
    for i, p in enumerate(in_ports):
        lines.append(f"  [{i}] {p}")
    if not in_ports:
        lines.append("  (none)")

    return "\n".join(lines)


@mcp.tool()
async def connect_cirklon(
    ctx: Context,
    output_port: str = "",
    input_port: str = "",
) -> str:
    """Connect to Cirklon MIDI ports.

    Args:
        output_port: Port name substring or index (e.g. "Cirklon" or "0").
            If empty, uses CIRKLON_OUTPUT_PORT from .env.
        input_port: Port name substring or index. If empty, matches output.
    """
    engine = _engine(ctx)
    config = _config(ctx)

    out = output_port or config.output_port
    inp = input_port or config.input_port or out

    # Try numeric index
    try:
        out = int(out)
    except (ValueError, TypeError):
        pass
    try:
        inp = int(inp)
    except (ValueError, TypeError):
        pass

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        None, lambda: engine.connect(output_port=out, input_port=inp)
    )
    return result


@mcp.tool()
async def disconnect_cirklon(ctx: Context) -> str:
    """Disconnect from Cirklon MIDI ports."""
    engine = _engine(ctx)
    # Stop clock if running
    clock_task = ctx.request_context.lifespan_context.get("clock_task")
    if clock_task:
        thread, stop = clock_task
        stop.set()
        thread.join(timeout=1.0)
        ctx.request_context.lifespan_context["clock_task"] = None
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, engine.disconnect)


# ===================================================================
# 2. TRANSPORT TOOLS (4)
# ===================================================================


@mcp.tool()
async def transport_start(ctx: Context) -> str:
    """Send MIDI Start (0xFA) to begin Cirklon playback from the top."""
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, engine.send_start)
    return "Sent MIDI Start (0xFA)"


@mcp.tool()
async def transport_stop(ctx: Context) -> str:
    """Send MIDI Stop (0xFC) to stop Cirklon playback."""
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, engine.send_stop)
    return "Sent MIDI Stop (0xFC)"


@mcp.tool()
async def transport_continue(ctx: Context) -> str:
    """Send MIDI Continue (0xFB) to resume Cirklon from current position."""
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, engine.send_continue)
    return "Sent MIDI Continue (0xFB)"


@mcp.tool()
async def send_clock(ctx: Context, bpm: float = 0, bars: int = 0) -> str:
    """Start sending MIDI clock at given BPM.

    The Cirklon is usually clock master, but this lets Claude be master
    if needed. Sends 24 pulses per quarter note.

    Args:
        bpm: Tempo in BPM. 0 = stop clock. Default uses config BPM.
        bars: Number of bars to send (0 = continuous until stopped).
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    lc = ctx.request_context.lifespan_context

    # Cancel existing clock
    existing = lc.get("clock_task")
    if existing:
        old_thread, old_stop = existing
        old_stop.set()
        old_thread.join(timeout=1.0)
        lc["clock_task"] = None

    if bpm == 0 and config.default_bpm:
        bpm = config.default_bpm
    if bpm <= 0:
        return "Clock stopped"

    interval = 60.0 / (bpm * 24)
    total_ticks = bars * 24 * 4 if bars > 0 else 0  # assuming 4/4

    # A dedicated thread, not asyncio.create_task: a fire-and-forget task does
    # not outlive the MCP request scope, so the clock stopped the instant this
    # tool returned even though it reported "Clock running".
    stop = threading.Event()

    def _clock_loop() -> None:
        ticks = 0
        next_tick = time.perf_counter()
        while not stop.is_set():
            engine.send_clock()
            ticks += 1
            if total_ticks and ticks >= total_ticks:
                break
            next_tick += interval
            sleep_for = next_tick - time.perf_counter()
            if sleep_for > 0:
                stop.wait(sleep_for)

    thread = threading.Thread(target=_clock_loop, name="cirklon-clock", daemon=True)
    thread.start()
    lc["clock_task"] = (thread, stop)

    duration = f" for {bars} bars" if bars else " (continuous)"
    return f"Clock running at {bpm} BPM{duration}"


# ===================================================================
# 3. SCENE / SONG TOOLS (3)
# ===================================================================


@mcp.tool()
async def select_scene(ctx: Context, scene: int) -> str:
    """Select a Cirklon scene (0-127) via Program Change on the remote channel.

    Args:
        scene: Scene number 0-127.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = config.remote_channel
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_program_change(ch, scene)
    )
    return f"Selected scene {scene} (PC {scene} on ch {ch})"


@mcp.tool()
async def select_scene_by_name(ctx: Context, song: str, scene: str) -> str:
    """Select a scene by name, using the scene order in the song file (the song must be the one playing).

    Args:
        song: Song name or path, e.g. "BARBEX".
        scene: Scene name, e.g. "mask".
    """
    number = cks.scene_number(_load_draft(_song_path(ctx, song)), scene)
    engine = _require_connection(ctx)
    ch = _config(ctx).remote_channel
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.send_program_change(ch, number))
    return f"Selected {scene!r} (scene {number}, PC {number} on ch {ch})"


@mcp.tool()
async def set_transpose(ctx: Context, semitones: int = 0) -> str:
    """Set scene transpose via Note On on the remote channel.

    Args:
        semitones: Semitones offset. 0 = middle C (note 60). Range: -60 to +67.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = config.remote_channel
    note = max(0, min(127, 60 + semitones))
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_note_on(ch, note, 100)
    )
    return f"Transpose set to {semitones:+d} (note {note} on ch {ch})"


@mcp.tool()
async def send_program_change(
    ctx: Context,
    channel: int,
    program: int,
    bank_msb: int = -1,
    bank_lsb: int = -1,
) -> str:
    """Send Program Change to an instrument channel, with optional bank select.

    Args:
        channel: MIDI channel 1-16.
        program: Program number 0-127.
        bank_msb: Bank select MSB (CC#0). -1 to skip.
        bank_lsb: Bank select LSB (CC#32). -1 to skip.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    if bank_msb >= 0:
        lsb = bank_lsb if bank_lsb >= 0 else None
        await loop.run_in_executor(
            None, lambda: engine.send_bank_select(channel, bank_msb, lsb)
        )

    await loop.run_in_executor(
        None, lambda: engine.send_program_change(channel, program)
    )

    parts = [f"PC {program} on ch {channel}"]
    if bank_msb >= 0:
        parts.append(f"bank MSB={bank_msb}")
    if bank_lsb >= 0:
        parts.append(f"LSB={bank_lsb}")
    return "Sent " + ", ".join(parts)


# ===================================================================
# 4. NOTE / CC TOOLS (5)
# ===================================================================


@mcp.tool()
async def send_note(
    ctx: Context,
    channel: int,
    note: int,
    velocity: int = 100,
    duration_ms: int = 500,
) -> str:
    """Send a note (Note On, wait, Note Off) to an instrument channel.

    Args:
        channel: MIDI channel 1-16.
        note: MIDI note number 0-127 (60 = middle C).
        velocity: Note velocity 0-127.
        duration_ms: Note duration in milliseconds.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    await loop.run_in_executor(
        None, lambda: engine.send_note_on(channel, note, velocity)
    )
    await asyncio.sleep(duration_ms / 1000.0)
    await loop.run_in_executor(
        None, lambda: engine.send_note_off(channel, note)
    )
    return f"Note {note} vel={velocity} dur={duration_ms}ms on ch {channel}"


@mcp.tool()
async def send_cc(
    ctx: Context, channel: int, cc: int, value: int
) -> str:
    """Send a MIDI CC message to an instrument channel.

    Args:
        channel: MIDI channel 1-16.
        cc: CC number 0-127.
        value: CC value 0-127.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_cc(channel, cc, value)
    )
    return f"CC {cc}={value} on ch {channel}"


@mcp.tool()
async def send_pitch_bend(
    ctx: Context, channel: int, value: int = 8192
) -> str:
    """Send pitch bend to an instrument channel.

    Args:
        channel: MIDI channel 1-16.
        value: Pitch bend value 0-16383 (8192 = center/no bend).
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_pitch_bend(channel, value)
    )
    return f"Pitch bend {value} on ch {channel}"


@mcp.tool()
async def send_aftertouch(
    ctx: Context, channel: int, value: int
) -> str:
    """Send channel aftertouch (pressure) to an instrument channel.

    Args:
        channel: MIDI channel 1-16.
        value: Pressure value 0-127.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_aftertouch(channel, value)
    )
    return f"Aftertouch {value} on ch {channel}"


@mcp.tool()
async def send_poly_aftertouch(
    ctx: Context, channel: int, note: int, value: int
) -> str:
    """Send polyphonic aftertouch (per-note pressure).

    Args:
        channel: MIDI channel 1-16.
        note: MIDI note number 0-127.
        value: Pressure value 0-127.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_poly_aftertouch(channel, note, value)
    )
    return f"Poly aftertouch note={note} val={value} on ch {channel}"


# ===================================================================
# 5. RECORDING TOOLS (2)
# ===================================================================


@mcp.tool()
async def record_notes(
    ctx: Context,
    channel: int,
    notes: list[dict],
) -> str:
    """Send a sequence of notes with timing for real-time recording into Cirklon.

    Put Cirklon in record mode first (CK/P3 track arm + transport).

    Each note dict has: note (int), velocity (int, default 100),
    duration_ms (int, default 250), gap_ms (int, default 0 = legato).

    Args:
        channel: MIDI channel 1-16.
        notes: List of note dicts, e.g. [{"note": 60}, {"note": 64, "velocity": 80}].
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    count = 0

    for n in notes:
        pitch = n["note"]
        vel = n.get("velocity", 100)
        dur = n.get("duration_ms", 250)
        gap = n.get("gap_ms", 0)

        await loop.run_in_executor(
            None, lambda p=pitch, v=vel: engine.send_note_on(channel, p, v)
        )
        await asyncio.sleep(dur / 1000.0)
        await loop.run_in_executor(
            None, lambda p=pitch: engine.send_note_off(channel, p)
        )
        if gap > 0:
            await asyncio.sleep(gap / 1000.0)
        count += 1

    return f"Recorded {count} notes on ch {channel}"


@mcp.tool()
async def record_cc_stream(
    ctx: Context,
    channel: int,
    cc: int,
    values: list[int],
    interval_ms: int = 50,
) -> str:
    """Send a stream of CC values at regular intervals for automation recording.

    Args:
        channel: MIDI channel 1-16.
        cc: CC number 0-127.
        values: List of CC values to send in sequence.
        interval_ms: Time between each CC message in milliseconds.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    for val in values:
        await loop.run_in_executor(
            None, lambda v=val: engine.send_cc(channel, cc, v)
        )
        await asyncio.sleep(interval_ms / 1000.0)

    return f"Sent {len(values)} CC{cc} values on ch {channel} at {interval_ms}ms intervals"


# ===================================================================
# 6. SYSEX TOOLS (3)
# ===================================================================


@mcp.tool()
async def send_sysex(ctx: Context, data: list[int]) -> str:
    """Send a raw SysEx message. Auto-frames with F0/F7 if needed.

    Args:
        data: List of byte values, e.g. [0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7].
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.send_sysex(data))
    return f"Sent SysEx ({len(data)} bytes)"


@mcp.tool()
async def receive_sysex(ctx: Context, timeout: float = 5.0) -> str:
    """Listen for a single incoming SysEx message with timeout.

    Args:
        timeout: Seconds to wait (default 5).
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        None, lambda: engine.wait_for_sysex(timeout)
    )
    if result is None:
        return f"No SysEx received within {timeout}s"
    hex_str = " ".join(f"{b:02X}" for b in result)
    return f"Received SysEx ({len(result)} bytes): {hex_str}"


@mcp.tool()
async def sysex_dump_receive(
    ctx: Context,
    filename: str = "cirklon_dump.syx",
    timeout: float = 120.0,
    idle_timeout: float = 5.0,
) -> str:
    """Receive a full Cirklon SysEx memory dump and save to file.

    Initiate the dump from Cirklon's GLOBAL > SYSEX > SEND menu first.
    Collects all SysEx messages until no new data arrives for idle_timeout seconds.

    Args:
        filename: Output filename (saved in working directory).
        timeout: Maximum total wait time in seconds.
        idle_timeout: Stop after this many seconds of no new SysEx.
    """
    engine = _require_connection(ctx)
    engine.start_sysex_collection()

    start = time.time()
    last_count = 0
    last_activity = time.time()

    try:
        while True:
            await asyncio.sleep(0.5)
            buf = engine._sysex_buffer
            current_count = len(buf)

            if current_count > last_count:
                last_count = current_count
                last_activity = time.time()

            elapsed = time.time() - start
            idle = time.time() - last_activity

            if elapsed > timeout:
                break
            if current_count > 0 and idle > idle_timeout:
                break
    finally:
        messages = engine.stop_sysex_collection()

    if not messages:
        return "No SysEx data received"

    # Write binary .syx file — sanitize filename to prevent path traversal
    safe_name = Path(filename).name  # strip any directory components
    if not safe_name or safe_name.startswith("."):
        safe_name = "cirklon_dump.syx"
    if not safe_name.endswith(".syx"):
        safe_name += ".syx"

    raw = bytearray()
    for msg in messages:
        raw.extend(msg)

    path = Path.cwd() / safe_name
    path.write_bytes(raw)
    size_kb = len(raw) / 1024

    return (
        f"Saved {len(messages)} SysEx messages ({size_kb:.1f} KB) to {path}"
    )


# ===================================================================
# 7. MONITOR TOOLS (3)
# ===================================================================


@mcp.tool()
async def start_midi_monitor(ctx: Context) -> str:
    """Start logging incoming MIDI messages to a ring buffer (1000 max)."""
    engine = _require_connection(ctx)
    engine.start_monitor()
    return f"MIDI monitor started on {engine.port_info}"


@mcp.tool()
async def stop_midi_monitor(ctx: Context) -> str:
    """Stop logging incoming MIDI messages."""
    engine = _require_connection(ctx)
    engine.stop_monitor()
    return "MIDI monitor stopped"


@mcp.tool()
async def get_midi_log(
    ctx: Context, count: int = 50, type_filter: str = ""
) -> str:
    """Get recent MIDI messages from the monitor log.

    Args:
        count: Number of messages to return (default 50, max 200).
        type_filter: Filter by message type substring (e.g. "note", "cc", "sysex").
    """
    engine = _require_connection(ctx)
    count = min(count, 200)
    filt = type_filter if type_filter else None
    msgs = engine.get_log(count=count, type_filter=filt)

    if not msgs:
        status = "monitoring" if engine.is_monitoring else "not monitoring"
        return f"No messages in log ({status})"

    lines = [f"=== MIDI Log ({len(msgs)} messages) ==="]
    for m in msgs:
        t = time.strftime("%H:%M:%S", time.localtime(m.timestamp))
        ms = int((m.timestamp % 1) * 1000)
        lines.append(f"  [{t}.{ms:03d}] {m.description}")

    return "\n".join(lines)


# ===================================================================
# 8. SAFETY TOOLS (2)
# ===================================================================


@mcp.tool()
async def all_notes_off(ctx: Context, channel: int = 0) -> str:
    """Send All Notes Off (CC#123) to silence stuck notes.

    Args:
        channel: MIDI channel 1-16, or 0 for all channels.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    if channel == 0:
        for ch in range(1, 17):
            await loop.run_in_executor(
                None, lambda c=ch: engine.all_notes_off(c)
            )
        return "All Notes Off sent on channels 1-16"
    else:
        await loop.run_in_executor(
            None, lambda: engine.all_notes_off(channel)
        )
        return f"All Notes Off sent on ch {channel}"


@mcp.tool()
async def midi_panic(ctx: Context) -> str:
    """Emergency MIDI panic — silence everything immediately.

    Sends All Notes Off (CC#123), Reset All Controllers (CC#121),
    and centers pitch bend on all 16 channels, then sends MIDI Stop.
    Use this if you hear stuck notes or need to reset synth state.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, engine.panic)
    return "MIDI PANIC: All Notes Off + Reset Controllers + Stop on all 16 channels"


# ===================================================================
# 9. STATUS TOOL (1)
# ===================================================================


@mcp.tool()
async def query_status(ctx: Context) -> str:
    """Show full Cirklon MCP server status: connection, monitor, clock, config."""
    engine = _engine(ctx)
    config = _config(ctx)
    lc = ctx.request_context.lifespan_context
    clock_task = lc.get("clock_task")

    lines = ["=== Cirklon MCP Status ==="]
    lines.append(f"  Connected: {engine.connected}")
    if engine.connected:
        lines.append(f"  Output: {engine._out_port_name}")
        lines.append(f"  Input:  {engine._in_port_name}")
    lines.append(f"  Monitor: {'running' if engine.is_monitoring else 'stopped'}")
    lines.append(f"  Log messages: {engine.log_count}")
    clock_running = clock_task is not None and clock_task[0].is_alive()
    lines.append(f"  Clock: {'running' if clock_running else 'stopped'}")
    lines.append(f"  Remote channel: {config.remote_channel}")
    lines.append(f"  Default BPM: {config.default_bpm}")
    return "\n".join(lines)


# ===================================================================
# 10. MUSICAL HELPER TOOLS (5)
# ===================================================================


# Note name lookup for send_chord and natural language
_NOTE_NAMES = {
    "C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11,
}


def _parse_note_name(name: str) -> int | None:
    """Parse note name like 'C4', 'F#3', 'Bb5' to MIDI number."""
    name = name.strip()
    if not name:
        return None

    idx = 0
    base = name[idx].upper()
    if base not in _NOTE_NAMES:
        return None
    note = _NOTE_NAMES[base]
    idx += 1

    # Accidentals
    if idx < len(name) and name[idx] in ("#", "s"):
        note += 1
        idx += 1
    elif idx < len(name) and name[idx] in ("b",):
        note -= 1
        idx += 1

    # Octave
    try:
        octave = int(name[idx:])
    except (ValueError, IndexError):
        return None

    midi = (octave + 1) * 12 + note
    if 0 <= midi <= 127:
        return midi
    return None


@mcp.tool()
async def send_chord(
    ctx: Context,
    channel: int,
    notes: list[int],
    velocity: int = 100,
    duration_ms: int = 500,
) -> str:
    """Send multiple notes simultaneously as a chord.

    Args:
        channel: MIDI channel 1-16.
        notes: List of MIDI note numbers (e.g. [60, 64, 67] for C major).
        velocity: Velocity 0-127.
        duration_ms: Chord duration in milliseconds.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    # All notes on
    for n in notes:
        await loop.run_in_executor(
            None, lambda note=n: engine.send_note_on(channel, note, velocity)
        )

    await asyncio.sleep(duration_ms / 1000.0)

    # All notes off
    for n in notes:
        await loop.run_in_executor(
            None, lambda note=n: engine.send_note_off(channel, note)
        )

    note_str = ", ".join(str(n) for n in notes)
    return f"Chord [{note_str}] vel={velocity} dur={duration_ms}ms on ch {channel}"


@mcp.tool()
async def sweep_cc(
    ctx: Context,
    channel: int,
    cc: int,
    start_value: int,
    end_value: int,
    duration_ms: int = 1000,
    steps: int = 50,
) -> str:
    """Smoothly ramp a CC value from start to end over a duration.

    Useful for filter sweeps, volume fades, and parameter automation.

    Args:
        channel: MIDI channel 1-16.
        cc: CC number 0-127.
        start_value: Starting CC value 0-127.
        end_value: Ending CC value 0-127.
        duration_ms: Total sweep duration in milliseconds.
        steps: Number of intermediate steps (more = smoother).
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    steps = max(2, min(steps, 500))
    interval = duration_ms / 1000.0 / steps

    for i in range(steps + 1):
        t = i / steps
        val = int(start_value + (end_value - start_value) * t)
        val = max(0, min(127, val))
        await loop.run_in_executor(
            None, lambda v=val: engine.send_cc(channel, cc, v)
        )
        if i < steps:
            await asyncio.sleep(interval)

    return (
        f"Swept CC{cc} from {start_value} to {end_value} "
        f"over {duration_ms}ms ({steps} steps) on ch {channel}"
    )


@mcp.tool()
async def send_nrpn(
    ctx: Context,
    channel: int,
    param_msb: int,
    param_lsb: int,
    value_msb: int,
    value_lsb: int = 0,
) -> str:
    """Send NRPN (Non-Registered Parameter Number) message.

    Used by many synths for extended parameter control beyond standard CCs.

    Args:
        channel: MIDI channel 1-16.
        param_msb: Parameter number MSB (CC#99) 0-127.
        param_lsb: Parameter number LSB (CC#98) 0-127.
        value_msb: Data entry MSB (CC#6) 0-127.
        value_lsb: Data entry LSB (CC#38) 0-127.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: engine.send_nrpn(channel, param_msb, param_lsb, value_msb, value_lsb),
    )
    param = (param_msb << 7) | param_lsb
    value = (value_msb << 7) | value_lsb
    return f"NRPN param={param} ({param_msb}:{param_lsb}) val={value} on ch {channel}"


@mcp.tool()
async def send_rpn(
    ctx: Context,
    channel: int,
    param_msb: int,
    param_lsb: int,
    value_msb: int,
    value_lsb: int = 0,
) -> str:
    """Send RPN (Registered Parameter Number) message.

    Standard RPNs: 0:0 = pitch bend range, 0:1 = fine tuning, 0:2 = coarse tuning.

    Args:
        channel: MIDI channel 1-16.
        param_msb: Parameter number MSB (CC#101) 0-127.
        param_lsb: Parameter number LSB (CC#100) 0-127.
        value_msb: Data entry MSB (CC#6) 0-127.
        value_lsb: Data entry LSB (CC#38) 0-127.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: engine.send_rpn(channel, param_msb, param_lsb, value_msb, value_lsb),
    )
    param = (param_msb << 7) | param_lsb
    value = (value_msb << 7) | value_lsb
    return f"RPN param={param} ({param_msb}:{param_lsb}) val={value} on ch {channel}"


@mcp.tool()
async def send_raw(ctx: Context, data: list[int]) -> str:
    """Send raw MIDI bytes directly — no framing, no validation.

    For power users who need to send arbitrary MIDI messages.

    Args:
        data: Raw MIDI bytes, e.g. [0x90, 60, 100] for Note On C4.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.send_raw(data))
    hex_str = " ".join(f"{b:02X}" for b in data)
    return f"Sent raw MIDI ({len(data)} bytes): {hex_str}"


# ===================================================================
# 10. SONG FILE TOOLS (9)
# ===================================================================
# The Cirklon cannot edit patterns over MIDI, but it saves and loads songs
# as JSON (.CKS) on the SD card. These tools build, read and check those
# files; song_verify then listens to what the Cirklon actually plays.


def _song_path(ctx: Context, song: str) -> Path:
    """A path, or a song name inside the configured song folder."""
    p = Path(song).expanduser()
    if p.suffix.upper() == ".CKS" or p.is_absolute():
        return p
    return Path(_config(ctx).song_dir).expanduser() / f"{song.upper()}.CKS"


def _load_draft(path: Path) -> dict:
    if not path.exists():
        raise ValueError(f"No song at {path}. Use song_create first.")
    return cks.load(path)


def _save_draft(path: Path, song_obj: dict) -> None:
    """Drafts are saved even while incomplete; song_validate says when one is ready."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(song_obj, indent="\t") + "\n")


def _song_body(song_obj: dict) -> dict:
    return next(iter(song_obj["song_data"].values()))


@mcp.tool()
async def song_create(ctx: Context, name: str, instruments: dict[str, str]) -> str:
    """Start a new Cirklon song file.

    Args:
        name: 1-8 characters, A-Z 0-9 _ (it becomes NAME.CKS on the card).
        instruments: Track number -> instrument name as defined on the Cirklon,
            e.g. {"1": "RG DPO", "2": "RG Spectra A"}.
    """
    if not re.fullmatch(r"[A-Z0-9_]{1,8}", name):
        raise ValueError("Song name must be 1-8 characters, A-Z 0-9 _")
    path = _song_path(ctx, name)
    if path.exists():
        raise ValueError(f"{path} already exists")
    song_obj = {"song_data": {name: {
        "instrument_assignments": {f"track_{int(t)}": {"output": i} for t, i in instruments.items()},
        "patterns": {},
        "scenes": {},
    }}}
    _save_draft(path, song_obj)
    return f"Created {path} with {len(instruments)} tracks"


@mcp.tool()
async def song_add_pattern(
    ctx: Context,
    song: str,
    pattern: str,
    bars: list[dict],
    creator_track: int = 1,
    replace: bool = False,
    aux_types: list[str] | None = None,
) -> str:
    """Add a P3 pattern to a song.

    Args:
        song: Song name or path.
        pattern: Pattern name.
        bars: One dict per bar. "notes": up to 16 entries, a note name ("C 5",
            "F#3") or MIDI number, or null for a rest. Optional: "velo" (int or
            16 ints), "length" (int or 16 ints, 24 = one step), "last_step",
            "direction" ("forward"), "tbase" (16, 8, ...), "reps",
            "tie" / "skip" (lists of 1-based steps), "aux" ({"A": {"1": 12, "7": 3}}).
        creator_track: Track the pattern belongs to.
        replace: Overwrite a pattern of the same name.
        aux_types: What aux rows A-D do, e.g. ["cc #74", "cc #1", "Rnd mask gate", "cc #1"].
            "cc #N" sends a CC; other names are aux events as the Cirklon shows them.
    """
    path = _song_path(ctx, song)
    song_obj = _load_draft(path)
    body = _song_body(song_obj)
    if pattern in body["patterns"] and not replace:
        raise ValueError(f"Pattern {pattern!r} exists; pass replace=true to overwrite")
    built = [
        cks.bar(
            b["notes"],
            velo=b.get("velo", 100),
            length=b.get("length", 24),
            last_step=b.get("last_step"),
            direction=b.get("direction", "forward"),
            tbase=b.get("tbase", 16),
            aux={lane: {int(k): v for k, v in steps.items()} for lane, steps in b.get("aux", {}).items()},
            tie=b.get("tie"),
            skip=b.get("skip"),
            reps=b.get("reps", 1),
        )
        for b in bars
    ]
    aux = list(aux_types or []) + ["cc #1"] * (4 - len(aux_types or []))
    body["patterns"][pattern] = cks.pattern(built, creator_track=creator_track, aux=aux[:4])
    _save_draft(path, song_obj)
    warn = cks.aux_warnings(song_obj)
    warn = [w for w in warn if repr(pattern) in w]
    note = ("\nCheck:\n  " + "\n  ".join(warn)) if warn else ""
    return f"Pattern {pattern!r}: {len(built)} bar(s) on track {creator_track}{note}"


@mcp.tool()
async def song_add_scene(
    ctx: Context,
    song: str,
    scene: str,
    tracks: dict[str, str],
    length: int = 4,
    mutes: list[int] | None = None,
    fts_root: str = "C",
    fts_scale: str = "all notes",
    advance: str = "auto",
) -> str:
    """Add a scene. Scenes play in the order they are added; the first should be "workscene".

    Args:
        song: Song name or path.
        scene: Scene name.
        tracks: Track number -> pattern name, e.g. {"1": "melody", "2": "drone"}.
        length: Scene length in bars.
        mutes: Track numbers muted when the scene starts.
        fts_root: Force-To-Scale root note.
        fts_scale: Force-To-Scale scale name, as the Cirklon shows it.
        advance: "auto" or "manual".
    """
    path = _song_path(ctx, song)
    song_obj = _load_draft(path)
    body = _song_body(song_obj)
    body["scenes"][scene] = cks.scene(
        {int(t): p for t, p in tracks.items()},
        length=length, mutes=mutes or (), fts_root=fts_root, fts_scale=fts_scale, advance=advance,
    )
    _save_draft(path, song_obj)
    problems = [p for p in cks.validate(song_obj) if scene in p]
    note = ("\nProblems:\n  " + "\n  ".join(problems)) if problems else ""
    return f"Scene {scene!r}: {len(tracks)} track(s), {length} bars{note}"


@mcp.tool()
async def song_read(ctx: Context, song: str) -> str:
    """Show a song as a readable score: tracks, scenes, and every pattern bar by bar.

    Works on songs saved by the Cirklon too (pass the path on the card).
    """
    return cks.score(_load_draft(_song_path(ctx, song)))


@mcp.tool()
async def song_validate(ctx: Context, song: str) -> str:
    """Check a song against the structure of files the Cirklon saves. Run before copying to the card."""
    path = _song_path(ctx, song)
    song_obj = _load_draft(path)
    problems = cks.validate(song_obj)
    warn = cks.aux_warnings(song_obj) if not problems else []
    if problems:
        return f"{path}: {len(problems)} problem(s)\n  " + "\n  ".join(problems)
    if warn:
        return f"{path}: valid, but check:\n  " + "\n  ".join(warn)
    return f"{path}: valid"


@mcp.tool()
async def song_verify(
    ctx: Context,
    song: str,
    track: int,
    capture_port: str,
    channel: int,
    scene: str = "workscene",
    seconds: float = 10.0,
) -> str:
    """Listen to what the Cirklon plays and compare it note for note with the song file.

    Load the song on the Cirklon, call this, then press PLAY within a second or two.
    The capture may start anywhere in the loop. Also reports the octave offset
    between the file's note names and the MIDI notes sent (MIDI = file + offset).

    Args:
        song: Song name or path.
        track: Track to check.
        capture_port: Port the track's instrument sends on, e.g. "Cirklon2 Port 1".
        channel: MIDI channel of that instrument.
        scene: Scene to check.
        seconds: How long to listen.
    """
    song_obj = _load_draft(_song_path(ctx, song))
    expected = cks.expected_notes(song_obj, scene, track)

    def capture() -> list[tuple[int, int]]:
        midi_in = rtmidi.MidiIn()
        names = midi_in.get_ports()
        idx = next((i for i, n in enumerate(names) if capture_port.lower() in n.lower()), None)
        if idx is None:
            raise ValueError(f"No input port matching {capture_port!r}. Available: {names}")
        got = []
        midi_in.open_port(idx)
        try:
            end = time.time() + seconds
            while time.time() < end:
                msg = midi_in.get_message()
                if msg is None:
                    time.sleep(0.001)
                    continue
                data = msg[0]
                if len(data) == 3 and data[0] == 0x90 + channel - 1 and data[2] > 0:
                    got.append((data[1], data[2]))
        finally:
            midi_in.close_port()
        return got

    loop = asyncio.get_event_loop()
    captured = await loop.run_in_executor(None, capture)
    r = cks.compare(expected, captured)
    lines = [
        f"{'PASS' if r['ok'] else 'FAIL'}: track {track}, scene {scene!r}: "
        f"{r['matched']}/{r['checked']} captured notes match ({len(expected)} notes per loop)",
    ]
    if r.get("offset") is not None:
        lines.append(f"Octave offset: MIDI = file note + {r['offset']}")
    lines += [f"  {m}" for m in r["mismatches"]]
    return "\n".join(lines)


@mcp.tool()
async def song_add_generated_pattern(
    ctx: Context,
    song: str,
    pattern: str,
    kind: str,
    params: dict,
    creator_track: int = 1,
    velo: int = 100,
    replace: bool = False,
) -> str:
    """Add a generated pattern.

    Args:
        song: Song name or path.
        pattern: Pattern name.
        kind: "euclid": params notes (list), hits, steps (<=16), rotate.
            "permute": params notes, steps, mode (rotate/reverse/pingpong/shuffle), amount, seed.
              Same notes in a new order; give two tracks different steps to phase them.
            "scale": params root ("E 4"), scale (dorian, minor pentatonic, ...), degrees
              (0 = root, null = rest), steps, octaves.
        creator_track: Track the pattern belongs to.
        velo: Velocity for every step.
        replace: Overwrite a pattern of the same name.
    """
    path = _song_path(ctx, song)
    song_obj = _load_draft(path)
    body = _song_body(song_obj)
    if pattern in body["patterns"] and not replace:
        raise ValueError(f"Pattern {pattern!r} exists; pass replace=true to overwrite")
    notes, steps = patterns.generate(kind, **dict(params))
    body["patterns"][pattern] = cks.pattern([cks.bar(notes, velo=velo, last_step=steps)], creator_track=creator_track)
    _save_draft(path, song_obj)
    shown = " ".join(n if n else "-" for n in notes)
    return f"Pattern {pattern!r} ({kind}, {steps} steps): {shown}"


@mcp.tool()
async def song_edit_steps(
    ctx: Context,
    song: str,
    pattern: str,
    changes: dict[str, dict],
    bar: int = 1,
    bar_values: dict | None = None,
) -> str:
    """Edit steps of an existing P3 pattern, including songs saved by the Cirklon.

    Args:
        song: Song name or path.
        pattern: Pattern name.
        changes: Step (1-16) -> fields, e.g. {"3": {"note": "G 4", "velo": 90}, "4": {"gate": 0},
            "1": {"aux_A": 12}}. Fields: note, velo, length, delay, gate, tie, skip, aux_A-D
            (null clears an aux step).
        bar: Bar number (1-based).
        bar_values: Bar settings to change: last_step, direction, tbase, reps, xpos.
    """
    path = _song_path(ctx, song)
    song_obj = _load_draft(path)
    cks.edit_steps(song_obj, pattern, bar, {int(k): v for k, v in changes.items()})
    if bar_values:
        cks.set_bar(song_obj, pattern, bar, **bar_values)
    _save_draft(path, song_obj)
    return f"Edited {len(changes)} step(s) in {pattern!r} bar {bar}"


@mcp.tool()
async def song_copy_pattern(ctx: Context, from_song: str, pattern: str, to_song: str, new_name: str = "") -> str:
    """Copy a pattern from one song to another, e.g. from a song the Cirklon saved into a new one."""
    src_path, dst_path = _song_path(ctx, from_song), _song_path(ctx, to_song)
    dst = cks.copy_pattern(_load_draft(src_path), pattern, _load_draft(dst_path), new_name or None)
    _save_draft(dst_path, dst)
    return f"Copied {pattern!r} into {dst_path.name} as {new_name or pattern!r}"


# ===================================================================
# 11. SD CARD TOOLS (3)
# ===================================================================


@mcp.tool()
async def card_write(ctx: Context, files: list[str], card: str = "", folder: str = "", eject_after: bool = False) -> str:
    """Copy songs (.CKS), instruments (.CKI) or configs (.CKC) to the Cirklon's SD card.

    Songs are checked first and refused if they do not validate. Each copy is verified.

    Args:
        files: Song names or file paths.
        card: Volume name (default: the volume named CIRKLON, or one holding Cirklon files).
        folder: Folder on the card (default: root).
        eject_after: Eject the card when done.
    """
    vol = card_mod.find_card(card or None)
    paths = []
    for f in files:
        p = Path(f).expanduser()
        if not p.exists():
            p = _song_path(ctx, f)
        if p.suffix.upper() == ".CKS":
            problems = cks.validate(cks.load(p))
            if problems:
                raise ValueError(f"{p.name} does not validate:\n  " + "\n  ".join(problems))
        paths.append(p)
    loop = asyncio.get_event_loop()
    done = await loop.run_in_executor(None, lambda: card_mod.write_files(paths, vol, folder))
    out = f"Copied to {vol}: " + ", ".join(d.name for d in done)
    if eject_after:
        out += "\n" + await loop.run_in_executor(None, lambda: card_mod.eject(vol))
    return out


@mcp.tool()
async def card_backup(ctx: Context, dest: str, card: str = "") -> str:
    """Back up the whole SD card into dest/<card>_<date>/ with an md5 checksum for every file."""
    vol = card_mod.find_card(card or None)
    loop = asyncio.get_event_loop()
    out, count = await loop.run_in_executor(None, lambda: card_mod.backup(vol, Path(dest).expanduser()))
    return f"Backed up {count} files from {vol} to {out} (all checksums match)"


@mcp.tool()
async def card_eject(ctx: Context, card: str = "") -> str:
    """Eject the Cirklon's SD card so it can go back in the Cirklon."""
    vol = card_mod.find_card(card or None)
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, lambda: card_mod.eject(vol))


# ===================================================================
# 12. CVIO CONFIG TOOL (1)
# ===================================================================


@mcp.tool()
async def cvio_build(
    ctx: Context,
    base: str,
    out: str,
    cvs: dict[str, dict] | None = None,
    gates: dict[str, int] | None = None,
    riga: bool = False,
) -> str:
    """Write a CVIO config (.CKC) starting from one the Cirklon saved (Card/Sysex > SAVE Config > CVIO).

    Load the result on the Cirklon with Card/Sysex > LOAD Combi/config.

    Args:
        base: Path to a CVIO .CKC the Cirklon saved.
        out: Output path (a bare name goes in the song folder, e.g. "RIGACVIO.CKC").
        cvs: CV output -> settings: channel, note, velo, ctrl (amounts in %), ctrl_num,
            law (V/oct, Hz/V, gate, env), base_note, top_note, slide, slide_rate.
            Example: {"5": {"channel": 1, "note": 0, "ctrl": 100, "ctrl_num": 16}}.
        gates: Gate -> CV output it follows (e.g. {"1": 1}), or a clock: {"6": {"clock": 4}},
            {"8": {"clock": "rst"}}. "run" and channel gates are not written yet (not seen
            in a saved file); set those on the unit.
        riga: Use the Riga layout (DPO, Spectraphon, Morphagene, Wiard) instead of cvs/gates.
    """
    cfg = cvio.build(cvio.load(Path(base).expanduser()),
                     cvio.RIGA_CVS if riga else (cvs or {}),
                     cvio.RIGA_GATES if riga else (gates or {}))
    path = Path(out).expanduser()
    if not path.is_absolute():
        path = Path(_config(ctx).song_dir).expanduser() / path
    cvio.write(cfg, path)
    return f"Wrote {path}\n" + cvio.describe(cfg)


# ===================================================================
# Entry point
# ===================================================================


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
