# Chạy DramaClaw với DeepSeek, Qwen-Image 2.1 và MiniMax H3

| Loại tác vụ | Chạy ở đâu | Cần GPU? |
|---|---|---|
| Text (trích xuất, planner, soạn prompt) | DeepSeek | Không |
| Ảnh (nhân vật, cảnh, đạo cụ, sketch, render) | Qwen-Image 2.1 | Có |
| Video H3 Shots | MiniMax H3 | Có |

Mọi yêu cầu đi qua một gateway trên máy bạn ([scripts/fake_media_gateway](../../scripts/fake_media_gateway/README.md)):

```
dramaclaw API :8780 ──► gateway 127.0.0.1:8790 ──► DeepSeek (text)
                              ├──► ComfyUI trên pod, qua SSH tunnel :8188 (ảnh, video)
                              └──  /relay: ảnh tham chiếu tạm
```

## 1. Key và bảo mật

| Secret | Lưu ở đâu | Ai dùng |
|---|---|---|
| `DEEPSEEK_API_KEY` | Biến môi trường, hoặc macOS Keychain / `secret-tool` (Linux) | Chỉ tiến trình gateway |
| `FAKE_GATEWAY_API_KEY` | Tự sinh ngẫu nhiên, lưu cùng chỗ | Token để API gọi gateway trên máy này |
| Key Vast.ai | `~/.config/vastai/`, do CLI `vastai` quản lý (ngoài repo); thuê và huỷ cần phiên 2FA bạn tự đăng nhập | Skill `/rent-gpu` |

- `state/local/settings.db` chỉ chứa URL gateway cục bộ và token nội bộ.
- Gateway **không đọc `.env`**. Key đặt trong `.env` không có tác dụng với gateway; hãy xoá nó khỏi `.env` sau khi đã lưu vào Keychain.
- Gateway chỉ gửi key DeepSeek tới đúng `api.deepseek.com` qua HTTPS. Đổi `FAKE_GATEWAY_TEXT_UPSTREAM_URL` sang host khác thì key không được gửi theo.
- Khi chuyển tiếp text, gateway bắt buộc có token. Nó chỉ nghe trên `127.0.0.1`.
- Key không bao giờ nằm trên dòng lệnh (ai xem được danh sách tiến trình cũng đọc được), và các lệnh không in giá trị.

**Giới hạn cần biết:** các biện pháp trên chống lộ key qua repo, file cấu hình và log. Chúng không chống được chương trình khác chạy bằng chính tài khoản của bạn: chương trình đó có thể đọc mục Keychain do lệnh `security` tạo.

Chặn commit nhầm: `.gitignore` bỏ qua mọi `.env.*` (trừ `.env.example`), và `.gitleaks.toml` có rule cho key DeepSeek. Cài hook một lần:

```bash
uv tool install pre-commit && pre-commit install
```

## 2. Máy mới

```bash
uv sync --group dev
```

```bash
(cd frontend && pnpm install)
```

```bash
uv run --no-sync novelvideo secrets set DEEPSEEK_API_KEY
```

```bash
scripts/start-gpu-stack.sh
```

Sandbox hoặc CI không có kho secret: đặt `DEEPSEEK_API_KEY` **và** `FAKE_GATEWAY_API_KEY` (chuỗi ngẫu nhiên dài) làm biến môi trường bằng cơ chế secret của sandbox. Không ghi chúng vào file trong repo.

### Máy đã lưu key DeepSeek trong Settings

Lần đầu, script dừng lại vì không tự ý xoá key đang có. Chuyển key vào kho secret:

```bash
uv run --no-sync novelvideo gateway use-local --migrate-deepseek-key
```

Lệnh này ghi key vào Keychain, đọc lại để xác nhận, thay key trong `settings.db` bằng token nội bộ, rồi dọn dữ liệu cũ còn sót trong file (`VACUUM`). Bản sao lưu cũ của `settings.db` (nếu có) vẫn chứa key. Sau đó xoá dòng `DEEPSEEK_API_KEY` trong `.env`.

## 3. Cấu hình model

[profiles/deepseek-qwen-h3.env](../../profiles/deepseek-qwen-h3.env) được commit và không chứa secret. Giá trị trong profile được ưu tiên hơn `.env`.

- `deepseek-v4-pro`: planner, reconcile, phân tích identity, viết lại nội dung, soạn prompt video H3/Seedance và prompt render Qwen.
- `deepseek-flash`: các tác vụ còn lại, và **mọi tác vụ có gửi ảnh** vì `v4-pro` không đọc được ảnh.

### Đổi model trong Settings

Mở **Settings → Profile mô hình** (chỉ có ở Community Edition):

1. Chọn một profile.
2. Đổi flash/pro cho từng tác vụ. Tác vụ có gửi ảnh bị khoá ở `deepseek-flash`.
3. Đặt tên ở ô **Lưu thành**. Profile có sẵn không sửa được nên phải dùng tên mới.
4. Bấm **Lưu và khởi động lại API**.

- Profile của bạn nằm ở `state/local/model_profiles/<tên>.json`, ngoài git, nên không chặn `git pull`. File chỉ lưu những model khác với profile gốc.
- Tự khởi động lại chỉ có khi API được bật bằng `scripts/start-gpu-stack.sh` (`all` hoặc `api`). Cách khác thì lựa chọn được lưu và bạn tự khởi động lại.
- Khi còn tác vụ đang chạy hoặc đang chờ, API từ chối khởi động lại và không thay đổi gì.
- Gateway không cần khởi động lại khi đổi model.
- Profile bị hỏng (ví dụ sửa tay sai) thì lần bật sau dùng profile mặc định.

**Cập nhật máy đang chạy** (ví dụ VM): sau `git pull`, khởi động lại API một lần để script mới có hiệu lực, và build lại hoặc khởi động lại frontend.

### Đổi mặc định cho mọi máy

Sửa dòng `*_MODEL` trong profile được commit rồi khởi động lại API. `tests/test_gpu_stack_profile.py` báo lỗi nếu có tác vụ text mới chưa được gán. Danh sách tác vụ có gửi ảnh nằm ở `VISION_TASKS` trong `src/novelvideo/model_profiles.py`.

Lời gọi structured output gửi `reasoning_effort: "none"`, nên chạy không có thinking, kể cả với `v4-pro`.

## 4. GPU

Không có script nào tự thuê GPU. Trong Claude Code, gõ:

```
/rent-gpu 3 ảnh identity và 3 ảnh đạo cụ của Maya
```

Skill ([.claude/skills/rent-gpu](../../.claude/skills/rent-gpu/SKILL.md)) chỉ chạy khi bạn gõ lệnh này; Claude không tự gọi. Nó báo giá, chờ bạn đồng ý, thuê pod, tạo nội dung, ghi benchmark, huỷ pod và báo chi phí.

### Tiêu chí chọn máy

Nguồn chuẩn là repo [ad-with-skills](https://github.com/nguyenductho89/ad-with-skills) (riêng tư). Skill đọc các file quy định của repo đó mỗi lần chạy; tiêu chí không được chép vào đây. Pod thuê trên **Vast.ai**.

Cần bản clone ở `~/ad-with-skills` (hoặc chỉ đường dẫn khi chạy skill). Script dựng pod cũng lấy từ bản clone đó, nên **máy không có quyền đọc repo thì không thuê GPU được**; phần text qua DeepSeek vẫn chạy bình thường. Sau mỗi lượt, skill ghi benchmark vào bản clone và không tự commit ở đó.

Tình trạng: gateway đã tạo thật 19 ảnh trên một pod thuê ở nhà cung cấp khác. Quy trình Vast.ai của skill và video H3 qua gateway **chưa được chạy thật** từ dramaclaw.

Giấy phép: README và code của gateway ghi Qwen-Image 2.1 chỉ dùng để nghiên cứu/đánh giá. Checkpoint H3 v16 là bản trộn của bên thứ ba (tên file có chữ "Uncensored"). Kiểm tra giấy phép trước khi dùng đầu ra.

## 5. Chưa đi qua stack này

- **Chat agent** (Xia Director, Codex/Hermes): cần OpenAI Responses API, DeepSeek không có. Cấu hình agent giữ nguyên.
- **Embeddings** của project `cognee_legacy`: gateway không có `/embeddings`. Project mới (`structured_v1`) không cần.
- **Quan sát khung hình H3** dùng `CLAUDE_API_KEY` gọi thẳng Anthropic; không đặt key thì bước này được bỏ qua.
- `verification/sketch_visual_gate.py` gọi thẳng OpenRouter.

## 6. Sự cố thường gặp

| Triệu chứng | Nguyên nhân và cách xử lý |
|---|---|
| `DEEPSEEK_API_KEY: missing` dù `.env` có | Gateway không đọc `.env`. Chạy `novelvideo secrets set DEEPSEEK_API_KEY` |
| `settings.db holds your DeepSeek key` | Xem mục "Máy đã lưu key" ở trên |
| Tạo ảnh báo `render failed` (502) | Chưa có pod hoặc tunnel `:8188` đã đóng. `curl http://127.0.0.1:8790/healthz` |
| `media relay upload failed` | API không được bật qua `start-gpu-stack.sh` nên thiếu `S3_RELAY_AK` |
| Trong Settings đã lưu cấu hình media relay | Cấu hình trong `settings.db` được ưu tiên hơn profile; xoá nó trong Settings |
| HTTP 429 khi tạo ảnh | Mỗi project chạy tối đa 3 tác vụ cùng lúc |
