"""CLI: voice-agent {check, ask, eval, latency, run, submission-check}."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

from .config import PROJECT_ROOT, ConfigError, load_config
from .evaluation import accuracy, load_cases, run_eval
from .knowledge import KnowledgeBase
from .latency import collect, expand_paths, format_report
from .tools import search_knowledge

EVAL_PATH = PROJECT_ROOT / "eval" / "questions.json"

# Ngưỡng của checklist nộp bài (xem README, mục "Nộp bài").
MIN_KB_ENTRIES = 15
MIN_EVAL_CASES = 15
MIN_OUT_OF_SCOPE = 3
MIN_EVAL_ACCURACY = 0.8
VIDEO_REPORT = "report/README.md"
DRIVE_FILE_LINK = re.compile(r"https://drive\.google\.com/(?:file/d/|open\?id=)[\w-]+")


def count_todos(text: str) -> int:
    """Số chỗ còn ``TODO`` chưa điền. Chữ ``TODO`` nằm trong dấu backtick chỉ là lời giải thích."""
    return re.sub(r"`[^`\n]*`", "", text).count("TODO")


def cmd_check(args: argparse.Namespace) -> int:
    try:
        cfg = load_config()
        for key, value in cfg.summary().items():
            print(f"  {key:<18} {value}")
        cfg.validate()
        kb = KnowledgeBase.from_file(cfg.knowledge_path)
    except (ConfigError, ValueError) as exc:
        print(f"\n✗ {exc}")
        return 1
    print(f"\n✓ Cấu hình hợp lệ. Knowledge base: {len(kb)} mục.")
    if args.online:
        failed = 0
        for provider in sorted(cfg.required_providers()):
            ok, detail = ping_provider(cfg, provider)
            failed += not ok
            print(f"{'✓' if ok else '✗'} {provider}: {detail}")
        if failed:
            return 1
    print("Chạy: voice-agent run")
    return 0


def ping_provider(cfg, provider: str) -> tuple[bool, str]:
    """Gọi một API rẻ (liệt kê model) để xác nhận key dùng được. Không tốn token."""
    import httpx

    key = cfg.api_key(provider)
    requests = {
        "openai": (
            (
                cfg.llm_base_url.rstrip("/")
                if cfg.llm_base_url and provider == cfg.llm_provider
                else "https://api.openai.com/v1"
            )
            + "/models",
            {"Authorization": f"Bearer {key}"},
        ),
        "anthropic": (
            "https://api.anthropic.com/v1/models",
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
        ),
        "deepgram": ("https://api.deepgram.com/v1/projects", {"Authorization": f"Token {key}"}),
        "cartesia": (
            "https://api.cartesia.ai/voices",
            {"X-API-Key": key, "Cartesia-Version": "2025-04-16"},
        ),
    }
    url, headers = requests[provider]
    try:
        status = httpx.get(url, headers=headers, timeout=15).status_code
    except httpx.HTTPError as exc:
        return False, f"không kết nối được ({exc.__class__.__name__})"
    if status == 200:
        return True, "key hợp lệ"
    if status in (401, 403):
        return False, f"key bị từ chối (HTTP {status})"
    if status == 429:
        return False, "hết quota / bị giới hạn (HTTP 429)"
    return False, f"HTTP {status}"


def cmd_ask(args: argparse.Namespace) -> int:
    cfg = load_config()
    kb = KnowledgeBase.from_file(cfg.knowledge_path)
    result = search_knowledge(kb, cfg, " ".join(args.question))
    if not result["found"]:
        print("found=false → agent sẽ trả lời: chưa có thông tin trong tài liệu.")
        return 0
    for hit in result["results"]:
        print(f"[{hit['score']:.2f}] {hit['question']}\n       {hit['answer'][:160]}")
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    cfg = load_config()
    kb = KnowledgeBase.from_file(cfg.knowledge_path)
    results = run_eval(kb, cfg, load_cases(args.path))
    for r in results:
        mark = "✓" if r.passed else "✗"
        print(f"{mark} [{r.score:.2f}] {r.case.question!r}\n    expect={r.case.expect!r}")
        if not r.passed:
            print(f"    got   ={r.got!r}")
    acc = accuracy(results)
    print(f"\nRetrieval accuracy: {acc:.0%} ({sum(r.passed for r in results)}/{len(results)})")
    return 0 if acc >= MIN_EVAL_ACCURACY else 1


def cmd_latency(args: argparse.Namespace) -> int:
    """In latency trung bình / p90 từ transcript, gom theo cấu hình (bài nâng cao C)."""
    paths = expand_paths(args.paths or [str(PROJECT_ROOT / "logs" / "transcript-*.jsonl")])
    if not paths:
        print("✗ Không tìm thấy transcript nào. Chạy `voice-agent run` và hỏi vài câu trước.")
        return 1
    missing = [p for p in paths if not p.is_file()]
    if missing:
        print(f"✗ Không tìm thấy file: {', '.join(map(str, missing))}")
        return 1
    reports = collect(paths, by_config=not args.no_group)
    print(format_report(reports))
    return 0 if any(r.latencies for r in reports.values()) else 1


def cmd_run(args: argparse.Namespace) -> int:
    """Chạy Pipecat runner. Runner cần ``bot()`` nằm trong module __main__."""
    try:
        load_config().validate()
    except ConfigError as exc:
        print(f"✗ {exc}\nSửa .env rồi chạy lại (kiểm tra bằng: voice-agent check).")
        return 1
    cmd = [sys.executable, "-m", "voice_agent.bot", "--host", args.host, "--port", str(args.port)]
    print(f"→ Mở trình duyệt: http://localhost:{args.port}/client  (Ctrl+C để dừng)")
    print(f"  Nếu /client kẹt 'Initializing…': http://localhost:{args.port}/simple")
    return subprocess.call(cmd, env=os.environ.copy())


def has_video_link(text: str) -> bool:
    """Có link file Google Drive không (chỉ kiểm tra dạng link, không kiểm tra quyền xem)."""
    return DRIVE_FILE_LINK.search(text) is not None


def submission_checks() -> list[tuple[str, bool, str]]:
    """Checklist tự động trước khi nộp. Trả về (tên, pass?, chi tiết)."""
    checks: list[tuple[str, bool, str]] = []

    def doc_done(rel: str) -> None:
        path = PROJECT_ROOT / rel
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        todos = count_todos(text)
        checks.append((f"{rel} đã hoàn thiện", bool(text) and todos == 0, f"còn {todos} TODO"))

    doc_done("ARCHITECTURE.md")
    doc_done("docs/EVALUATION.md")

    report = PROJECT_ROOT / VIDEO_REPORT
    report_text = report.read_text(encoding="utf-8") if report.exists() else ""
    checks.append(
        (
            f"{VIDEO_REPORT} có link video Google Drive",
            has_video_link(report_text),
            "chưa thấy link https://drive.google.com/file/d/...",
        )
    )

    try:
        cfg = load_config()
        kb = KnowledgeBase.from_file(cfg.knowledge_path)
        checks.append(
            (
                f"Knowledge base ≥ {MIN_KB_ENTRIES} mục",
                len(kb) >= MIN_KB_ENTRIES,
                f"{len(kb)} mục",
            )
        )
        cases = load_cases(EVAL_PATH)
        out_of_scope = sum(c.expect is None for c in cases)
        checks.append(
            (
                f"Eval ≥ {MIN_EVAL_CASES} câu, ≥ {MIN_OUT_OF_SCOPE} câu ngoài phạm vi",
                len(cases) >= MIN_EVAL_CASES and out_of_scope >= MIN_OUT_OF_SCOPE,
                f"{len(cases)} câu, {out_of_scope} ngoài phạm vi",
            )
        )
        acc = accuracy(run_eval(kb, cfg, cases))
        label = f"Retrieval accuracy ≥ {MIN_EVAL_ACCURACY:.0%}"
        checks.append((label, acc >= MIN_EVAL_ACCURACY, f"{acc:.0%}"))
    except (ConfigError, ValueError, OSError) as exc:
        checks.append(("Đọc được config/KB/eval", False, str(exc)))

    tracked = subprocess.run(
        ["git", "ls-files", ".env"], cwd=PROJECT_ROOT, capture_output=True, text=True
    ).stdout.strip()
    checks.append(("Không commit .env", not tracked, "file .env đang bị track!"))
    return checks


def cmd_submission_check(args: argparse.Namespace) -> int:
    checks = submission_checks()
    for name, ok, detail in checks:
        print(f"{'✓' if ok else '✗'} {name}" + ("" if ok else f"  — {detail}"))
    failed = sum(not ok for _, ok, _ in checks)
    print("\nSẵn sàng nộp bài." if not failed else f"\nCòn {failed} mục chưa đạt.")
    return 0 if not failed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voice-agent", description="Day 26 Voice Agent hỏi đáp")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Kiểm tra .env, API key, knowledge base")
    check.add_argument("--online", action="store_true", help="Gọi thử API để xác nhận key")
    check.set_defaults(func=cmd_check)

    ask = sub.add_parser("ask", help="Thử tool search_knowledge bằng text (offline)")
    ask.add_argument("question", nargs="+")
    ask.set_defaults(func=cmd_ask)

    ev = sub.add_parser("eval", help="Đo retrieval accuracy trên eval/questions.json (offline)")
    ev.add_argument("--path", default=EVAL_PATH)
    ev.set_defaults(func=cmd_eval)

    lat = sub.add_parser("latency", help="Latency TB/p90 từ logs/transcript-*.jsonl")
    lat.add_argument("paths", nargs="*", help="File/glob transcript (mặc định: logs/*.jsonl)")
    lat.add_argument("--no-group", action="store_true", help="Không tách theo cấu hình")
    lat.set_defaults(func=cmd_latency)

    run = sub.add_parser("run", help="Chạy voice agent, mở http://localhost:7860/client")
    run.add_argument("--host", default="localhost")
    run.add_argument("--port", type=int, default=7860)
    run.set_defaults(func=cmd_run)

    sub.add_parser("submission-check", help="Checklist trước khi nộp bài").set_defaults(
        func=cmd_submission_check
    )
    return parser


def _use_utf8_output() -> None:
    """Windows redirect/pipe dùng cp1252 sẽ crash khi in ✓ ✗ tiếng Việt; ép UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _use_utf8_output()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
