"""Test bài nâng cao C: đo latency tự động (tracker, thống kê, đọc log, observer, CLI)."""

from __future__ import annotations

import json

import pytest

from voice_agent.cli import main
from voice_agent.config import load_config
from voice_agent.latency import (
    LatencyTracker,
    collect,
    expand_paths,
    format_report,
    percentile,
    summarize,
)
from voice_agent.transcript import TranscriptLogger


# ------------------------------------------------------------------ tracker
def test_tracker_measures_from_real_speech_end():
    t = LatencyTracker()
    t.vad_stopped(at=10.6, stop_secs=0.6)  # người dùng thật sự ngừng nói lúc 10.0
    t.turn_ended(at=10.8)
    turn = t.bot_started(at=11.9)
    assert turn is not None
    assert turn.latency_secs == pytest.approx(1.9)
    assert turn.endpointing_secs == pytest.approx(0.8)
    assert turn.response_secs == pytest.approx(1.1)


def test_tracker_ignores_greeting_without_user_turn():
    assert LatencyTracker().bot_started(at=5.0) is None


def test_tracker_counts_each_turn_once():
    t = LatencyTracker()
    t.vad_stopped(1.2, 0.2)
    t.turn_ended(1.3)
    assert t.bot_started(2.0) is not None
    assert t.bot_started(2.1) is None  # frame BotStarted lặp lại không tạo lượt mới


def test_tracker_resets_when_user_keeps_talking():
    t = LatencyTracker()
    t.vad_stopped(1.2, 0.2)  # ngập ngừng
    t.user_started()  # nói tiếp
    t.vad_stopped(3.2, 0.2)
    t.turn_ended(3.4)
    assert t.bot_started(4.0).latency_secs == pytest.approx(1.0)


def test_tracker_without_vad_uses_turn_end():
    t = LatencyTracker()
    t.turn_ended(2.0)
    turn = t.bot_started(2.5)
    assert turn.latency_secs == pytest.approx(0.5) and turn.endpointing_secs == 0


# ------------------------------------------------------------------ thống kê
def test_percentile_nearest_rank():
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    assert percentile(values, 50) == 5.0
    assert percentile(values, 90) == 9.0
    assert percentile([3.0], 90) == 3.0


def test_summarize_and_empty():
    s = summarize([1.0, 2.0, 3.0])
    assert (s.count, s.mean, s.min, s.max) == (3, 2.0, 1.0, 3.0)
    with pytest.raises(ValueError):
        summarize([])


# ------------------------------------------------------------------ đọc log
def _session(tmp_path, sid, label, latencies, interrupted=0):
    log = TranscriptLogger(sid, log_dir=tmp_path)
    log.write("config", label, vad_stop_secs=0.2)
    for i, value in enumerate(latencies):
        log.write("user", f"câu {i}")
        log.write(
            "latency",
            f"{value:.3f}",
            latency_secs=value,
            endpointing_secs=0.3,
            response_secs=value - 0.3,
        )
        log.write("assistant", "trả lời", interrupted=i < interrupted)
    return log.path


def test_collect_groups_by_config(tmp_path):
    a = _session(tmp_path, "a1", "baseline", [1.0, 2.0])
    b = _session(tmp_path, "b1", "vad0.6", [3.0], interrupted=1)
    c = _session(tmp_path, "a2", "baseline", [3.0])
    reports = collect([a, b, c])
    assert set(reports) == {"baseline", "vad0.6"}
    base = reports["baseline"]
    assert base.sessions == 2 and base.latencies == [1.0, 2.0, 3.0] and base.user_turns == 3
    assert reports["vad0.6"].interrupted_turns == 1
    text = format_report(reports)
    assert "[baseline]" in text and "mean=2.00s" in text


def test_collect_without_grouping(tmp_path):
    a = _session(tmp_path, "a1", "x", [1.0])
    b = _session(tmp_path, "b1", "y", [2.0])
    assert list(collect([a, b], by_config=False)) == ["all"]


def test_old_transcript_without_latency_is_reported(tmp_path):
    path = tmp_path / "transcript-old.jsonl"
    path.write_text(json.dumps({"role": "user", "text": "hi"}) + "\n", encoding="utf-8")
    assert "chưa có record latency" in format_report(collect([path]))


def test_expand_paths_handles_glob(tmp_path):
    _session(tmp_path, "s1", "x", [1.0])
    _session(tmp_path, "s2", "x", [1.0])
    paths = expand_paths([str(tmp_path / "transcript-*.jsonl")])
    assert [p.name for p in paths] == ["transcript-s1.jsonl", "transcript-s2.jsonl"]


def test_cli_latency_command(tmp_path, capsys):
    path = _session(tmp_path, "c1", "cfg-test", [1.2, 1.4])
    assert main(["latency", str(path)]) == 0
    out = capsys.readouterr().out
    assert "[cfg-test]" in out and "n=2" in out
    assert main(["latency", str(tmp_path / "khong-co.jsonl")]) == 1


# ------------------------------------------------------------------ config label
def test_tuning_label_from_env(base_env):
    assert load_config({**base_env, "RUN_LABEL": "cfg1"}).tuning_label() == "cfg1"
    auto = load_config({**base_env, "VAD_STOP_SECS": "0.6"}).tuning_label()
    assert "vad=0.6" in auto
    assert "sk-" not in json.dumps(load_config(base_env).tuning_fields())


# ------------------------------------------------------------------ observer Pipecat
async def test_observer_dedupes_broadcast_frames():
    from pipecat.frames.frames import (
        BotStartedSpeakingFrame,
        UserStoppedSpeakingFrame,
        VADUserStoppedSpeakingFrame,
    )
    from pipecat.observers.base_observer import FramePushed
    from pipecat.processors.frame_processor import FrameDirection

    from voice_agent.latency_observer import LatencyObserver

    now = {"t": 0.0}
    turns = []
    observer = LatencyObserver(turns.append, clock=lambda: now["t"])

    def pushed(frame, direction=FrameDirection.DOWNSTREAM):
        return FramePushed(None, None, frame, direction, 0)

    async def broadcast(cls, **kwargs):
        down, up = cls(**kwargs), cls(**kwargs)
        down.broadcast_sibling_id, up.broadcast_sibling_id = up.id, down.id
        await observer.on_push_frame(pushed(down))
        await observer.on_push_frame(pushed(down))  # processor kế tiếp push lại
        await observer.on_push_frame(pushed(up, FrameDirection.UPSTREAM))

    await broadcast(VADUserStoppedSpeakingFrame, stop_secs=0.2, timestamp=10.2)
    now["t"] = 10.4
    await broadcast(UserStoppedSpeakingFrame)
    now["t"] = 11.5
    await broadcast(BotStartedSpeakingFrame)

    assert len(turns) == 1
    assert turns[0].latency_secs == pytest.approx(1.5)
    assert turns[0].endpointing_secs == pytest.approx(0.4)
