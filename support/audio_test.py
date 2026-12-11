"""Manual stereo speaker and short microphone playback checks."""
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import wave

from file_transfer import dialog, graphical
from load_tests import choose

RATE = 48000


def write_tone(path, channel, seconds=2):
    """Low amplitude stereo test signal, with fades to avoid abrupt clicks."""
    if channel not in ("left", "right", "both"):
        raise ValueError("Invalid audio channel.")
    count = int(RATE * seconds)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        frames = bytearray()
        for i in range(count):
            fade = min(1.0, i / (RATE * .05), (count - i - 1) / (RATE * .05))
            value = int(32767 * .08 * fade * math.sin(2 * math.pi * 440 * i / RATE))
            frames.extend(struct.pack("<hh", value if channel != "right" else 0,
                                       value if channel != "left" else 0))
        out.writeframes(frames)


def play(path):
    # paplay uses the default PulseAudio/PipeWire-Pulse output. Do not
    # modify the system-wide volume or select a different output silently.
    subprocess.run(["paplay", "--volume=32768", str(path)], check=True, timeout=15)


def mic_sample(directory):
    source = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True,
                            check=True, timeout=5).stdout.strip()
    if not source or source.endswith(".monitor"):
        raise RuntimeError("Select a microphone rather than a playback monitor in system sound settings.")
    raw = directory / "microphone.raw"
    wav = directory / "microphone.wav"
    print("Recording default microphone for five seconds. Speak now.", flush=True)
    # Raw PCM capture avoids an invalid WAV header on timeout. Capture is
    # deliberately short, private, and not uploaded or retained.
    with raw.open("wb") as stream:
        p = subprocess.Popen(["parec", "--device=" + source, "--raw", "--format=s16le", "--rate=48000",
                              "--channels=1"], stdout=stream, stderr=None)
        try:
            status = p.wait(timeout=5)
            if status != 0:
                raise RuntimeError(f"Microphone capture failed (exit {status}).")
        except subprocess.TimeoutExpired:
            pass
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
    data = raw.read_bytes()
    data = data[:min(len(data), RATE * 2 * 6) // 2 * 2]
    if len(data) < RATE:
        raise RuntimeError("Too little microphone audio was captured.")
    with wave.open(str(wav), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(data)
    return wav


def manual_result(label):
    return choose("Audio Test — manual result", label,
                  [("Pass", "Heard the expected sound clearly"),
                   ("Fail", "Missing sound, wrong channel or audible defect"),
                   ("Not tested", "Skip or unable to judge")]) or "Not tested"


def main():
    if os.geteuid() == 0:
        print("Run AudioTest in your normal desktop audio session.", file=sys.stderr)
        return 1
    os.umask(0o077)
    results = {}
    try:
        while True:
            action = choose("Audio Test",
                            "Uses the default audio output and microphone. Set a comfortable "
                            "volume in system sound settings before playback.",
                            [("left", "Left speaker / stereo channel"),
                             ("right", "Right speaker / stereo channel"),
                             ("both", "Both stereo channels"),
                             ("mic", "Five-second microphone recording and playback"),
                             ("finish", "Finish and show manual results")])
            if action is None or action == "finish":
                break
            with tempfile.TemporaryDirectory(prefix="lwt-audio-") as tmp:
                folder = Path(tmp)
                if action == "mic":
                    if not dialog("question", "Audio Test — microphone",
                                  "Record the default microphone for five seconds? "
                                  "The temporary recording stays local and is deleted after this test."):
                        continue
                    path = mic_sample(folder)
                    if not dialog("question", "Audio Test — playback",
                                  "Play the recording through your default output now?"):
                        results["Microphone"] = "Not tested"
                        continue
                    play(path)
                    label = "Microphone"
                    question = "Could you hear your recorded voice clearly?"
                else:
                    label = action.title() + " channel"
                    if not dialog("question", "Audio Test — speaker",
                                  f"Play a short low-amplitude tone on the {label.lower()}?"):
                        continue
                    path = folder / "tone.wav"
                    write_tone(path, action)
                    play(path)
                    question = "Did the sound come from the expected channel(s) without obvious distortion?"
                results[label] = manual_result(question)
        summary = "\n".join(f"{label}: {result}" for label, result in results.items()) or "No tests recorded."
        summary += "\n\nThese are manual observations, not measured hardware certification."
        print(summary)
        if graphical():
            dialog("info", "Audio Test — results", summary)
        return 1 if "Fail" in results.values() else 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print("Audio Test: " + str(exc), file=sys.stderr)
        if graphical():
            dialog("error", "Audio Test", str(exc))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
