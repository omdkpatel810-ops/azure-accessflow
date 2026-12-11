"""The year's report (results/year/report.md) and chart (docs/year.png)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from accessflow.hr.people import TZ

SURFACE, INK, INK2, GRID = "#fcfcfb", "#1f1e1c", "#52514e", "#e1e0d9"
TRIGGERS = {
    "timer": ("#2a78d6", "a timer the workflows set"),
    "hr": ("#d9822b", "HR's notice"),
    "sweep": ("#3f9c5a", "the 5-minute sweep"),
    "nightly": ("#8a6bbf", "the nightly pass"),
}


def when(t: float) -> str:
    return datetime.fromtimestamp(t, TZ).strftime("%d %b %H:%M")


def markdown(summary: dict[str, Any], cases: dict[str, int], alerts: list[dict[str, Any]]) -> str:
    h, m, lv, g = summary["hires"], summary["moves"], summary["leavers"], summary["graph"]
    lines = [
        "# The simulated year",
        "",
        "## What HR's year held",
        "",
        "| Case | Count |",
        "|---|---:|",
        *[f"| {k} | {v} |" for k, v in cases.items()],
        "",
        "## How the workflows did",
        "",
        "Measured from the Graph stand-in's own state after every run, from each worker's last moment of work (or HR's entry, if later).",
        "",
        "| | Count | Done | Median | Slowest | Within 15 minutes | Done by |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for label, s in (("Hires: account on, with the job's groups", h), ("Moves: the new job's groups", m), ("Leavers: all access gone", lv)):
        by = ", ".join(f"{TRIGGERS.get(k, (None, k))[1]} {v}" for k, v in s["triggers"].items())
        lines.append(f"| {label} | {s['count']} | {s['done']} | {s['median_s']} s | {s['slowest_s']} s | {s['within_15_min']} | {by} |")
    o, a = summary["onboarding"], summary["leaver_attempts"]
    lines += [
        "",
        f"- Leavings HR entered late, each done this long after HR entered it: {', '.join(f'{x} s' for x in summary['backdated_leavers_done_after_entry_s'])}.",
        f"- Graph: {g['requests']:,} requests, {g['retries']:,} retries (2% throttled on purpose, new accounts 4 s to appear), {g['failures']} failures.",
        f"- HR notices lost on purpose (1 in 100): {summary['lost_notices']}.",
        f"- Onboarding: {o['verified']} hires verified and given a pass; {o['name_mismatch']} sent to HR because their ID didn't match; {o['credentials']} employee credentials issued, {o['credentials_revoked']} revoked when their holders left.",
        f"- Leavers who tried their old account: {a['tried']}, all refused: {a['refused'] == a['tried']}.",
        f"- Log rows: {', '.join(f'{k} {v:,}' for k, v in summary['log_rows'].items())}.",
        "",
        "## Alerts",
        "",
        "| When | Rule | Severity | About |",
        "|---|---|---|---|",
    ]
    for x in alerts:
        about = x.get("UserPrincipalName") or x.get("Upn") or x.get("WorkerId") or ""
        extra = f" ({x['Group']}, by {x['Actor']})" if x.get("Group") else (f" (by {x['Actor']})" if x.get("Actor") else "")
        lines.append(f"| {when(x['at'])} | {x['name']} | {x['severity']} | {about}{extra} |")
    return "\n".join(lines) + "\n"


def chart(obligations: list[dict[str, Any]], path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    leavers = sorted((o for o in obligations if o["kind"] == "leave" and o["seconds"] is not None), key=lambda o: o["since"])
    fig, ax = plt.subplots(figsize=(10, 4.2), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    for trigger, (color, label) in TRIGGERS.items():
        pts = [(datetime.fromtimestamp(o["since"], TZ), o["seconds"]) for o in leavers if o["trigger"].split(":")[0] == trigger]
        if pts:
            ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=22, color=color, label=f"{label} ({len(pts)})", edgecolors=SURFACE, linewidths=0.6, zorder=3)
    ax.set_yscale("symlog", linthresh=1)
    ax.set_ylim(0, 1200)
    ax.axhline(900, color=INK2, linewidth=1, linestyle="--", zorder=1)
    ax.text(1.0, 900, " 15 minutes", transform=ax.get_yaxis_transform(), color=INK2, fontsize=8, va="center", ha="left")
    ax.set_ylabel("seconds the access outlived them", fontsize=8, color=INK2)
    ax.set_title(f"Every leaver of the year: {len(leavers)}, slowest {max(o['seconds'] for o in leavers):.0f} s", fontsize=10, color=INK, loc="left")
    ax.grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.tick_params(colors=INK2, labelsize=8)
    import matplotlib.dates as mdates

    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b", tz=TZ))
    fig.legend(*ax.get_legend_handles_labels(), frameon=False, fontsize=8, loc="upper right", ncol=4)
    fig.tight_layout(rect=(0, 0, 0.97, 0.92))
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
