"""Đo latency từng lượt (bài nâng cao C) — phần logic thuần Python, không import Pipecat.

Một lượt có ba mốc thời gian (giây, wall clock):

    speech_end  = lúc người dùng thật sự ngừng nói  ≈ VAD stop − VAD_STOP_SECS
    turn_end    = lúc Pipecat chốt "người dùng đã nói xong" (UserStoppedSpeakingFrame)
    bot_start   = lúc bot phát âm thanh đầu tiên    (BotStartedSpeakingFrame)

    latency_secs     = bot_start − speech_end   (độ trễ người dùng cảm nhận)
    endpointing_secs = turn_end  − speech_end   (chờ VAD + smart-turn)
    response_secs    = bot_start − turn_end     (STT + LLM + tool + TTS + mạng)

``LatencyTracker`` là state machine nhận các mốc theo thứ tự; observer Pipecat
(``latency_observer.py``) chỉ là lớp mỏng gọi vào đây, nên test được offline.
Kết quả ghi vào transcript JSONL với ``role="latency"``; lệnh ``voice-agent latency``
đọc lại để in trung bình và p90.
"""

from __future__ import annotations

import glob
import json
import math
import statistics
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TurnLatency:
    latency_secs: float
    endpointing_secs: float | None
    response_secs: float | None

    def as_record(self) -> dict[str, float | None]:
        def r(v: float | None) -> float | None:
            return None if v is None else round(v, 3)

        return {
            "latency_secs": r(self.latency_secs),
            "endpointing_secs": r(self.endpointing_secs),
            "response_secs": r(self.response_secs),
        }


class LatencyTracker:
    """Ghép các mốc thời gian thành latency của từng lượt.

    - Nhiều lần VAD stop trong một lượt (người dùng ngập ngừng): giữ lần cuối.
    - Bot nói mà không có người dùng trước đó (câu chào): bỏ qua.
    - Người dùng nói lại trước khi bot kịp trả lời: lượt cũ bị huỷ, chờ mốc mới.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._speech_end: float | None = None
        self._turn_end: float | None = None

    def user_started(self) -> None:
        # Người dùng nói tiếp (hoặc chen ngang): mốc ngừng nói cũ không còn đúng.
        self.reset()

    def vad_stopped(self, at: float, stop_secs: float) -> None:
        self._speech_end = at - max(stop_secs, 0.0)

    def turn_ended(self, at: float) -> None:
        self._turn_end = at
        if self._speech_end is None or self._speech_end > at:
            # Không thấy VAD stop (vd: provider tự endpoint): lấy chính turn_end làm mốc.
            self._speech_end = at

    def bot_started(self, at: float) -> TurnLatency | None:
        if self._turn_end is None or self._speech_end is None:
            return None
        result = TurnLatency(
            latency_secs=at - self._speech_end,
            endpointing_secs=self._turn_end - self._speech_end,
            response_secs=at - self._turn_end,
        )
        self.reset()
        if result.latency_secs < 0:
            return None
        return result


# --------------------------------------------------------------------- thống kê
@dataclass(frozen=True)
class LatencyStats:
    count: int
    mean: float
    p50: float
    p90: float
    min: float
    max: float


def percentile(values: list[float], q: float) -> float:
    """Percentile kiểu nearest-rank (q trong [0, 100]). Danh sách rỗng → ValueError."""
    if not values:
        raise ValueError("Không có số liệu latency")
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def summarize(values: list[float]) -> LatencyStats:
    if not values:
        raise ValueError("Không có số liệu latency")
    return LatencyStats(
        count=len(values),
        mean=statistics.fmean(values),
        p50=percentile(values, 50),
        p90=percentile(values, 90),
        min=min(values),
        max=max(values),
    )


# -------------------------------------------------------------------- đọc log
@dataclass
class ConfigReport:
    label: str
    latencies: list[float]
    endpointing: list[float]
    response: list[float]
    user_turns: int = 0
    interrupted_turns: int = 0
    sessions: int = 0


def expand_paths(patterns: list[str]) -> list[Path]:
    """Mở rộng glob (PowerShell không tự expand ``logs/*.jsonl``), bỏ trùng, giữ thứ tự."""
    seen: dict[Path, None] = {}
    for pattern in patterns:
        matches = glob.glob(pattern) if any(ch in pattern for ch in "*?[") else [pattern]
        for match in sorted(matches):
            seen.setdefault(Path(match), None)
    return list(seen)


def collect(paths: list[Path], by_config: bool = True) -> dict[str, ConfigReport]:
    """Gom latency theo cấu hình (record ``role="config"`` đầu mỗi phiên)."""
    reports: dict[str, ConfigReport] = {}
    for path in paths:
        label = "all"
        rows = [
            json.loads(line)
            for line in Path(path).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        for row in rows:
            if by_config and row.get("role") == "config":
                label = str(row.get("text") or "unknown")
        report = reports.setdefault(label, ConfigReport(label, [], [], []))
        report.sessions += 1
        for row in rows:
            role = row.get("role")
            if role == "latency" and row.get("latency_secs") is not None:
                report.latencies.append(float(row["latency_secs"]))
                if row.get("endpointing_secs") is not None:
                    report.endpointing.append(float(row["endpointing_secs"]))
                if row.get("response_secs") is not None:
                    report.response.append(float(row["response_secs"]))
            elif role == "user":
                report.user_turns += 1
            elif role == "assistant" and row.get("interrupted"):
                report.interrupted_turns += 1
    return reports


def format_report(reports: dict[str, ConfigReport]) -> str:
    lines = []
    for report in reports.values():
        lines.append(
            f"[{report.label}]  phiên={report.sessions}  lượt người dùng={report.user_turns}  "
            f"bot bị ngắt={report.interrupted_turns}"
        )
        if not report.latencies:
            lines.append("  (chưa có record latency — chạy bản bot có LatencyObserver)")
            continue
        s = summarize(report.latencies)
        lines.append(
            f"  latency  n={s.count}  mean={s.mean:.2f}s  p50={s.p50:.2f}s  "
            f"p90={s.p90:.2f}s  min={s.min:.2f}s  max={s.max:.2f}s"
        )
        for name, values in (("endpointing", report.endpointing), ("response", report.response)):
            if values:
                part = summarize(values)
                lines.append(f"  {name:<11} mean={part.mean:.2f}s  p90={part.p90:.2f}s")
    return "\n".join(lines)
