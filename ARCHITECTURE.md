# Voice Agent Architecture Record — "Trợ lý Luật Giao Thông"

Ghi quyết định kiểm chứng được (số liệu, file, lệnh), không ghi API key.
`voice-agent submission-check` fail nếu còn chữ `TODO`.

## 1. System overview

**Domain:** tra cứu mức phạt vi phạm giao thông **xe máy** theo Nghị định 168/2024/NĐ-CP (đã sửa
đổi bởi Nghị định 238/2026/NĐ-CP) và quy định điểm giấy phép lái xe trong Luật Trật tự, an toàn
giao thông đường bộ 2024.

**Người dùng mục tiêu:** người đi xe máy (sinh viên, người đi làm) muốn hỏi nhanh bằng giọng nói
"lỗi này phạt bao nhiêu, có bị trừ điểm không" khi đang ở ngoài đường hoặc vừa bị nhắc nhở.

**Phạm vi trả lời (19 mục trong `knowledge/faq.md`):** vượt đèn đỏ, vạch dừng, mũ bảo hiểm, điện
thoại, nồng độ cồn, quá tốc độ, ngược chiều, vỉa hè, xi nhan, sai làn, chở ba, không có/không mang
giấy tờ, bảo hiểm bắt buộc, gương chiếu hậu, đua xe, 12 điểm GPLX và phục hồi điểm, hiệu lực của
nghị định. **Ngoài phạm vi:** mức phạt ô tô, thủ tục hành chính khác, giá cả, thời tiết, tư vấn
khiếu nại một quyết định xử phạt cụ thể → từ chối lịch sự, gợi ý hỏi một lỗi xe máy.

```mermaid
flowchart LR
    U(["🧑 Người đi xe máy"]) -->|giọng nói| T1["WebRTC<br/>localhost:7860/client"]
    T1 --> VAD["Silero VAD + smart-turn"]
    VAD --> STT["Deepgram STT<br/>nova-3 · vi"]
    STT --> LLM["Groq LLM<br/>openai/gpt-oss-120b"]
    LLM <-->|search_knowledge| KB[("📚 knowledge/faq.md<br/>19 mục NĐ 168")]
    LLM --> TTS["Cartesia TTS<br/>sonic-3.6 · giọng tiếng Việt"]
    TTS --> T2["WebRTC"] -->|giọng nói| U
    LLM -.->|user / assistant| LOG[("📝 logs/transcript-*.jsonl")]
    OBS["LatencyObserver<br/>(bài nâng cao C)"] -.->|config + latency| LOG
```

Luồng một lượt: mic → WebRTC → VAD phát hiện im lặng `VAD_STOP_SECS` → smart-turn chốt hết lượt →
STT → LLM gọi `search_knowledge` → LLM trả lời ≤ 3 câu → TTS stream → loa. `LatencyObserver` theo
dõi frame `VADUserStoppedSpeakingFrame` / `UserStoppedSpeakingFrame` / `BotStartedSpeakingFrame` và
ghi latency mỗi lượt vào cùng file transcript.

## 2. Thành phần và cấu hình chốt

| Thành phần | Provider / model | Tham số chính | Lý do chọn |
| --- | --- | --- | --- |
| STT | Deepgram `nova-3` | `AGENT_LANGUAGE=vi` | Dùng được gói miễn phí; hỗ trợ tiếng Việt, streaming. Chất lượng nhận dạng xem mục 2 `docs/EVALUATION.md` |
| LLM | Groq `openai/gpt-oss-120b` (dự kiến chốt, quyết định theo số đo ở mục 4), gọi qua `LLM_BASE_URL=https://api.groq.com/openai/v1` | `LLM_TEMPERATURE=0.3`, `LLM_MAX_TOKENS=600` | Gói miễn phí, endpoint tương thích OpenAI, có function calling. Quan sát định tính khi thử bằng text (6 câu mỗi model, không phải số đo latency): `llama-3.3-70b-versatile` trả 404 với key này; `qwen/qwen3.8-27b` gọi sai tên tool ở câu "chở ba" (lỗi 400, 2/2 lần); `gpt-oss-20b` gọi tool 6/6 nhưng đọc sai đơn vị nồng độ cồn ("mg/ml" thay vì mg trên lít khí thở); `gpt-oss-120b` gọi tool 6/6, số và đơn vị đúng tài liệu. `max_tokens=600` vì gpt-oss dùng một phần token để suy luận: với 150, câu trả lời rỗng hoặc bị cắt |
| TTS | Cartesia `sonic-3.6` | `TTS_VOICE` = giọng tiếng Việt (UUID `311de63c-7fb4-4a21-b920-a006550b3c98`) | Dùng được gói miễn phí; có giọng tiếng Việt, streaming nên phát âm thanh sớm |
| VAD / turn-taking | Silero VAD + smart-turn của Pipecat | `VAD_STOP_SECS` theo mục 4, `VAD_CONFIDENCE=0.7`, `ALLOW_INTERRUPTIONS=true` | Câu hỏi về luật hay có ngập ngừng ("ờ… cho hỏi…"), cần cân bằng tốc độ và việc bị cắt lời |
| Knowledge base | 19 mục, tổng hợp NĐ 168/2024 + NĐ 238/2026 + Luật TTATGTĐB 2024 | `KB_TOP_K=3`, `KB_MIN_SCORE=0.2` | Heading viết theo từ người dân hay nói (nón bảo hiểm, cà vẹt, lấn làn, chở ba); 0.2 cho 92% offline (mục 4 `docs/EVALUATION.md`) |

## 3. Grounding và an toàn

- `prompts.py` bắt buộc gọi `search_knowledge` trước mọi câu hỏi kiến thức, cấm markdown/emoji,
  tối đa 3 câu. Đã thêm hai quy tắc cho domain luật:
  - kết quả tool không nói đúng lỗi người dùng hỏi thì coi như `found=false`, không ghép mục gần
    giống (chống lỗi "đăng ký kết hôn" khớp nhầm mục "giấy đăng ký xe", xem `docs/EVALUATION.md`);
  - giữ nguyên con số (mức tiền, số điểm, số tháng), không làm tròn hay tự suy ra.
- `found=false` → câu cố định "Xin lỗi, mình chưa có thông tin này trong tài liệu." + gợi ý hỏi lỗi
  xe máy khác.
- Persona (`AGENT_PERSONA`) giới hạn phạm vi xe máy, nói rõ ô tô chưa có thông tin, và nhắc thông
  tin chỉ để tham khảo. Kiến thức không đặt trong persona.
- Đầu `knowledge/faq.md` ghi nguồn, ngày tổng hợp (12/2026) và phạm vi áp dụng.
- Log chỉ ghi text từng lượt, nhãn cấu hình và số đo latency; không ghi audio, không ghi API key
  (`tuning_fields()` không chứa key, có test). `.env` và `logs/*` nằm trong `.gitignore`.

## 4. Thí nghiệm tuning

Latency = từ lúc người dùng ngừng nói đến khi bot phát âm thanh đầu tiên, đo tự động bằng
`LatencyObserver` (bài nâng cao C) và in bằng `voice-agent latency`, đối chiếu với TTFB trong log.
Mỗi cấu hình đặt `RUN_LABEL` riêng và hỏi cùng 5 câu:

1. "Xe máy vượt đèn đỏ phạt bao nhiêu?"
2. "Ờ… cho mình hỏi… không đội nón bảo hiểm thì sao?" (cố ý ngập ngừng)
3. "Nhậu xong chạy xe về bị thổi nồng độ cồn thì phạt thế nào?"
4. "Chở ba trên xe máy có bị trừ điểm không?"
5. "Giá xăng hôm nay bao nhiêu?" (ngoài phạm vi)

| # | Thay đổi so với baseline | Latency TB (s) | Số lần bị cắt lời | Đúng / tổng | Nhận xét |
| --- | --- | ---: | ---: | ---: | --- |
| 0 | Baseline: `.env` hiện tại (VAD 0.2, `max_tokens` 600, `gpt-oss-120b`; `RUN_LABEL=cfg0-baseline`) | TODO | TODO | TODO | TODO |
| 1 | `VAD_STOP_SECS=0.6` (`RUN_LABEL=cfg1-vad0.6`) | TODO | TODO | TODO | TODO |
| 2 | `VAD_STOP_SECS=1.0` (`RUN_LABEL=cfg2-vad1.0`) | TODO | TODO | TODO | TODO |
| 3 | VAD tốt nhất của #1/#2 + `LLM_MODEL=openai/gpt-oss-20b` (`RUN_LABEL=cfg3-oss20b`) | TODO | TODO | TODO | TODO |

Kết luận cấu hình chốt và trade-off: TODO

## 5. Failure policy

| Tình huống | Hành vi mong muốn | Đã kiểm tra? |
| --- | --- | --- |
| Câu hỏi ngoài tài liệu | Từ chối lịch sự, gợi ý hỏi một lỗi xe máy | Offline: 4/5 câu ngoài phạm vi trả `found=false`; câu còn lại được chặn bằng quy tắc 4 trong prompt. Bằng giọng nói: TODO |
| STT nghe sai / câu mơ hồ | Hỏi lại một câu ngắn ("Bạn hỏi lỗi nào ạ?") | TODO |
| Người dùng ngắt lời | Bot dừng ngay, nghe câu mới (`ALLOW_INTERRUPTIONS=true`, dùng tai nghe); lượt bị ngắt ghi `interrupted=true` | TODO |
| Provider lỗi 401/429/timeout | `voice-agent check --online` báo trước khi chạy; lúc đang chạy Pipecat log lỗi, người dùng nghe im lặng → kết nối lại | TODO |
| Người dùng im lặng lâu | Bot chờ, không tự nói (chưa làm bài nâng cao D) | TODO |

## 6. Reproducibility

- Phần mềm: Python 3.12.16 · `pipecat-ai` 1.18.0 · Windows 10/11, Git Bash, Chrome.
- Phần cứng/mạng khi đo: PC Windows (GTX 1650, chạy CPU vì toàn bộ STT/LLM/TTS gọi API), mạng
  Wi-Fi, server chạy `localhost`.
- Lệnh:
  ```bash
  python -m pip install -e ".[dev]"
  voice-agent check --online
  RUN_LABEL=cfg3-final voice-agent run     # mở http://localhost:7860/client
  voice-agent latency                       # latency TB/p90 theo từng RUN_LABEL
  voice-agent eval                          # retrieval offline
  ```
- Cấu hình chốt: `.env.example` + các thay đổi của cấu hình được chọn ở mục 4.
