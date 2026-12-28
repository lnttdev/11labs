# ElevenLabs sign-in DOM (đo 2026-12-23, `tools/probe_signin.py --dump`, QtWebEngine 6.12)

URL: `https://elevenlabs.io/app/sign-in` (không redirect). Form JS-render, **một bước**.
Trang render **hai bản** form (bố cục responsive) — luôn lọc phần tử đang hiển thị.

| Phần tử | Selector |
|---|---|
| Email | `input[data-testid="sign-in-email-input"]` (`name=email`, `type=email`, `autocomplete=email`) |
| Mật khẩu | `input[data-testid="sign-in-password-input"]` (`name=password`, `type=password`, `autocomplete=current-password`) |
| Nút đăng nhập | `button[data-testid="sign-in-submit-button"]` (text "Sign in") |

**Bẫy:** nút "Sign in with Google" / "Sign in with Apple" cũng là `type="submit"` →
không được chọn nút theo `type=submit` như script ChatGPT; chỉ dùng `data-testid`.

Captcha: **hCaptcha invisible luôn được nạp** — iframe `newassets.hcaptcha.com/...#frame=checkbox-invisible`
và `...#frame=challenge` (ẩn). Chỉ khi iframe `frame=challenge` **hiển thị** mới là cần người dùng giải.
Có iframe Stripe (bỏ qua).

Link khác: `/app/sign-in/forgot-password`, `/app/sign-up`, `/app/sso`.

Sau đăng nhập (chạy thật 2026-12-23): `/app` → `/app/sign-in?redirect=%2Fapp` → sau khi đăng nhập về
`/app/home` (điều hướng SPA). Nhận biết đã đăng nhập theo path `/app/...` ngoài `/app/sign-in*`,
`/app/sign-up*`, `/app/sso*`; riêng `/app` trần chưa tính (có thể còn redirect).

Tài khoản bật 2FA: sau mật khẩu, trang hỏi mã authenticator (6 số). Có `totp_secret` trong
config → app tự tính mã (TOTP RFC 6238, `src/totp.py`) và điền + bấm một lần; không có →
`verification-required`, người dùng tự nhập. Chạy thật 2026-12-23: bước 2FA **cùng URL**
`/app/sign-in`, form email/mật khẩu **vẫn nằm trong DOM**, tiêu đề "2FA Required", 6 ô dạng
input-otp (3 - 3), nút "Confirm Code" bị disable tới khi đủ 6 số. App nhận một ô
(`autocomplete=one-time-code` / name chứa otp|code / `maxlength=6`) hoặc ≥4 ô `maxlength=1`,
hoặc chữ authenticator / two-factor / verification code.

Phiên đăng nhập giữ qua lần tắt/mở app (đóng app bình thường; lưu trong profile của tài khoản).
Kiểm chứng thực tế (2026-12-26): ElevenLabs xác thực `/app` bằng **Firebase Auth** lưu trong **`localStorage`**
(`firebase:authUser:<apiKey>:[DEFAULT]` — Chrome `browserLocalPersistence`) và/hoặc **IndexedDB**
(`firebaseLocalStorageDb` → objectStore `firebaseLocalStorage`, `keyPath: fbase_key`, chứa `stsTokenManager`
với `refreshToken`/`accessToken` và `email`), **không** lưu phiên đăng nhập trong HTTP Cookie. Các cookie như
`xi_website_user`, `fern_token`, `bootstrap_data`, `GCLB`, `__sec__*` chỉ là metadata/docs/bảo mật — nạp riêng
50 cookie từ J2TEAM Cookies vào profile sạch vẫn bị chuyển về `/app/sign-in?redirect=%2Fapp`. Do đó chức năng
Import/Export phiên (`src/session_io.py`, `extension/`) đọc/ghi đồng thời cả `localStorage` + `firebaseLocalStorageDb`
+ Cookies theo chuẩn `elevenlabs-session-v1`.

## Trang Text to Speech (đo 2026-12-23, `tools/probe_tts*.py`, profile bản sao)

URL `https://elevenlabs.io/app/speech-synthesis/text-to-speech`. Panel Settings bên phải chỉ hiện khi cửa
sổ đủ rộng (~1900 px); hẹp hơn thì gập sau nút "Settings". Menu là Radix: mở bằng **pointerdown**
(`el.click()` không mở). Mỗi `runJavaScript` phải bọc `{ }`/IIFE: `const` toàn cục còn lại giữa các lần chạy.

| Phần tử | Selector / cách dùng |
|---|---|
| Giọng | `button[data-testid=tts-voice-selector]` → dialog "Select a voice" |
| Model | `button[data-testid=tts-model-selector]` ("Eleven v4") — app chỉ đọc, báo nếu khác |
| Stability / Similarity | `span[role=slider][aria-label=Stability|Similarity]`, `aria-valuenow` 0–1; phím ArrowLeft/Right = 0.01, PageUp/Down = 0.1; React cập nhật trễ → gửi từng phím |
| Ngôn ngữ | `button[role=combobox][aria-label="Language override"]` → `[role=listbox] [role=option][aria-label=<tên>]`; "Auto (Recommended)" không có aria-label. 129 ngôn ngữ (`tts_setup.LANGUAGES`) |
| Audio effects | nút "Audio effects" (gập); mở ra chỉ có "Add effect" = tắt. Effect đã thêm nằm giữa "Audio effects" và "Output Format" |

Dialog chọn giọng **nhớ trạng thái giữa các lần mở** (tab, lọc ngôn ngữ, ô tìm, lọc giá):
- Lọc ngôn ngữ: nút "Select Language" (đã lọc thì hiện tên ngôn ngữ + "Clear languages") → option có text = tên.
- Tab `[role=tab]` "Explore" (Voice Library) / "My voices" (21 giọng mặc định; lọc Vietnamese → rỗng).
- Ô tìm `input[placeholder^="Start typing"]`.
- Lọc giá: mục "Custom rates" → nút **`button[aria-pressed]` "Exclude"** (toggle, `true` = đang lọc). Header
  và chevron của mục cũng hiện chữ "Exclude" khi bật — không bấm chúng.
- Mỗi dòng giọng: nút "Use" `aria-label="Select <Tên - mô tả>"`; danh sách tải theo đợt (8 rồi 30 dòng).
- Không có nút "Auto-select voice" riêng: app hiểu Auto-select = không đổi giọng.
- Free plan (docs ElevenLabs): dùng được giọng Voice Library trừ giọng có hệ số giá / hạn chế.

## API giọng (đo 2026-12-23) — dùng để tải sẵn giọng
- Trang gọi API qua `fetch` tới `https://api.us.elevenlabs.io` với header `Authorization: Bearer <JWT>`
  (không phải token trong `firebaseLocalStorageDb`). App ghi lại header này bằng hook `AUTH_HOOK`
  (profile script, DocumentCreation, MainWorld), chỉ cho origin `api*.elevenlabs.io`.
- Không đăng nhập: `shared-voices` chỉ trả 3 giọng ("You must be logged in to fetch more than 3 voices").
- Picker (Explore, lọc ngôn ngữ + Exclude custom rates) gửi:
  `/v1/shared-voices?include_custom_rates=false&required_languages=ja&sort=trending&page_size=30&page=0`.
  Mỗi giọng có `name`, `language`, `free_users_allowed`, `verified_languages`. Tên có thể có khoảng trắng cuối.
- Giọng mặc định / My voices: `/v1/voices`, mỗi giọng có `verified_languages[].language`.
- Tải 129 ngôn ngữ (6 luồng, page_size=100): ~18 s. Khoảng 60 ngôn ngữ ít dùng (Lithuanian: 3 giọng,
  đều không free; Icelandic, Basque: 0) không có giọng free nào.

## Ô soạn + Generate (đo 2026-12-23) — tạo voice từ phụ đề
- Ô soạn: TipTap `.ProseMirror[contenteditable=true][role=textbox]`, có `element.editor` (TipTap);
  `editor.getJSON()` = `doc > dialogueNode{voiceId} > text | hardBreak`. Không có `<p>`: chữ nằm trong
  `[data-node-view-content-react]` của dialogueNode.
- Dán: đặt caret cuối node đó rồi phát `ClipboardEvent('paste')` với `text/plain`: trang tự chèn,
  mỗi `\n` thành hardBreak, nhãn `[whispers]` giữ nguyên. Bộ đếm trang tính hardBreak = 1 ký tự.
  Dán chèn tại caret (không thay thế): xóa trước bằng `button[aria-label="Clear text"]`.
- Nút tạo: `button[data-testid=tts-generate]` (aria-label "Generate speech Ctrl+Enter"), chỉ hiện khi có chữ.
- Nút Auto-tag AI tích hợp trên trang (đo 2026-12-26): `button[data-testid=tts-v3-enhance-button]` (text "Auto-tag",
  chỉ hiện khi ô soạn có chữ). Bấm vào sẽ disable cả nút Auto-tag (text đổi thành `"Loading...\nAuto-tag"`) lẫn
  `tts-generate`, sau ~3–5 s tự chèn nhãn cảm xúc & nhịp ngắt (vd. `[thoughtful] ...`) vào ô soạn rồi mở khóa lại cả hai nút.
- Free tier có thể bị chặn theo IP: bấm Generate → `[role=dialog]` "Unusual activity detected ... Free tier usage
  has been temporarily disabled ..." (không trừ credit). Gặp 2026-12-23 trên máy này cho tài khoản free.
- History: `GET /v1/history?page_size=20` (200, `history[].history_item_id`), audio:
  `GET /v1/history/{id}/audio` (theo tài liệu API; chưa đo được vì chưa tạo thành công lần nào).
- Credit: `GET /v1/user/subscription` → `character_limit` (free: 10000), `character_count` (đã dùng),
  `next_character_count_reset_unix`. Còn lại = limit - count. Thông báo lỗi hết credit trên trang chưa đo được
  (dự kiến theo API: "This request exceeds your quota ..." / quota_exceeded).
- History (đo 2026-12-26, tạo thật): mỗi lần Generate có 2 bản ghi: `model_id` "eleven_v4" (trừ credit) và ~1 s sau
  "eleven_v4_exp" (không trừ). `text`/`voice_name` cấp trên = null; giọng thật nằm ở `dialogue[].voice_name`.
  Trang có lúc tự đổi giọng giữa chừng (Tung Dang → Roger ở câu 7): kiểm giọng trước mỗi lần Generate.
