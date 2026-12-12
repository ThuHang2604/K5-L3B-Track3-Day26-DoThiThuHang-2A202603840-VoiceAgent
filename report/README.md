# Báo cáo nộp bài

## Người nộp

- Họ tên và MSSV (hoặc tên nhóm): Đỗ Thị Thu Hằng — 2A202603840 (làm cá nhân)
- Lớp (L3A / L3B): L3B
- Domain đã chọn: Tra cứu mức phạt vi phạm giao thông xe máy theo Nghị định 168/2024/NĐ-CP
  (sửa đổi bởi Nghị định 238/2026/NĐ-CP) và điểm giấy phép lái xe
- Bài nâng cao đã làm: **C — Đo latency tự động** (`src/voice_agent/latency.py`,
  `src/voice_agent/latency_observer.py`, lệnh `voice-agent latency`, `tests/test_latency.py`)
- Provider (gói miễn phí): LLM Groq `openai/gpt-oss-120b` (dự kiến chốt), STT Deepgram `nova-3`,
  TTS Cartesia `sonic-3.6` giọng tiếng Việt

## Video demo

Dài 1–2 phút, có đủ: một câu trả lời đúng, một câu ngoài phạm vi bị từ chối, một lần ngắt lời bot.
Đặt quyền *Bất kỳ ai có đường liên kết đều xem được*.

Link video: <dán link Google Drive vào đây>

## Khai báo sử dụng AI

| Công cụ | Dùng cho phần nào |
| --- | --- |
| Claude (claude.ai) | Tổng hợp và kiểm chứng mức phạt từ nguồn web cho `knowledge/faq.md`; viết `eval/questions.json`; viết code + test bài nâng cao C (`latency.py`, `latency_observer.py`, lệnh `voice-agent latency`); bổ sung quy tắc grounding trong `prompts.py`; soạn khung `ARCHITECTURE.md`, `docs/EVALUATION.md` |
| Claude Code (trên máy cá nhân) | Hỗ trợ chạy lệnh, đọc transcript trong `logs/` để điền bảng. Số liệu latency, transcript và kết quả đánh giá bằng giọng nói đều lấy từ các lần chạy thật trên máy |
