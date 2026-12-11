import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USER", "carlotata")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUT_DIR = Path("dist")
OUT_DIR.mkdir(parents=True, exist_ok=True)

PALETTES = {
    "dark": {
        "bg": "none",
        "empty": "#161b22",
        "levels": ["#161b22", "#0e4429", "#006d32", "#26a641", "#39d353"],
        "snake_head": "#58a6ff",
        "snake_body": "#388bfd",
        "snake_tail": "#1f6feb",
    },
    "light": {
        "bg": "none",
        "empty": "#ebedf0",
        "levels": ["#ebedf0", "#9be9a8", "#40c463", "#30a14e", "#216e39"],
        "snake_head": "#0969da",
        "snake_body": "#218bff",
        "snake_tail": "#54aeff",
    },
}


def fetch_contributions_graphql(username: str, token: str):
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          contributionCalendar {
            weeks {
              contributionDays {
                contributionCount
                contributionLevel
                weekday
              }
            }
          }
        }
      }
    }
    """
    level_map = {
        "NONE": 0,
        "FIRST_QUARTILE": 1,
        "SECOND_QUARTILE": 2,
        "THIRD_QUARTILE": 3,
        "FOURTH_QUARTILE": 4,
    }
    payload = json.dumps({"query": query, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "growing-snake-generator",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    weeks = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
    grid = []
    for x, week in enumerate(weeks):
        col = [0] * 7
        for day in week["contributionDays"]:
            col[day["weekday"]] = level_map.get(day["contributionLevel"], 0)
        grid.append(col)
    return grid


def fetch_contributions_fallback(username: str):
    url = f"https://github.com/users/{username}/contributions"
    req = urllib.request.Request(url, headers={"User-Agent": "growing-snake-generator"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    matches = re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"', html)
    if not matches:
        matches = re.findall(r'data-level="(\d)"[^>]*data-date="(\d{4}-\d{2}-\d{2})"', html)
        matches = [(d, l) for l, d in matches]
    matches.sort(key=lambda t: t[0])
    grid = []
    col = []
    for _, lvl in matches:
        col.append(int(lvl))
        if len(col) == 7:
            grid.append(col)
            col = []
    if col:
        while len(col) < 7:
            col.append(0)
        grid.append(col)
    return grid if grid else [[0] * 7 for _ in range(52)]


def build_snake_path(grid):
    cols = len(grid)
    rows = 7
    targets = [(x, y) for x in range(cols) for y in range(rows) if grid[x][y] > 0]

    # Start at top-left (0, 0) as a 1-segment snake
    curr = (0, 0)
    path = [curr]
    eaten_at = {}  # (x, y) -> step_index
    remaining = set(targets)

    if curr in remaining:
        eaten_at[curr] = 0
        remaining.remove(curr)

    while remaining:
        # Pick nearest remaining green square (Manhattan distance, slight bias left-to-right)
        nxt = min(remaining, key=lambda p: (abs(p[0] - curr[0]) + abs(p[1] - curr[1]), p[0], p[1]))
        cx, cy = curr
        tx, ty = nxt
        while cx != tx:
            cx += 1 if tx > cx else -1
            path.append((cx, cy))
            if (cx, cy) in remaining:
                eaten_at[(cx, cy)] = len(path) - 1
                remaining.remove((cx, cy))
        while cy != ty:
            cy += 1 if ty > cy else -1
            path.append((cx, cy))
            if (cx, cy) in remaining:
                eaten_at[(cx, cy)] = len(path) - 1
                remaining.remove((cx, cy))
        curr = (cx, cy)

    # Exit smoothly to the right edge if needed
    cx, cy = curr
    for _ in range(3):
        if cx < cols - 1:
            cx += 1
            path.append((cx, cy))

    return path, eaten_at


def generate_svg(grid, path, eaten_at, theme: str) -> str:
    pal = PALETTES[theme]
    cols = len(grid)
    rows = 7
    cell = 12
    gap = 4
    step_px = cell + gap
    pad = 16
    width = cols * step_px - gap + pad * 2
    height = rows * step_px - gap + pad * 2

    total_steps = max(len(path), 2)
    # ~0.11s per step, clamped between 8s and 32s for smooth viewing
    duration = max(8.0, min(32.0, total_steps * 0.11))
    active_pct = 96.0

    def step_pct(step_idx: int) -> float:
        return (step_idx / total_steps) * active_pct

    # Logarithmic growth formula: L(n) = 1 + floor(4.5 * ln(1 + n / 3))
    # Starts at 1 segment, grows snappily early, tapers smoothly (max ~22 at 365 days)
    eaten_steps = sorted(eaten_at.values())
    unlock_step = [0]  # segment 0 (head) unlocked at step 0
    for eaten_count, s in enumerate(eaten_steps, start=1):
        target_len = 1 + math.floor(4.5 * math.log(1.0 + eaten_count / 3.0))
        while len(unlock_step) < target_len:
            unlock_step.append(max(1, s))
    num_segments = len(unlock_step)

    css_lines = []

    # Cell eaten animations locked to exact head arrival frame with steps(1, end)
    for (cx, cy), estep in eaten_at.items():
        pct = step_pct(estep)
        orig_fill = pal["levels"][grid[cx][cy]]
        css_lines.append(
            f".c-{cx}-{cy} {{ animation: e-{cx}-{cy} {duration:.2f}s steps(1, end) infinite; }}\n"
            f"@keyframes e-{cx}-{cy} {{"
            f"0% {{ fill: {orig_fill}; }}"
            f"{pct:.4f}% {{ fill: {pal['empty']}; }}"
            f"98%, 100% {{ fill: {orig_fill}; }}"
            f"}}"
        )

    # Always emit every step (stride = 1) so segments never teleport, skip corners, or detach
    for seg in range(num_segments):
        u_step = unlock_step[seg]
        frames = []
        if u_step > 0:
            upx, upy = path[max(0, u_step - seg)]
            utx = pad + upx * step_px
            uty = pad + upy * step_px
            frames.append(f"0% {{ transform: translate({utx}px,{uty}px); opacity: 0; }}")

        for idx in range(u_step, total_steps):
            pct = step_pct(idx)
            trail_idx = max(0, idx - seg)
            px, py = path[trail_idx]
            tx = pad + px * step_px
            ty = pad + py * step_px
            if idx == u_step:
                frames.append(f"{pct:.4f}% {{ transform: translate({tx}px,{ty}px); opacity: 1; }}")
            else:
                frames.append(f"{pct:.4f}% {{ transform: translate({tx}px,{ty}px); }}")

        # Hold final pose briefly at 96%, then hide cleanly at 98%..100%
        last_px, last_py = path[max(0, total_steps - 1 - seg)]
        ltx = pad + last_px * step_px
        lty = pad + last_py * step_px
        frames.append(f"96% {{ transform: translate({ltx}px,{lty}px); opacity: 1; }}")
        frames.append(f"98%, 100% {{ transform: translate({ltx}px,{lty}px); opacity: 0; }}")
        css_lines.append(
            f".s-{seg} {{ animation: m-{seg} {duration:.2f}s steps(1, end) infinite; }}\n"
            f"@keyframes m-{seg} {{ {' '.join(frames)} }}"
        )

    rects = []
    for x in range(cols):
        for y in range(rows):
            lvl = grid[x][y]
            rx = pad + x * step_px
            ry = pad + y * step_px
            cls = f' class="c-{x}-{y}"' if (x, y) in eaten_at else ""
            fill = pal["levels"][lvl]
            rects.append(f'  <rect x="{rx}" y="{ry}" width="{cell}" height="{cell}" rx="2.5" fill="{fill}"{cls}/>')

    # Draw snake segments from tail to head so head is always on top
    snake_rects = []
    for seg in reversed(range(num_segments)):
        if seg == 0:
            fill = pal["snake_head"]
            size = cell
            offset = 0
            rad = 3.5
        else:
            ratio = seg / max(1, num_segments - 1)
            fill = pal["snake_body"] if ratio < 0.65 else pal["snake_tail"]
            shrink = min(3.0, ratio * 3.0)
            size = cell - shrink
            offset = shrink / 2.0
            rad = 2.5
        snake_rects.append(
            f'  <rect x="{offset:.1f}" y="{offset:.1f}" width="{size:.1f}" height="{size:.1f}" rx="{rad}" fill="{fill}" class="s-{seg}" opacity="0"/>'
        )

    style_block = "\n".join(css_lines)
    grid_block = "\n".join(rects)
    snake_block = "\n".join(snake_rects)

    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" xmlns="http://www.w3.org/2000/svg">\n'
        f"  <style>\n{style_block}\n  </style>\n"
        f"{grid_block}\n"
        f"{snake_block}\n"
        f"</svg>\n"
    )


def main():
    if TOKEN:
        grid = fetch_contributions_graphql(USERNAME, TOKEN)
    else:
        grid = fetch_contributions_fallback(USERNAME)

    path, eaten_at = build_snake_path(grid)
    print(f"Grid: {len(grid)}x7 | Eaten cells: {len(eaten_at)} | Path steps: {len(path)}")

    for theme, fname in [
        ("dark", "github-contribution-grid-snake-dark.svg"),
        ("light", "github-contribution-grid-snake.svg"),
    ]:
        svg = generate_svg(grid, path, eaten_at, theme)
        (OUT_DIR / fname).write_text(svg, encoding="utf-8")
        print(f"Wrote {OUT_DIR / fname} ({len(svg)} bytes)")


if __name__ == "__main__":
    main()
