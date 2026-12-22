"""Record docs/demo.gif: the project's commands typed into a terminal, their real output, then its charts.

Each command runs in a scratch copy of this folder, so results/ and docs/ here stay as they are. The terminal
is drawn with Pillow from what the commands really print, faster than real time; the clock in the corner
shows the real time each command took. Run from the project folder (the lab's own commands are among those
recorded, so nothing needs to be running first):

    python scripts/make_demo_gif.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent

# --- what this project's demo shows ---------------------------------------------------------------------
NAME = "AccessFlow"
COMMANDS = [
    "python -m accessflow check",
    "python -m accessflow year",
    'sed -n "/How the workflows did/,/Log rows/p" results/year/report.md',
]
SHOW: dict[str, int] = {}  # a command's last N lines only, for one that prints a lot
PICTURES = ["docs/year.png"]
CLEANUP: list[str] = []  # run afterwards, not shown: stopping what the demo started in the background
# ---------------------------------------------------------------------------------------------------------

WIDTH, HEIGHT, PAD, SIZE, LEADING = 1280, 680, 22, 15, 21
COLUMNS = 136
OUTPUT_SECONDS = 17.0  # the whole output, all commands together, at most this long in the GIF
BACKGROUND, TEXT, PROMPT, DIM = (24, 26, 33), (222, 224, 230), (125, 211, 140), (140, 146, 160)
FONTS = ["DejaVuSansMono.ttf", "Menlo.ttc", "Consolas.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]
SKIP = {".git", ".venv", ".cowrie", "node_modules", "__pycache__", ".terraform", ".pytest_cache", ".ruff_cache", "lab-run"}


def font() -> ImageFont.FreeTypeFont:
    for name in FONTS:
        try:
            return ImageFont.truetype(name, SIZE)
        except OSError:
            continue
    raise SystemExit("No monospaced font found: install DejaVu Sans Mono.")


def record(folder: Path) -> list[dict]:
    """Run each command in the scratch folder; keep every line it prints and when."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", COLUMNS=str(COLUMNS))
    runs = []
    for command in COMMANDS:
        start, lines = time.monotonic(), []
        proc = subprocess.Popen(command, shell=True, cwd=folder, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append((time.monotonic() - start, line.rstrip("\n").replace(str(folder), "~/" + ROOT.name)))
        code = proc.wait()
        if code:
            sys.exit(f"{command!r} exited {code}:\n" + "\n".join(text for _, text in lines[-20:]))
        keep = SHOW.get(command)
        if keep:
            lines = lines[-keep:]
        runs.append({"command": command, "seconds": time.monotonic() - start, "lines": lines})
        print(f"{command}: {len(lines)} lines in {runs[-1]['seconds']:.0f} s", file=sys.stderr)
    return runs


def wrap(text: str) -> list[str]:
    indent = len(text) - len(text.lstrip())
    return textwrap.wrap(text, COLUMNS, subsequent_indent=" " * (indent + 4), drop_whitespace=False) or [""]


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def frame(screen: list[str], face: ImageFont.FreeTypeFont, note: str = "") -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)
    for x, colour in ((PAD, (255, 95, 87)), (PAD + 20, (254, 188, 46)), (PAD + 40, (40, 200, 64))):
        draw.ellipse([x, 14, x + 12, 26], fill=colour)
    draw.text((PAD + 70, 12), NAME, font=face, fill=DIM)
    if note:
        draw.text((WIDTH - PAD - face.getlength(note), 12), note, font=face, fill=DIM)
    rows = (HEIGHT - 50) // LEADING
    for row, line in enumerate(screen[-rows:]):
        draw.text((PAD, 42 + row * LEADING), line, font=face, fill=PROMPT if line.startswith("$ ") else TEXT)
    return image


def picture(path: Path) -> Image.Image:
    shot = Image.open(path).convert("RGB")
    scale = min(WIDTH / shot.width, HEIGHT / shot.height)
    shot = shot.resize((round(shot.width * scale), round(shot.height * scale)), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (WIDTH, HEIGHT), (255, 255, 255))
    canvas.paste(shot, ((WIDTH - shot.width) // 2, (HEIGHT - shot.height) // 2))
    return canvas


def render(runs: list[dict], target: Path) -> None:
    face = font()
    frames: list[Image.Image] = []
    durations: list[int] = []
    screen: list[str] = []
    total = sum(max(r["seconds"], 1.0) for r in runs)
    pace = min(1.0, OUTPUT_SECONDS / total)  # GIF seconds per real second
    for r in runs:
        command, lines, real = r["command"], r["lines"], r["seconds"]
        step = max(1, len(command) // 25)  # typing takes about a second, however long the command
        for n in range(0, len(command) + step, step):
            frames.append(frame([*screen, "$ " + command[:n] + "▌"], face))
            durations.append(60)
        durations[-1] = 400
        screen.append("$ " + command)
        # A quiet stretch (a drill working before it reports) is cut short; the clock still shows the real time.
        shown, gif_time, length = 0, 0.0, max(min(real * pace, 2.5 + 0.12 * len(lines)), 0.6)
        while True:
            gif_time = min(gif_time + 0.25, length)
            now = gif_time / length * real
            while shown < len(lines) and lines[shown][0] <= now:
                screen += wrap(lines[shown][1])
                shown += 1
            frames.append(frame(screen, face, f"{clock(now)} real time"))
            durations.append(250)
            if gif_time >= length:
                break
        durations[-1] = 1800
    durations[-1] = 3500
    for path in PICTURES:
        frames.append(picture(ROOT / path))
        durations.append(4500)
    palette = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=128) for f in frames]
    palette[0].save(target, save_all=True, append_images=palette[1:], duration=durations, loop=0, optimize=True)
    print(f"{target}: {len(frames)} frames, {sum(durations) / 1000:.0f} s, {target.stat().st_size / 1e6:.1f} MB")


def main() -> None:
    saved = ROOT / "results" / "demo-run.json"
    if "--again" in sys.argv or not saved.exists():
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o755)  # the lab's own users (frr, postgres, mssql) read from here too
            scratch = Path(tmp) / ROOT.name
            shutil.copytree(ROOT, scratch, ignore=lambda _, names: [n for n in names if n in SKIP])
            try:
                runs = record(scratch)
            finally:
                for command in CLEANUP:
                    subprocess.run(command, shell=True, cwd=scratch, check=False, capture_output=True)
        saved.write_text(json.dumps(runs, indent=1) + "\n")
    else:
        runs = json.loads(saved.read_text())
    render(runs, ROOT / "docs" / "demo.gif")


if __name__ == "__main__":
    main()
