# Slot Game QA Flow Rules & Edge-Case Playbook

Tài liệu tổng hợp các quy luật UI, Bonus Mode và Network thường gặp ở game Slot HTML5 nhằm tránh đứt flow khi gặp game/provider mới.

---

## 1. Pre-Game & Onboarding Modals
- **Audio / Sound Prompt:** Nhiều game (ví dụ Gaming1) hỏi `WOULD YOU LIKE TO PLAY WITH SOUNDS?` (`YES` / `NO`) ngay khi load. Chọn `YES` hoặc `NO` đều vào tiếp được.
- **Multi-Step Splash / Intro:** Có thể có nhiều màn nối tiếp (`CLICK TO CONTINUE` → `SKIP` / `PLAY` / `START` / icon `X`). Không giới hạn cứng số bước quá thấp; lặp đến khi vào `base_game` có nút `SPIN` và HUD (`BALANCE` / `CREDITS`, `BET` / `STAKE`).
- **Host Wrapper:** Trang host (`gambl.com`) có nút `Play for free` và `Fullscreen` nằm ngoài `<iframe>` game.

---

## 2. Base Game Controls & Trạng thái nút Spin
- **Spin / Spacebar:** Đa số game hỗ trợ click nút `SPIN` hoặc phím `Space`, nhưng cần click/focus vào iframe trước.
- **Spin biến thành `SKIP` / `STOP`:** Trong lúc cuộn đang quay hoặc đang chạy hiệu ứng thắng (`WIN` / `Card Pack` / `Big Win`), nút `SPIN` có thể đổi nhãn thành `SKIP` hoặc bị mờ tạm thời. Cần chờ canvas ổn định (`wait_for_canvas_settled`) trước khi coi là bị kẹt.
- **Bet Adjustment (`+` / `-`):** Một số game dùng nút `+`/`-`, số khác mở menu chọn mức cược. Nếu chỉ bấm `+`/`-` mà không đổi bet, cần kiểm tra panel chọn stake.
- **Autoplay:** Có game không hỗ trợ Autoplay ở bản demo, hoặc bấm `AUTO` sẽ mở modal chọn số vòng (`10`, `25`, `50`...) rồi mới bắt đầu quay.

---

## 3. Các dạng Bonus Mode & Mini-Feature thường gặp
Khi spin không trả về round bình thường, hoặc response báo vào feature/free spins, game thường rơi vào một trong các dạng sau:

1. **Free Spins trực tiếp:**
   - Hiện thông báo `YOU WON X FREE SPINS` + nút `START` / `CONTINUE` / `PLAY`.
   - Quay hết số vòng miễn phí → hiện bảng tổng kết `TOTAL WIN` + `COLLECT` / `CONTINUE` / `OK` để về `base_game`.
2. **Pick-a-Bonus / Multi-Card Pack (Chọn vật phẩm / Lá bài úp):**
   - Màn hình hiện nhiều vật thể tương tác không có text (ví dụ: 3–5 lá bài úp trong Spin Quest, rương kho báu, viên ngọc, đồng xu).
   - Phải **lặp click chọn từng item** (tối đa ~5–6 lần trong 1 lượt recovery) cho đến khi mở hết các lá bài / hết lượt hoặc hiện nút `COLLECT` / `CONTINUE` / `OK` để về spin bình thường.
   - **Lưu ý cho AI Vision:** Phải tìm cả *interactive cards/items/chests* chứ không chỉ tìm *buttons*.
3. **Two-Step Customized Bonus (ví dụ Gaming1 / Karak Forge):**
   - **Bước 1:** Modal hướng dẫn (`BONUS BET` → bấm `OK`).
   - **Bước 2:** Bảng chọn card (`Pick a card in each available family...`) có sẵn nút `START` ở dưới, nhưng **`START` bị vô hiệu hóa cho đến khi người chơi click chọn ít nhất 1 card khả dụng**.
   - **Rule bắt buộc:** Click các card khả dụng trước → sau đó mới click `START`.
4. **Wheel / Gamble / Hold & Spin:**
   - **Wheel:** Cần click nút `SPIN` giữa vòng quay hoặc bấm vào vòng quay.
   - **Gamble / Double-Up:** Nếu xuất hiện sau khi thắng, ưu tiên bấm `COLLECT` / `TAKE WIN` để quay về flow chính.
5. **Big Win / Celebration Overlay:**
   - Hiệu ứng đếm tiền lớn che màn hình trong 3–8 giây; có thể click vào giữa màn hình hoặc `SKIP` để tua nhanh.

---

## 4. Network & Protocol Patterns
- **HTTP REST JSON:** Endpoint `/spin`, `/play`, `/action` trả JSON trực tiếp.
- **WebSocket Text JSON / Socket.IO:** Frame `42[...]` hoặc `5:::{...}` (ví dụ Espresso Games). Cần tách prefix Socket.IO trước `{` hoặc `[`.
- **WebSocket Binary + Compression + XML:** Ví dụ Gaming1 dùng Socket.IO v0.9 `3:::Base64`, bên trong gồm header nhị phân + `<GameRequest>` (plain XML) hoặc `<MasterGameResponse>` (nén LZF, lồng XML đã escape trong thuộc tính `GameData`).
- **Heartbeats:** Các frame WebSocket ngắn (`length` 3–4 bytes như `2::` / `3::`) là ping/pong; **luôn bỏ qua** khi đếm spin và khi trích mẫu cho Hermes.

---

## 5. Thứ tự Fallback khi Spin bị chặn (Recovery Pipeline)
1. **DOM Check:** Tìm nút HTML (`OK`, `Continue`, `Start`, `Close`) trong các sub-frame.
2. **OCR Button Check:** Quét chữ trên canvas (`START`, `CONTINUE`, `COLLECT`, `BACK TO GAME`, `OK`, `SKIP`).
3. **Bonus Pick Handler:** Nếu gặp màn `PICK` / `SCORE` / `START` trong bonus, dùng AI Vision (nếu có) để xác định vị trí card/item + nút xác nhận, fallback sang lưới tọa độ nếu chạy offline.
4. **AI Vision General Fallback:** Chụp toàn khung game, yêu cầu AI trả tọa độ nút hoặc vật phẩm tương tác (card/chest/icon) đang chặn lượt spin.

---

## 6. Auto-Learned Rules (Hermes)
- **[karak-forge]** In Gaming1 Spin Quest / Customized Bonus, pick an available card first before clicking `START` (since `START` stays disabled until a card is picked), and loop AI Vision up to 5 times when flipping multi-card packs.
- **[karak-forge]** For WebSocket-based slot games, parse `websocket_frame` payloads (including `bet`, `win`, `balance`, and `round_id`) rather than relying only on HTTP responses or DOM text, and wait for post-spin/post-background settle frames before reading bet state.
- **[gushers-gold]** After a tab is backgrounded or loses focus (e.g. `NEG-011`), bring the page to front, click a neutral edge of the game iframe to re-focus it, and wait for the canvas to settle before sending the next spin.
- **[gushers-gold]** After a tab is backgrounded and restored, re-focus the game iframe and wait for the canvas/game loop to resume before clicking SPIN, since spins sent immediately after returning from background may be dropped or fail.
- **[gushers-gold]** After any tab-visibility or background test, re-focus the game iframe and confirm the canvas has resumed rendering before sending spin input, since HTML5 games may pause their loop and silently drop the spin.
- **[gushers-gold]** After a tab/window is backgrounded or visibility changes, re-focus the game iframe and confirm the base_game SPIN button and HUD are visible before sending any spin; a spin fired during backgrounding (e.g. NEG-011) should be flagged as a focus-handling failure.
