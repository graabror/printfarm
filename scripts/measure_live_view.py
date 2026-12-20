#!/usr/bin/env python3
"""Measures what a camera live view costs on this machine (docs/features/camera-addon.md, "Live view").

The live view turns the camera's H.264 (1080p, 15-30 pictures/s) into JPEG pictures for the browser, by default at
most 1280 px wide at 5 pictures/s. Decoding follows what the camera sends, so the input decides the cost. This script
measures that without a printer: it makes a 1080p H.264 clip (or takes a recorded one), and runs 1, 2 and 4
transcodes of it at the camera's own pace (``-re``) side by side, the way the app runs one per camera.

    python3 scripts/measure_live_view.py                          # ffmpeg found as the app finds it
    python3 scripts/measure_live_view.py --ffmpeg /opt/addons/ffmpeg --seconds 30 --input recorded.mp4
    docker exec -i printfarm python3 - --ffmpeg /usr/local/bin/ffmpeg < scripts/measure_live_view.py   # in Docker

In Docker the app's own files are read-only, so the script is piped in as above; it writes only to the temporary
folder (``TMPDIR``, else /tmp).

A made clip gives a lower bound. It is made with libx264 where ffmpeg has it, else libopenh264 (the LGPL builds),
asked for the High profile with CABAC at 4 Mbit/s, close to a camera; the script prints what it really got. A camera's
own stream may still cost more to decode: measure a recorded one with ``--input``.

It needs only Python 3.9 and ffmpeg; it connects to nothing. What it prints, per mode and number of streams:

- ``cpu/stream``: per cent of one core for each stream (user + system time of ffmpeg, divided by the wall time);
- ``machine``: the share of the whole machine all streams took together;
- ``speed``: 1.00 when ffmpeg kept up with the camera; below that, the machine cannot carry that many streams.

The modes: ``full`` (1280 px, 5/s, the default), ``small`` (640 px, 2/s, remote sign-ins and phones), ``keyframes``
(only the key frames decoded, the cheaper "low" mode for a Pi), and ``hw`` (the Pi 4's hardware decoder,
``h264_v4l2m2m``, only where ffmpeg has it and it works).
"""
from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MODES: Dict[str, Tuple[List[str], str]] = {
    # name: (options before -i, filter)
    "full": ([], "fps=5,scale='min(1280,iw)':-2"),
    "small": ([], "fps=2,scale='min(640,iw)':-2"),
    "keyframes": (["-skip_frame", "nokey"], "scale='min(1280,iw)':-2"),
    "hw": (["-c:v", "h264_v4l2m2m"], "fps=5,scale='min(1280,iw)':-2"),
}


def find_ffmpeg(chosen: Optional[str]) -> Optional[str]:
    if chosen:
        return chosen
    for path in (os.environ.get("PRINTFARM_FFMPEG", "").strip(), "/opt/addons/ffmpeg"):
        if path and os.access(path, os.X_OK):
            return path
    return shutil.which("ffmpeg")


# Per encoder: the options that bring the clip closest to a camera's stream (High profile, CABAC, a steady 4 Mbit/s),
# then the plain ones should this build refuse them.
ENCODERS: Dict[str, List[List[str]]] = {
    "libx264": [["-profile:v", "high", "-preset", "veryfast", "-b:v", "4M", "-maxrate", "4M", "-bufsize", "8M"],
                ["-b:v", "4M"]],
    "libopenh264": [["-profile:v", "high", "-coder", "cabac", "-rc_mode", "bitrate", "-allow_skip_frames", "0",
                     "-b:v", "4M"], ["-b:v", "4M"]],
    "h264_v4l2m2m": [["-b:v", "4M"]],
    "h264_videotoolbox": [["-profile:v", "high", "-b:v", "4M"], ["-b:v", "4M"]],
}


def make_clip(ffmpeg: str, dest: Path, fps: int, seconds: int) -> str:
    """A 1080p H.264 clip with movement and noise all over, so the decoder works as on a real camera picture. Gives
    the encoder used."""
    encoders = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    enc = next((e for e in ENCODERS if f" {e} " in encoders), None)
    if enc is None:
        sys.exit("This ffmpeg has no H.264 encoder to make a test clip; give a recorded one with --input.")
    src = f"testsrc2=size=1920x1080:rate={fps},noise=alls=12:allf=t"
    print(f"Making a {seconds} s 1080p clip at {fps} pictures/s with {enc} ...", flush=True)
    for opts in ENCODERS[enc]:
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", src, "-t", str(seconds),
               "-c:v", enc, *opts, "-g", str(fps * 2), "-pix_fmt", "yuv420p", str(dest)]
        if subprocess.run(cmd).returncode == 0:
            return enc
    sys.exit(f"{enc} could not make the test clip; give a recorded one with --input.")


def describe(ffmpeg: str, clip: Path) -> str:
    """What the clip really is, from ffmpeg's own reading of it: codec, profile, size, pace and bit rate."""
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(clip)], capture_output=True, text=True).stderr
    video = next((ln.split("Video:", 1)[1].strip() for ln in err.splitlines() if "Video:" in ln), "unknown")
    rate = re.search(r"bitrate: (\d+) kb/s", err)
    total = f"{int(rate.group(1)) / 1000:.1f} Mbit/s" if rate else "unknown"
    return f"{video}; {total} in all"


def mode_works(ffmpeg: str, clip: Path, mode: str) -> bool:
    pre, vf = MODES[mode]
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", *pre, "-i", str(clip), "-t", "1", "-an", "-vf", vf,
           "-c:v", "mjpeg", "-f", "null", "-"]
    return subprocess.run(cmd, capture_output=True).returncode == 0


def run(ffmpeg: str, clip: Path, mode: str, streams: int, seconds: int) -> Dict[str, float]:
    pre, vf = MODES[mode]
    procs = []
    progress = []
    for _ in range(streams):
        fd, prog = tempfile.mkstemp(suffix=".progress")
        os.close(fd)
        progress.append(prog)
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-re", "-stream_loop", "-1", *pre, "-i", str(clip),
               "-t", str(seconds), "-an", "-vf", vf, "-c:v", "mjpeg", "-q:v", "5", "-f", "mpjpeg",
               "-progress", prog, "-"]
        procs.append(subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL))
    start = time.monotonic()
    cpu = 0.0
    for p in procs:
        _pid, _status, usage = os.wait4(p.pid, 0)
        p.returncode = 0
        cpu += usage.ru_utime + usage.ru_stime
    wall = time.monotonic() - start
    speeds = []
    for prog in progress:
        text = Path(prog).read_text()
        os.unlink(prog)
        found = re.findall(r"speed=\s*([\d.]+)x", text)
        speeds.append(float(found[-1]) if found else 0.0)
    return {"cpu_stream": 100.0 * cpu / wall / streams, "machine": 100.0 * cpu / wall / (os.cpu_count() or 1),
            "speed": min(speeds) if speeds else 0.0}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ffmpeg", help="the ffmpeg to measure (default: as the app finds it)")
    ap.add_argument("--input", help="a recorded H.264 clip from a camera, in place of the made one")
    ap.add_argument("--fps", type=int, default=30, help="pictures per second of the made clip (15 or 30)")
    ap.add_argument("--seconds", type=int, default=20, help="how long each run lasts")
    ap.add_argument("--streams", default="1,2,4", help="numbers of streams side by side, e.g. 1,2,4")
    ap.add_argument("--modes", default="full,small,keyframes,hw", help="which modes, of: " + ",".join(MODES))
    args = ap.parse_args()

    ffmpeg = find_ffmpeg(args.ffmpeg)
    if not ffmpeg:
        sys.exit("No ffmpeg found. Give it with --ffmpeg, or install the camera add-on first.")
    version = subprocess.run([ffmpeg, "-hide_banner", "-version"], capture_output=True, text=True).stdout.split("\n")[0]
    print(f"Machine: {platform.machine()}, {os.cpu_count()} cores, {platform.platform()}")
    cpu_name = ""
    try:
        cpu_name = next((ln.split(":", 1)[1].strip() for ln in Path("/proc/cpuinfo").read_text().splitlines()
                         if ln.startswith(("model name", "Model"))), "")
    except OSError:
        pass
    if cpu_name:
        print(f"CPU: {cpu_name}")
    print(f"ffmpeg: {version}")

    with tempfile.TemporaryDirectory() as tmp:
        clip = Path(args.input) if args.input else Path(tmp) / "camera.mp4"
        if not args.input:
            enc = make_clip(ffmpeg, clip, args.fps, min(args.seconds, 20))
            print(f"Clip: made with {enc}: {describe(ffmpeg, clip)}")
            print("A made clip is a lower bound; a camera's own stream may cost more (measure one with --input).")
        else:
            print(f"Clip: {clip.name}: {describe(ffmpeg, clip)}")
        print(f"\n{'mode':<10} {'streams':>7} {'cpu/stream':>11} {'machine':>8} {'speed':>6}")
        for mode in [m.strip() for m in args.modes.split(",") if m.strip()]:
            if mode not in MODES:
                sys.exit(f"Unknown mode {mode}")
            if not mode_works(ffmpeg, clip, mode):
                print(f"{mode:<10} {'-':>7}   not available with this ffmpeg or machine")
                continue
            for n in [int(x) for x in args.streams.split(",") if x.strip()]:
                r = run(ffmpeg, clip, mode, n, args.seconds)
                note = "" if r["speed"] >= 0.97 else "  (did not keep up)"
                print(f"{mode:<10} {n:>7} {r['cpu_stream']:>10.0f}% {r['machine']:>7.0f}% {r['speed']:>6.2f}{note}",
                      flush=True)


if __name__ == "__main__":
    main()
