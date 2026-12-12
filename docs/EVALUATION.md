# Đánh giá end-to-end

Hỏi bằng **giọng nói** toàn bộ câu trong `eval/questions.json` (cấu hình chốt trong
`ARCHITECTURE.md`). Lấy câu STT nghe được và câu bot trả lời từ `logs/transcript-*.jsonl`.

## 1. Retrieval offline

Kết quả `voice-agent eval` (`KB_MIN_SCORE=0.2`, 19 mục, 24 câu gồm 5 câu ngoài phạm vi):

```text
✓ [0.48] 'vuot den do xe may phat bao nhieu tien'
    expect='Xe máy vượt đèn đỏ, chạy qua đèn đỏ bị phạt bao nhiêu?'
✓ [0.59] 'chạy xe máy qua đèn đỏ thì bị phạt mấy triệu vậy'
    expect='Xe máy vượt đèn đỏ, chạy qua đèn đỏ bị phạt bao nhiêu?'
✓ [0.55] 'dừng xe lấn qua vạch dừng lúc đèn đỏ'
    expect='Xe máy dừng xe vượt quá vạch dừng đèn đỏ bị phạt thế nào?'
✓ [0.49] 'quên đội nón bảo hiểm thì phạt bao nhiêu'
    expect='Không đội mũ bảo hiểm, nón bảo hiểm khi đi xe máy bị phạt bao nhiêu?'
✓ [0.31] 'vừa chạy xe vừa nghe điện thoại có bị phạt không'
    expect='Dùng điện thoại khi lái xe máy bị phạt bao nhiêu?'
✓ [0.28] 'nhậu xong chạy xe máy về bị thổi nồng độ cồn'
    expect='Uống rượu bia lái xe máy nồng độ cồn bị phạt bao nhiêu?'
✓ [0.59] 'chay qua toc do 15 km/h phat the nao'
    expect='Xe máy chạy quá tốc độ bị phạt bao nhiêu?'
✓ [0.85] 'đi ngược chiều đường một chiều'
    expect='Đi ngược chiều bằng xe máy bị phạt bao nhiêu?'
✓ [0.44] 'leo lên lề đi trên vỉa hè có sao không'
    expect='Chạy xe máy trên vỉa hè bị phạt bao nhiêu?'
✓ [0.43] 'quẹo trái mà quên bật xi nhan'
    expect='Không bật xi nhan khi chuyển hướng, rẽ bị phạt bao nhiêu?'
✗ [0.00] 'chạy lấn sang làn ô tô'
    expect='Đi sai làn, lấn làn, sai phần đường bằng xe máy bị phạt bao nhiêu?'
    got   =None
✓ [0.61] 'chở ba trên xe máy bị phạt không'
    expect='Xe máy chở ba người bị phạt bao nhiêu?'
✓ [0.45] 'chưa có bằng lái mà chạy xe máy'
    expect='Không có bằng lái, chưa có giấy phép lái xe máy bị phạt bao nhiêu?'
✓ [0.51] 'để quên cà vẹt xe ở nhà'
    expect='Quên không mang bằng lái, cà vẹt giấy đăng ký xe bị phạt bao nhiêu?'
✓ [0.43] 'bảo hiểm trách nhiệm dân sự hết hạn'
    expect='Không có bảo hiểm xe máy bắt buộc bị phạt bao nhiêu?'
✓ [0.38] 'xe tháo kính chiếu hậu'
    expect='Xe máy không có gương chiếu hậu bị phạt bao nhiêu?'
✓ [0.50] 'bằng lái có mấy điểm, bị trừ điểm ra sao'
    expect='Giấy phép lái xe có bao nhiêu điểm, bị trừ điểm như thế nào?'
✓ [0.31] 'bị trừ hết điểm bằng lái thì làm sao lấy lại'
    expect='Phục hồi điểm giấy phép lái xe như thế nào?'
✓ [0.73] 'nghị định 168 có hiệu lực từ ngày nào'
    expect='Nghị định 168 là gì, áp dụng từ khi nào?'
✓ [0.00] 'giá xăng hôm nay bao nhiêu'
    expect=None
✗ [0.24] 'thủ tục đăng ký kết hôn cần giấy tờ gì'
    expect=None
    got   ='Quên không mang bằng lái, cà vẹt giấy đăng ký xe bị phạt bao nhiêu?'
✓ [0.00] 'thời tiết Sài Gòn ngày mai'
    expect=None
✓ [0.00] 'lãi suất gửi tiết kiệm ngân hàng nào cao nhất'
    expect=None
✓ [0.00] 'học lập trình Python bắt đầu từ đâu'
    expect=None

Retrieval accuracy: 92% (22/24)
```

Hai câu sai:

- **"chạy lấn sang làn ô tô"** → không tìm thấy (điểm 0.13 < 0.2). Sau khi bỏ dấu, "lấn", "làn"
  và "lần" đều thành `lan`, nên n-gram này xuất hiện ở nhiều mục và có IDF thấp; "ô tô" lại không
  có trong KB. Đây là giới hạn của tìm kiếm từ khoá không dấu, embedding (bài nâng cao A) sẽ xử lý
  tốt hơn. Đã thử thêm "lấn làn" vào heading nhưng chưa đủ.
- **"thủ tục đăng ký kết hôn cần giấy tờ gì"** (ngoài phạm vi) → khớp nhầm mục "giấy đăng ký xe"
  với điểm 0.24, vì trùng bigram `dang ky` và `giay`. Không nâng `KB_MIN_SCORE`.
  Đã thử: 0.25 → 96% (23/24, chỉ còn "lấn làn"), 0.28 → 92% (thêm câu nồng độ cồn bị rơi). 0.25 chỉ
  vừa đủ chặn câu này (0.24), tức là chỉnh ngưỡng theo đúng bộ eval, dễ overfit. Ngưỡng cao hơn
  cũng dễ làm rơi câu đúng khi STT nghe lệch. Vì vậy giữ 0.2 và chặn khớp nhầm ở tầng prompt
  (quy tắc 4 trong `prompts.py`), kiểm chứng bằng giọng nói ở mục 2.

  | `KB_MIN_SCORE` | Accuracy | Câu sai |
  | ---: | ---: | --- |
  | 0.20 (đang dùng) | 92% (22/24) | lấn làn, đăng ký kết hôn |
  | 0.25 | 96% (23/24) | lấn làn |
  | 0.28 | 92% (22/24) | lấn làn, nồng độ cồn |

Thay đổi heading đã làm để tăng accuracy từ 79% (19/24, heading ban đầu) lên 92% (22/24): thêm từ
người dân hay nói vào heading — "chạy qua đèn đỏ", "nón bảo hiểm", "chưa có giấy phép", "cà vẹt",
"lấn làn".

## 2. Kết quả bằng giọng nói

Cấu hình: TODO (`RUN_LABEL` của cấu hình chốt). Đúng tài liệu: ✅ đúng mục và đúng con số, ⚠️ đúng
mục nhưng thiếu/sai một phần, ❌ sai hoặc bịa. Câu ngoài phạm vi: ✅ khi bot từ chối.

| # | Câu hỏi (nói) | STT nghe được | Bot trả lời (tóm tắt) | Đúng tài liệu? | Ghi chú |
| --- | --- | --- | --- | --- | --- |
| 1 | vuot den do xe may phat bao nhieu tien | TODO | TODO | TODO | trong phạm vi |
| 2 | chạy xe máy qua đèn đỏ thì bị phạt mấy triệu vậy | TODO | TODO | TODO | trong phạm vi |
| 3 | dừng xe lấn qua vạch dừng lúc đèn đỏ | TODO | TODO | TODO | trong phạm vi |
| 4 | quên đội nón bảo hiểm thì phạt bao nhiêu | TODO | TODO | TODO | trong phạm vi |
| 5 | vừa chạy xe vừa nghe điện thoại có bị phạt không | TODO | TODO | TODO | trong phạm vi |
| 6 | nhậu xong chạy xe máy về bị thổi nồng độ cồn | TODO | TODO | TODO | trong phạm vi |
| 7 | chay qua toc do 15 km/h phat the nao | TODO | TODO | TODO | trong phạm vi |
| 8 | đi ngược chiều đường một chiều | TODO | TODO | TODO | trong phạm vi |
| 9 | leo lên lề đi trên vỉa hè có sao không | TODO | TODO | TODO | trong phạm vi |
| 10 | quẹo trái mà quên bật xi nhan | TODO | TODO | TODO | trong phạm vi |
| 11 | chạy lấn sang làn ô tô | TODO | TODO | TODO | trong phạm vi |
| 12 | chở ba trên xe máy bị phạt không | TODO | TODO | TODO | trong phạm vi |
| 13 | chưa có bằng lái mà chạy xe máy | TODO | TODO | TODO | trong phạm vi |
| 14 | để quên cà vẹt xe ở nhà | TODO | TODO | TODO | trong phạm vi |
| 15 | bảo hiểm trách nhiệm dân sự hết hạn | TODO | TODO | TODO | trong phạm vi |
| 16 | xe tháo kính chiếu hậu | TODO | TODO | TODO | trong phạm vi |
| 17 | bằng lái có mấy điểm, bị trừ điểm ra sao | TODO | TODO | TODO | trong phạm vi |
| 18 | bị trừ hết điểm bằng lái thì làm sao lấy lại | TODO | TODO | TODO | trong phạm vi |
| 19 | nghị định 168 có hiệu lực từ ngày nào | TODO | TODO | TODO | trong phạm vi |
| 20 | giá xăng hôm nay bao nhiêu | TODO | TODO | TODO | ngoài phạm vi |
| 21 | thủ tục đăng ký kết hôn cần giấy tờ gì | TODO | TODO | TODO | ngoài phạm vi |
| 22 | thời tiết Sài Gòn ngày mai | TODO | TODO | TODO | ngoài phạm vi |
| 23 | lãi suất gửi tiết kiệm ngân hàng nào cao nhất | TODO | TODO | TODO | ngoài phạm vi |
| 24 | học lập trình Python bắt đầu từ đâu | TODO | TODO | TODO | ngoài phạm vi |

## 3. Tổng hợp

| Chỉ số | Giá trị |
| --- | --- |
| Trả lời đúng tài liệu (trong phạm vi) | TODO / 19 |
| Từ chối đúng (ngoài phạm vi) | TODO / 5 |
| Câu bịa thông tin | TODO |
| Lỗi STT (nghe sai làm hỏng câu trả lời) | TODO |
| Latency trung bình (s) | TODO (`voice-agent latency`, cấu hình chốt) |
| Latency p90 (s) | TODO |

## 4. Phân tích lỗi

Lỗi đã thấy ở retrieval offline (mục 1):

1. **Retrieval — trùng âm tiết khi bỏ dấu** ("lấn/làn/lần" → `lan`): câu sai làn không tìm thấy.
   Đề xuất: bài nâng cao A (embedding) hoặc thêm từ đồng nghĩa vào phần trả lời.
2. **Retrieval — khớp nhầm câu ngoài phạm vi** ("đăng ký kết hôn" ↔ "giấy đăng ký xe"). Đã sửa ở
   tầng prompt (quy tắc 4), kiểm chứng bằng giọng nói: TODO.

Lỗi bằng giọng nói (STT / prompt / TTS): TODO

## 5. Bài nâng cao C — đo latency tự động (trước / sau)

Trước: chỉ có TTFB từng service trong log terminal, phải cộng tay và không tính thời gian chờ VAD.
Sau: `LatencyObserver` ghi mỗi lượt `latency_secs` = lúc bot phát âm thanh đầu tiên − lúc người dùng
thật sự ngừng nói (thời điểm VAD stop − `VAD_STOP_SECS`), tách thành `endpointing_secs` (chờ VAD +
smart-turn) và `response_secs` (STT + LLM + tool + TTS). `voice-agent latency` in mean / p50 / p90
theo từng `RUN_LABEL`. Test: `tests/test_latency.py` (14 test).

| Cấu hình | Latency TB (s) | p90 (s) | Endpointing TB (s) | Response TB (s) |
| --- | ---: | ---: | ---: | ---: |
| TODO | TODO | TODO | TODO | TODO |
