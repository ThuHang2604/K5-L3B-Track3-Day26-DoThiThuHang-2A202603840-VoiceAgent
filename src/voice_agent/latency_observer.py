"""Observer Pipecat ghi latency mỗi lượt vào transcript (bài nâng cao C).

Lắng nghe frame đi qua pipeline (không sửa frame):

- ``VADUserStartedSpeakingFrame``   → người dùng bắt đầu nói (huỷ mốc cũ)
- ``VADUserStoppedSpeakingFrame``   → VAD thấy im lặng đủ ``stop_secs``
- ``UserStoppedSpeakingFrame``      → Pipecat chốt hết lượt người dùng
- ``BotStartedSpeakingFrame``       → bot phát âm thanh đầu tiên

Frame "broadcast" được đẩy cả upstream lẫn downstream (hai bản sao có
``broadcast_sibling_id`` trỏ nhau) và mỗi processor push lại một lần, nên observer
lọc trùng theo id trước khi đưa vào ``LatencyTracker``.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed

from .latency import LatencyTracker, TurnLatency

_WATCHED = (
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
    UserStoppedSpeakingFrame,
    BotStartedSpeakingFrame,
)


class LatencyObserver(BaseObserver):
    def __init__(
        self,
        on_turn: Callable[[TurnLatency], None],
        clock: Callable[[], float] = time.time,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self._on_turn = on_turn
        self._clock = clock
        self._tracker = LatencyTracker()
        self._seen: deque[int] = deque(maxlen=256)

    def _first_time(self, frame) -> bool:
        ids = {frame.id, getattr(frame, "broadcast_sibling_id", None)} - {None}
        if any(i in self._seen for i in ids):
            return False
        self._seen.append(frame.id)
        return True

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if not isinstance(frame, _WATCHED) or not self._first_time(frame):
            return
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._tracker.user_started()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            at = getattr(frame, "timestamp", None) or self._clock()
            self._tracker.vad_stopped(at, getattr(frame, "stop_secs", 0.0) or 0.0)
        elif isinstance(frame, UserStoppedSpeakingFrame):
            self._tracker.turn_ended(self._clock())
        elif isinstance(frame, BotStartedSpeakingFrame):
            turn = self._tracker.bot_started(self._clock())
            if turn is not None:
                self._on_turn(turn)
