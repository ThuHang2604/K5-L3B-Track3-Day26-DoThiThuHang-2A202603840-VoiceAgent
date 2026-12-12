# Bài nâng cao (chọn ít nhất 1)

Mỗi bài cần: code + test mới, cập nhật `ARCHITECTURE.md`, và số liệu trước/sau trong
`docs/EVALUATION.md`.

## A. Retrieval bằng embedding

Thay tìm kiếm từ khoá bằng embedding (ví dụ OpenAI `text-embedding-3-small`, cache vector ra
file). Giữ nguyên interface `KnowledgeBase.search(query, top_k, min_score) -> list[Hit]` để
`tools.py`, `evaluation.py` và test không phải đổi. So sánh `voice-agent eval` trước/sau, đặc
biệt với câu dùng từ đồng nghĩa (ví dụ "bot phản hồi chậm" ↔ "độ trễ").

## B. Thêm tool thứ hai

Thêm một tool có dữ liệu thay đổi, ví dụ `get_schedule(date)` đọc từ file JSON hoặc
`get_current_time()`. Viết logic thuần Python + test như `search_knowledge`, rồi đăng ký trong
`bot.py`. Cập nhật system prompt để LLM biết khi nào dùng tool nào. Chứng minh bằng transcript.

## C. Đo latency tự động ✅ (đã làm)

> Cài đặt: `src/voice_agent/latency.py` (logic thuần + thống kê + đọc log),
> `src/voice_agent/latency_observer.py` (observer Pipecat), đăng ký trong `bot.py`,
> lệnh `voice-agent latency [paths] [--no-group]`, test `tests/test_latency.py`.

Viết một observer Pipecat (`pipecat.observers`) ghi thời điểm `UserStoppedSpeakingFrame` và
`BotStartedSpeakingFrame` cho mỗi lượt, tính latency và ghi vào transcript JSONL. Thêm lệnh
`voice-agent latency logs/transcript-*.jsonl` in trung bình và p90.

## D. Xử lý im lặng và kết thúc hội thoại

Dùng sự kiện `on_user_turn_idle` của user aggregator: sau N giây im lặng thì hỏi
"Bạn còn câu hỏi nào không?", lần hai thì chào và kết thúc. Thêm biến `.env` cho N.

## E. Speech-to-speech

Thay pipeline cascade bằng một model realtime speech-to-speech (Pipecat có service cho OpenAI
Realtime, Gemini Live). Giữ tool `search_knowledge`. So sánh latency, chất lượng tiếng Việt,
khả năng grounding và chi phí với cascade.
