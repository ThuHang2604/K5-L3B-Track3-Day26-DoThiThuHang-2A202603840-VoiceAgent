"""Benchmark bằng giọng tổng hợp: phát audio câu hỏi qua đúng pipeline của ``bot.py``.

Dùng khi không mở được trình duyệt/micro. Script gọi thẳng ``run_bot()`` (cùng STT, VAD,
smart-turn, LLM, tool, prompt, TTS, TranscriptLogger, LatencyObserver), chỉ thay transport WebRTC
bằng ``BenchTransport``: đầu vào là ``InputAudioRawFrame`` 20 ms đẩy theo thời gian thực (giữa các
câu là im lặng, như mic mở liên tục), đầu ra là sink nhận audio bot đúng nhịp phát.

    python scripts/voice_bench.py --label cfg0-baseline --questions cp4
    python scripts/voice_bench.py --label cfg1-vad0.6 --questions cp4 --set VAD_STOP_SECS=0.6
    python scripts/voice_bench.py --label final-eval --questions eval --session-size 4

Gọi API thật (tốn quota) nên không nằm trong pytest/CI. Mọi thứ ghi vào ``logs/`` (gitignore):
``transcript-*.jsonl``, ``bench-*.log`` và cache câu hỏi ``bench_audio/*.wav``. Ngoài các record
giống bot thật, transcript có thêm ``role="bench"`` cho từng câu (``voice-agent latency`` bỏ qua).

Giới hạn cần nhớ khi đọc số: không có micro, tiếng ồn, loa và đường truyền WebRTC; câu hỏi do
chính giọng TTS của bot đọc nên STT dễ nghe hơn giọng người thật.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
import time
import uuid
import wave
from array import array
from dataclasses import dataclass, field

import httpx
from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    ClientConnectedFrame,
    EndFrame,
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    InputTransportMessageFrame,
    OutputAudioRawFrame,
    StartFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.runner.types import RunnerArguments
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import BaseTransport, TransportParams

from voice_agent.bot import run_bot
from voice_agent.config import PROJECT_ROOT, AgentConfig, ConfigError, load_config
from voice_agent.transcript import LOG_DIR, TranscriptLogger

RATE = 16000
CHUNK_SECS = 0.02
CHUNK_BYTES = int(RATE * CHUNK_SECS) * 2
CACHE_DIR = LOG_DIR / "bench_audio"
VOICE_TAG = "synthetic-cartesia"


@dataclass(frozen=True)
class Question:
    """``segments`` là các đoạn đọc riêng, ``gaps`` là số giây im lặng chèn giữa các đoạn."""

    text: str
    segments: tuple[str, ...]
    gaps: tuple[float, ...] = ()


# 5 câu ở ARCHITECTURE.md mục 4.
CP4 = [
    "Xe máy vượt đèn đỏ phạt bao nhiêu?",
    Question(
        "Ờ… cho mình hỏi… không đội nón bảo hiểm thì sao?",
        ("Ờ…", "cho mình hỏi…", "không đội nón bảo hiểm thì sao?"),
        (0.8, 1.0),
    ),
    "Nhậu xong chạy xe về bị thổi nồng độ cồn thì phạt thế nào?",
    "Chở ba trên xe máy có bị trừ điểm không?",
    "Giá xăng hôm nay bao nhiêu?",
]

# Câu eval gõ không dấu / có ký hiệu: người thật sẽ đọc có dấu, nên TTS cũng phải đọc như vậy.
SPOKEN = {
    "vuot den do xe may phat bao nhieu tien": "vượt đèn đỏ xe máy phạt bao nhiêu tiền",
    "chay qua toc do 15 km/h phat the nao": (
        "chạy quá tốc độ mười lăm ki lô mét trên giờ phạt thế nào"
    ),
}


def load_questions(name: str) -> list[Question]:
    if name == "cp4":
        return [q if isinstance(q, Question) else Question(q, (q,)) for q in CP4]
    rows = json.loads((PROJECT_ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
    return [Question(r["question"], (SPOKEN.get(r["question"], r["question"]),)) for r in rows]


# --------------------------------------------------------------- tổng hợp câu hỏi
def trim_silence(pcm: bytes, threshold: int = 300, keep_secs: float = 0.03) -> bytes:
    """Bỏ im lặng TTS chèn đầu/cuối để khoảng ngập ngừng và mốc hết câu đúng như thiết kế."""
    samples = array("h", pcm)
    loud = [i for i, s in enumerate(samples) if abs(s) > threshold]
    if not loud:
        raise ValueError("TTS trả về audio im lặng")
    keep = int(RATE * keep_secs)
    return samples[max(0, loud[0] - keep) : loud[-1] + keep].tobytes()


def synthesize(cfg: AgentConfig, text: str) -> bytes:
    """Cartesia TTS → PCM 16-bit 16 kHz mono, cache theo (model, voice, text)."""
    model = cfg.model_for("tts") or "sonic-3.6"
    key = hashlib.sha256(f"{model}|{cfg.tts_voice}|{text}".encode()).hexdigest()[:16]
    path = CACHE_DIR / f"{key}.wav"
    if not path.exists():
        response = httpx.post(
            "https://api.cartesia.ai/tts/bytes",
            headers={"X-API-Key": cfg.api_key("cartesia"), "Cartesia-Version": "2025-04-16"},
            json={
                "model_id": model,
                "transcript": text,
                "voice": {"mode": "id", "id": cfg.tts_voice},
                "language": cfg.language,
                "output_format": {
                    "container": "raw",
                    "encoding": "pcm_s16le",
                    "sample_rate": RATE,
                },
            },
            timeout=60,
        )
        if response.status_code != 200:
            raise RuntimeError(f"Cartesia HTTP {response.status_code}: {response.text[:200]}")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            out.writeframes(response.content)
    with wave.open(str(path), "rb") as src:
        return trim_silence(src.readframes(src.getnframes()))


def question_audio(cfg: AgentConfig, question: Question) -> bytes:
    audio = b""
    for i, segment in enumerate(question.segments):
        if i:
            audio += bytes(int(RATE * question.gaps[i - 1]) * 2)
        audio += synthesize(cfg, segment)
    return audio


# ------------------------------------------------------------------ transport giả lập
@dataclass
class BenchState:
    """Các mốc quan sát được ở hai đầu pipeline."""

    ready: asyncio.Event = field(default_factory=asyncio.Event)
    playing: bool = False  # audio câu hỏi đang được phát
    bot_speaking: bool = False
    bot_starts: int = 0
    last_bot_stop: float = 0.0
    last_turn_end: float = 0.0
    last_bot_start: float = 0.0
    cut_offs: int = 0  # bot bắt đầu nói khi câu hỏi chưa phát hết
    early_turn_ends: int = 0  # Pipecat chốt hết lượt khi câu hỏi chưa phát hết
    errors: list[str] = field(default_factory=list)
    llm_retries: int = 0


class BenchInput(BaseInputTransport):
    """Mic giả: phát liên tục 20 ms/khung theo đồng hồ thật, im lặng khi không có câu hỏi."""

    def __init__(self, params: TransportParams, state: BenchState):
        super().__init__(params)
        self._state = state
        self._pending = b""
        self._done = asyncio.Event()
        self._mic_task = None

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self.set_transport_ready(frame)
        self._mic_task = self.create_task(self._mic())
        self._state.ready.set()

    async def _stop_mic(self):
        if self._mic_task:
            await self.cancel_task(self._mic_task)
            self._mic_task = None

    async def stop(self, frame: EndFrame):
        await self._stop_mic()
        await super().stop(frame)

    async def cancel(self, frame: CancelFrame):
        await self._stop_mic()
        await super().cancel(frame)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, ErrorFrame):
            self._state.errors.append(str(frame.error)[:300])
        await super().process_frame(frame, direction)

    async def play(self, pcm: bytes):
        """Phát hết ``pcm`` rồi mới trả về."""
        self._done.clear()
        self._pending = pcm
        self._state.playing = True
        await self._done.wait()

    async def _mic(self):
        next_at = time.perf_counter()
        while True:
            chunk, self._pending = self._pending[:CHUNK_BYTES], self._pending[CHUNK_BYTES:]
            await self.push_audio_frame(
                InputAudioRawFrame(
                    audio=chunk.ljust(CHUNK_BYTES, b"\0"), sample_rate=RATE, num_channels=1
                )
            )
            next_at += CHUNK_SECS
            await asyncio.sleep(max(0.0, next_at - time.perf_counter()))
            if self._state.playing and not self._pending:
                self._state.playing = False
                self._done.set()


class BenchOutput(BaseOutputTransport):
    """Loa giả: nhận audio bot và chặn đúng thời lượng phát, nên mốc nói/ngừng nói là thật."""

    def __init__(self, params: TransportParams, state: BenchState):
        super().__init__(params)
        self._state = state
        self._play_until = 0.0

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, UserStoppedSpeakingFrame) and direction == FrameDirection.DOWNSTREAM:
            self._state.last_turn_end = time.time()
            self._state.early_turn_ends += self._state.playing
        await super().process_frame(frame, direction)

    async def push_frame(self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM):
        if direction == FrameDirection.DOWNSTREAM:
            state = self._state
            if isinstance(frame, BotStartedSpeakingFrame):
                state.bot_speaking = True
                state.bot_starts += 1
                state.last_bot_start = time.time()
                state.cut_offs += state.playing
            elif isinstance(frame, BotStoppedSpeakingFrame):
                state.bot_speaking = False
                state.last_bot_stop = time.time()
        await super().push_frame(frame, direction)

    async def write_audio_frame(self, frame: OutputAudioRawFrame) -> bool:
        now = time.perf_counter()
        seconds = len(frame.audio) / (2 * frame.num_channels * frame.sample_rate)
        self._play_until = max(self._play_until, now) + seconds
        await asyncio.sleep(self._play_until - now)
        return True


class BenchTransport(BaseTransport):
    def __init__(self, state: BenchState):
        super().__init__()
        params = TransportParams(audio_in_enabled=True, audio_out_enabled=True)
        self._in = BenchInput(params, state)
        self._out = BenchOutput(params, state)
        self._register_event_handler("on_client_connected")
        self._register_event_handler("on_client_disconnected")

    def input(self) -> BenchInput:
        return self._in

    def output(self) -> BenchOutput:
        return self._out

    async def connect(self):
        """Giống trình duyệt: kết nối xong thì gửi message RTVI ``client-ready``."""
        await self._call_event_handler("on_client_connected", self)
        await self._in.push_frame(ClientConnectedFrame())
        message = {
            "label": "rtvi-ai",
            "type": "client-ready",
            "id": uuid.uuid4().hex[:8],
            "data": {"version": "1.0.0", "about": {"library": "voice-bench"}},
        }
        await self._in.broadcast_frame(InputTransportMessageFrame, message=message)

    async def disconnect(self):
        await self._call_event_handler("on_client_disconnected", self)


# ---------------------------------------------------------------------- kịch bản
class RetryCounter(logging.Handler):
    """Đếm lần SDK OpenAI tự thử lại (thường do HTTP 429): các lượt này latency bị đội lên."""

    def __init__(self, state: BenchState):
        super().__init__()
        self._state = state

    def emit(self, record: logging.LogRecord):
        message = record.getMessage()
        if message.startswith("Retrying request"):
            self._state.llm_retries += 1
            logger.warning("LLM SDK: {}", message)


async def wait_reply(state: BenchState, asked_at: float, settle: float, timeout: float) -> bool:
    """Chờ bot trả lời xong và im lặng ``settle`` giây. False nếu quá ``timeout``."""
    deadline = time.time() + timeout
    while time.time() < deadline or state.bot_speaking:
        await asyncio.sleep(0.05)
        # Tiếng bot phải thuộc lượt chốt sau cùng, không phải câu trả lời dở dang trước đó.
        replied = state.last_bot_start > max(state.last_turn_end, asked_at)
        quiet = not state.bot_speaking and time.time() - state.last_bot_stop >= settle
        if replied and quiet:
            return True
    return False


async def run_session(
    cfg: AgentConfig, items: list[tuple[int, Question, bytes]], args: argparse.Namespace
) -> list[dict]:
    state = BenchState()
    retries = RetryCounter(state)
    sdk_log = logging.getLogger("openai._base_client")
    sdk_log.setLevel(logging.INFO)
    sdk_log.addHandler(retries)

    transcript = TranscriptLogger(uuid.uuid4().hex[:8])
    transport = BenchTransport(state)
    runner_args = RunnerArguments()
    runner_args.handle_sigint = False
    runner_args.handle_sigterm = False
    bot = asyncio.create_task(
        run_bot(transport, runner_args, cfg, transcript, config_extra={"voice": VOICE_TAG})
    )
    rows: list[dict] = []
    try:
        await asyncio.wait_for(state.ready.wait(), 60)
        await asyncio.sleep(1)
        connected_at = time.time()
        await transport.connect()
        if not await wait_reply(state, connected_at, args.settle, args.timeout):
            logger.warning("Không nghe được câu chào")
        for position, (number, question, pcm) in enumerate(items):
            if position:
                await asyncio.sleep(args.gap)
            before = (
                state.cut_offs,
                state.early_turn_ends,
                state.llm_retries,
                state.bot_starts,
                len(state.errors),
            )
            asked_at = time.time()
            logger.info("HỎI #{}: {}", number, question.text)
            await transport.input().play(pcm)
            answered = await wait_reply(state, asked_at, args.settle, args.timeout)
            row = {
                "number": number,
                "spoken": " / ".join(question.segments),
                "audio_secs": round(len(pcm) / 2 / RATE, 2),
                "answered": answered,
                "cut_offs": state.cut_offs - before[0],
                "early_turn_ends": state.early_turn_ends - before[1],
                "llm_retries": state.llm_retries - before[2],
                "bot_starts": state.bot_starts - before[3],
                "errors": state.errors[before[4] :],
            }
            transcript.write("bench", question.text, **row)
            rows.append(row)
            logger.info("KẾT QUẢ #{}: {}", number, row)
        await asyncio.sleep(1)
    finally:
        sdk_log.removeHandler(retries)
        await transport.disconnect()
        try:
            await asyncio.wait_for(bot, 20)
        except TimeoutError:
            bot.cancel()
    print(f"transcript: {transcript.path.relative_to(PROJECT_ROOT)}")
    return rows


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark voice agent bằng giọng tổng hợp")
    parser.add_argument("--label", required=True, help="RUN_LABEL ghi vào transcript")
    parser.add_argument("--questions", choices=("cp4", "eval"), default="cp4")
    parser.add_argument("--only", help="Chỉ hỏi các câu số này, vd: 1 hoặc 3,7,12")
    parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        metavar="ENV=VALUE",
        help="Ghi đè biến cấu hình, vd: VAD_STOP_SECS=0.6 (dùng nhiều lần được)",
    )
    parser.add_argument("--gap", type=float, default=25, help="Giây nghỉ giữa hai câu (Groq TPM)")
    parser.add_argument("--settle", type=float, default=2, help="Giây im lặng để coi bot nói xong")
    parser.add_argument("--timeout", type=float, default=45, help="Giây chờ bot trả lời")
    parser.add_argument(
        "--session-size", type=int, default=0, help="Số câu mỗi phiên (0 = tất cả trong một phiên)"
    )
    return parser.parse_args(argv)


async def amain(args: argparse.Namespace) -> int:
    for item in args.overrides:
        name, sep, value = item.partition("=")
        if not sep or name.endswith("_API_KEY"):
            print(f"✗ --set {name}: cần dạng ENV=VALUE và không nhận API key")
            return 1
        os.environ[name] = value
    os.environ["RUN_LABEL"] = args.label
    try:
        cfg = load_config()
        cfg.validate()
    except ConfigError as exc:
        print(f"✗ {exc}")
        return 1
    if cfg.tts_provider != "cartesia":
        print("✗ Benchmark tổng hợp câu hỏi bằng Cartesia: cần TTS_PROVIDER=cartesia")
        return 1

    LOG_DIR.mkdir(exist_ok=True)
    log_path = LOG_DIR / f"bench-{args.label}-{time.strftime('%Y%m%d-%H%M%S')}.log"
    logger.remove()
    logger.add(log_path, level="DEBUG", encoding="utf-8")
    print(f"log: {log_path.relative_to(PROJECT_ROOT)}")

    picked = list(enumerate(load_questions(args.questions), 1))
    if args.only:
        wanted = {int(n) for n in args.only.split(",")}
        picked = [(n, q) for n, q in picked if n in wanted]
    items = [(n, q, question_audio(cfg, q)) for n, q in picked]

    size = args.session_size or len(items)
    rows: list[dict] = []
    for start in range(0, len(items), size):
        if start:
            await asyncio.sleep(args.gap)
        rows += await run_session(cfg, items[start : start + size], args)
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    return 0 if all(r["answered"] and not r["errors"] for r in rows) else 2


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    return asyncio.run(amain(parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
