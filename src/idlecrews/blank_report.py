"""Diagnostic scorecard & timeline analyzer for `logs/autoblank_debug.jsonl`.

Run anytime via:
    python -m idlecrews.blank_report
    python -m idlecrews.blank_report --sessions 3
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

from idlecrews.paths import get_logs_dir


def _session_duration_min(sess: List[Dict[str, Any]]) -> float:
    if len(sess) < 2:
        return 0.0
    e0, e1 = sess[0].get("epoch"), sess[-1].get("epoch")
    if isinstance(e0, (int, float)) and isinstance(e1, (int, float)) and e1 >= e0:
        return (float(e1) - float(e0)) / 60.0
    # Fallback when older rows lacked `epoch` -> parse HH:MM:SS consistently on both ends
    def _tod(row: Dict[str, Any]) -> float:
        ts = str(row.get("ts") or "00:00:00").split(" ")[-1]
        parts = ts.split(":")
        return (int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])) if len(parts) == 3 else 0.0
    t0, t1 = _tod(sess[0]), _tod(sess[-1])
    if t1 < t0:
        t1 += 86400.0
    return max(0.0, (t1 - t0) / 60.0)


def load_sessions(log_path: Path) -> List[List[Dict[str, Any]]]:
    rows: List[Dict[str, Any]] = []
    prev_path = log_path.with_suffix(".prev.jsonl")
    for p in (prev_path, log_path):
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue

    sessions: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    for r in rows:
        if r.get("event") == "startup_park" and cur:
            sessions.append(cur)
            cur = [r]
        else:
            cur.append(r)
    if cur:
        sessions.append(cur)
    return sessions


def summarize_session(sess: List[Dict[str, Any]]) -> Dict[str, Any]:
    ev_counts = Counter(r.get("event", "") for r in sess)
    moves = [r for r in sess if r.get("event") in ("relocate", "return_home")]
    reasons = Counter(r.get("reason") or r.get("event") for r in moves)
    size_actions = Counter(r.get("size_action", "unknown") for r in moves if "size_action" in r)
    verdicts = Counter(r.get("prev_verdict") or r.get("verdict") for r in sess if r.get("prev_verdict") or r.get("verdict"))

    dur_min = _session_duration_min(sess)
    quick_bounces = 0
    dirty_landings = 0
    for r in moves:
        dwell = r.get("dwell_sec")
        if isinstance(dwell, (int, float)) and dwell < 45.0 and r.get("reason") in ("side_invaded", "encroached_locked"):
            quick_bounces += 1
        old_s = r.get("old_sides")
        if isinstance(old_s, list) and any(isinstance(v, (int, float)) and v >= 0.35 for v in old_s):
            dirty_landings += 1

    moves_per_hr = (len(moves) / (dur_min / 60.0)) if dur_min >= 1.0 else float(len(moves))
    skips = ev_counts.get("dodge_skipped_no_clean_spot", 0)
    if quick_bounces >= 2 or moves_per_hr >= 25.0 or skips >= 15:
        grade = "BAD (churn/ping-pong)"
    elif quick_bounces == 1 or dirty_landings >= 2 or ev_counts.get("relocate", 0) > 0 and any(r.get("reason") == "initial_autofit_shrink" for r in moves):
        grade = "OK (minor rough edges)"
    else:
        grade = "GOOD (calm & stable)"

    return {
        "start": sess[0].get("ts"),
        "end": sess[-1].get("ts"),
        "dur_min": round(dur_min, 1),
        "events": dict(ev_counts),
        "auto_moves": len(moves),
        "moves_per_hr": round(moves_per_hr, 1),
        "reasons": dict(reasons),
        "size_actions": dict(size_actions),
        "quick_bounces": quick_bounces,
        "dirty_landings": dirty_landings,
        "verdicts": dict(verdicts),
        "grade": grade,
    }


def format_report(sessions: List[List[Dict[str, Any]]], last_n: int = 2) -> str:
    out: List[str] = []
    if not sessions:
        return "No Auto-Blank logs found."
    pick = sessions[-max(1, last_n):]
    start_idx = len(sessions) - len(pick) + 1
    for i, sess in enumerate(pick, start=start_idx):
        st = summarize_session(sess)
        out.append(f"=== Session #{i}: {st['start']} .. {st['end']} ({st['dur_min']} min) | GRADE: {st['grade']} ===")
        out.append(
            f"  auto_moves={st['auto_moves']} ({st['moves_per_hr']}/hr) | reasons={st['reasons']} | "
            f"resize={st['size_actions']} | quick_bounces={st['quick_bounces']} | dirty_landings={st['dirty_landings']}"
        )
        out.append(f"  events={st['events']} | verdicts={st['verdicts']}")
        for r in sess[-18:]:
            ev = r.get("event", "")
            ts = r.get("ts", "")
            pk = r.get("live_pockets")
            pk_str = f" pockets={len(pk)}({r.get('blank_pct', '?')}%)" if isinstance(pk, list) else ""
            if ev == "relocate":
                ov = r.get("old_vis") or [0, 0, 0, 0]
                ns = r.get("new_spot") or [0, 0, 0, 0]
                sa = r.get("size_action") or f"area={r.get('area_ratio', '?')}x"
                vd = r.get("prev_verdict") or ""
                out.append(
                    f"  {ts} RELOCATE  [{r.get('reason')}/{r.get('move_kind')}] "
                    f"({ov[0]},{ov[1]} {ov[2]-ov[0]}x{ov[3]-ov[1]})->({ns[0]},{ns[1]} {ns[2]}x{ns[3]}) "
                    f"{sa} dwell={r.get('dwell_sec')}s dist={r.get('move_dist_px')}px cost={r.get('dest_cost')} "
                    f"trace={r.get('decision_trace')} {vd}{pk_str}"
                )
            elif ev == "return_home":
                ov = r.get("old_vis") or [0, 0, 0, 0]
                ns = r.get("new_spot") or [0, 0, 0, 0]
                out.append(
                    f"  {ts} RET_HOME  ({ov[0]},{ov[1]} {ov[2]-ov[0]}x{ov[3]-ov[1]})->({ns[0]},{ns[1]} {ns[2]}x{ns[3]}) "
                    f"dwell={r.get('dwell_sec')}s cost={r.get('dest_cost')}{pk_str}"
                )
            elif ev == "calm_heartbeat":
                v = r.get("vis") or [0, 0, 0, 0]
                out.append(
                    f"  {ts} HEARTBEAT dwell={r.get('dwell_sec')}s at ({v[0]},{v[1]} {v[2]-v[0]}x{v[3]-v[1]}) "
                    f"med={r.get('ring_med')} sides={r.get('sides')}{pk_str}"
                )
            elif ev in ("startup_park", "locked_in", "refuge_adopted", "manual_resize", "manual_snap", "dodge_skipped_no_clean_spot"):
                out.append(f"  {ts} {ev.upper():15s} { {k: v for k, v in r.items() if k not in ('ts', 'epoch', 'event', 'win_rect')} }")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze IdleCrews Auto-Blank diagnostic logs")
    ap.add_argument("--log", default=str(get_logs_dir() / "autoblank_debug.jsonl"))
    ap.add_argument("--sessions", type=int, default=2)
    args = ap.parse_args()
    sessions = load_sessions(Path(args.log))
    print(format_report(sessions, last_n=args.sessions))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
