# Slot Games Automation

Hệ thống QA tự động cho game Slot HTML5/Canvas/WebGL (Playwright + Passive Network + OCR + AI Vision + Hermes Self-Improvement).

---

## 1. Xem danh sách game đã cấu hình
Liệt kê toàn bộ `game_id` trong `profiles/games_config.json`:
```powershell
python scripts/run_auto_demo.py --list-games
```

---

## 2. Chạy Unit & Regression Tests (Offline)
Chạy toàn bộ bộ test kiểm tra logic tính thưởng, đối soát tài chính, OCR, giải mã WebSocket và Hermes:
```powershell
python -m unittest discover -s tests -v
```

---

## 3. Chạy Full QA Suite (`run_full_suite.py`)
Pipeline đầy đủ gồm: Unit tests → Live All-Features QA → Hermes Learn & Improve → Generate Showcase Report.

- **Chạy mặc định (không dùng AI):**
  ```powershell
  python scripts/run_full_suite.py --game fur-balls
  ```
- **Chạy với AI (tự onboard game mới, AI Vision fallback khi gặp modal/bonus lạ, Hermes cập nhật profile & `SLOT_GAME_FLOW_RULES.md`):**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider anthropic
  ```
  Hoặc dùng OpenAI:
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider openai --ai-model gpt-6.1-terra
  ```
- **Chạy nhiều lần liên tiếp để Hermes tự học & cải thiện (`--runs` / `--run`):**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider anthropic --run=10
  ```
- **Chạy chế độ offline (chỉ unit tests + Hermes trên run gần nhất + report):**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --skip-live --API-key YES --ai-provider anthropic
  ```
- **Chạy ẩn trình duyệt (`--headless`):**
  ```powershell
  python scripts/run_full_suite.py --game fur-balls --headless
  ```
  > Lưu ý: Một số trang host (như `gambl.com`) chặn Chromium headless mặc định nên nút `Play for free` không render; khi đó cần bỏ `--headless`.

---

## 4. Các lệnh nâng cao với `run_auto_demo.py`
- **Chạy trực tiếp một URL game mới (tự tạo profile nếu chưa có):**
  ```powershell
  python scripts/run_auto_demo.py --url "https://www.gambl.com/games/gaming1/karak-forge" --suite all --API-key YES --ai-provider anthropic
  ```
- **Chạy theo từng nhóm kịch bản (`smoke`, `core`, `bet`, `autospin`, `viewports`, `negative`, `full`, `all`):**
  ```powershell
  python scripts/run_auto_demo.py --game fur-balls --suite smoke
  python scripts/run_auto_demo.py --game fur-balls --suite full --API-key NO
  ```
- **Hiệu chỉnh tọa độ nút thủ công (không dùng AI):**
  ```powershell
  python scripts/run_auto_demo.py --game fur-balls --calibrate
  ```
- **Phân tích lại một thư mục evidence đã chạy trước đó (không mở trình duyệt):**
  ```powershell
  python scripts/run_auto_demo.py --game karak-forge --offline-analyze evidence/network/auto-runs/karak-forge/<RUN_ID> --API-key YES --ai-provider anthropic
  ```

---

## 5. Tạo lại Showcase Report
```powershell
python scripts/generate_report.py
```

---

## Tài liệu liên quan
- [SLOT_GAME_FLOW_RULES.md](SLOT_GAME_FLOW_RULES.md) — Quy luật UI, Bonus Mode, Network & các rule do Hermes tự học.
- [QA_REPORT.md](QA_REPORT.md) — Báo cáo QA tổng hợp.
- [evidence/README.md](evidence/README.md) — Hướng dẫn đọc và diễn giải thư mục `evidence/`.
