"""Voice agent hỏi đáp — pipeline Pipecat.

    Mic ─► transport.input ─► STT ─► user aggregator ─► LLM (+tool search_knowledge)
         ─► TTS ─► transport.output ─► Loa
                                   └─► assistant aggregator (lưu lịch sử hội thoại)

Chạy:  voice-agent run      (hoặc: python -m voice_agent.bot)
Mở:    http://localhost:7860/client   (Pipecat Playground)
       http://localhost:7860/simple   (client tối giản, không cần tải gì từ c.daily.co)
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from loguru import logger
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import LLMRunFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.turns.user_mute.always_user_mute_strategy import AlwaysUserMuteStrategy
from pipecat.workers.runner import WorkerRunner

from .config import AgentConfig, load_config
from .knowledge import KnowledgeBase
from .latency_observer import LatencyObserver
from .prompts import build_system_prompt
from .services import build_llm, build_stt, build_tts, build_vad
from .tools import SEARCH_KNOWLEDGE, knowledge_tool_schema, make_knowledge_handler
from .transcript import TranscriptLogger

SIMPLE_CLIENT = Path(__file__).parent / "static" / "simple_client.html"


async def run_bot(
    transport: BaseTransport,
    runner_args: RunnerArguments,
    cfg: AgentConfig,
    transcript: TranscriptLogger | None = None,
    config_extra: dict[str, object] | None = None,
):
    """Dựng và chạy pipeline cho một phiên.

    ``transcript`` và ``config_extra`` chỉ dùng cho ``scripts/voice_bench.py`` (chạy đúng pipeline
    này với transport giả lập); phiên WebRTC bình thường không cần truyền.
    """
    transcript = transcript or TranscriptLogger(uuid.uuid4().hex[:8])
    session_id = transcript.session_id
    kb = KnowledgeBase.from_file(cfg.knowledge_path)
    logger.info("Session {} | KB {} mục | {}", session_id, len(kb), cfg.summary())
    # Record đầu phiên: nhãn cấu hình để `voice-agent latency` gom số liệu theo cấu hình.
    transcript.write("config", cfg.tuning_label(), **cfg.tuning_fields(), **(config_extra or {}))

    def on_turn_latency(turn):
        transcript.write("latency", f"{turn.latency_secs:.3f}", **turn.as_record())
        logger.info(
            "LATENCY {:.2f}s (endpointing {:.2f}s + response {:.2f}s)",
            turn.latency_secs,
            turn.endpointing_secs or 0.0,
            turn.response_secs or 0.0,
        )

    stt = build_stt(cfg)
    llm = build_llm(cfg, build_system_prompt(cfg))
    tts = build_tts(cfg)
    llm.register_function(SEARCH_KNOWLEDGE, make_knowledge_handler(kb, cfg))

    context = LLMContext(tools=ToolsSchema(standard_tools=[knowledge_tool_schema()]))
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=build_vad(cfg),
            # Không cho chen ngang: tắt mic phía agent trong lúc bot đang nói.
            user_mute_strategies=[] if cfg.allow_interruptions else [AlwaysUserMuteStrategy()],
        ),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        # enable_metrics: log TTFB/processing time của STT, LLM, TTS -> dùng cho bảng latency.
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        # Bài nâng cao C: đo latency từng lượt, ghi vào transcript JSONL.
        observers=[LatencyObserver(on_turn_latency)],
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        transcript.write("user", message.content)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        transcript.write("assistant", message.content, interrupted=message.interrupted)

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        if cfg.greeting:
            context.add_message({"role": "assistant", "content": cfg.greeting})
            transcript.write("assistant", cfg.greeting, greeting=True)
            await worker.queue_frames([TTSSpeakFrame(cfg.greeting)])
        else:
            context.add_message(
                {"role": "developer", "content": "Hãy chào và giới thiệu bản thân trong một câu."}
            )
            await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected — transcript: {}", transcript.path)
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Entry point mà Pipecat runner gọi cho mỗi phiên kết nối."""
    cfg = load_config()
    cfg.validate()
    transport_params = {
        "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    }
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args, cfg)


def add_simple_client_route(app) -> None:
    """Phục vụ client tối giản tại ``/simple`` trên cùng server với ``/api/offer``."""
    from fastapi.responses import FileResponse

    @app.get("/simple", include_in_schema=False)
    async def simple_client():
        return FileResponse(SIMPLE_CLIENT, media_type="text/html")


if __name__ == "__main__":
    # Pipecat runner nạp .env với override=True khi import, làm mất biến đặt trên dòng lệnh
    # (vd: KNOWLEDGE_PATH=... voice-agent run). Khôi phục để biến shell luôn được ưu tiên.
    shell_env = dict(os.environ)
    from pipecat.runner.run import app, main

    os.environ.update(shell_env)
    add_simple_client_route(app)
    main()
