---
name: rent-gpu
description: Thuê pod GPU trên Vast.ai theo tiêu chí của repo ad-with-skills để tạo ảnh (Qwen-Image 2.1) hoặc video H3 Shots (MiniMax H3) qua scripts/fake_media_gateway, rồi huỷ pod. Tốn tiền; chỉ người dùng gọi bằng /rent-gpu.
disable-model-invocation: true
argument-hint: "[việc cần tạo, ví dụ: 3 ảnh identity, 3 ảnh đạo cụ của Maya]"
---

# Thuê GPU cho fake media gateway

Việc người dùng yêu cầu: $ARGUMENTS

Trả lời bằng tiếng Việt, báo giờ theo **giờ Việt Nam (UTC+7)** (log pod là UTC, đổi trước khi nói). Pod tính tiền từ lúc tạo tới lúc huỷ, kể cả khi nằm chờ.

## Nguồn tiêu chí: repo `ad-with-skills`

Tiêu chí thuê GPU lấy từ repo <https://github.com/nguyenductho89/ad-with-skills> (riêng tư), không tự đặt. Repo dramaclaw công khai nên **không chép tiêu chí, lệnh tìm máy hay script của repo đó vào đây**. **"Thuê pod" nghĩa là Vast.ai bằng CLI `vastai`.**
Không có bản clone hoặc không có quyền đọc repo thì dừng và báo người dùng; không tự đặt tiêu chí thay thế.

Đầu mỗi lần chạy, đặt `AWS_REPO` là bản clone (mặc định `~/ad-with-skills`; chưa có thì hỏi trước khi clone), rồi so `git -C "$AWS_REPO" rev-parse HEAD` với `git ls-remote origin refs/heads/main`. Lệch thì báo người dùng, không tự pull. Sau đó **đọc lại**:

| File trong `AWS_REPO` | Nội dung |
|---|---|
| `CLAUDE.md`, mục "GPU và pod" và "Benchmark" | GPU được phép, ổ đĩa, mạng, ghi benchmark |
| `.claude/memory/vast-ai/thue-vast-ai.md` | Tiêu chí chọn máy, lệnh tạo/huỷ, các bẫy đã gặp |
| `.claude/memory/h3/cach-lam-viec-voi-pod.md` | Cách làm việc với pod: chi phí, theo dõi, không tắt tính năng để né lỗi |

Làm theo các file đó cho mọi lựa chọn về máy. Ngoại lệ là các quy tắc an toàn ở mục kế: chúng luôn áp dụng, kể cả khi ghi chú trong repo nói khác.

## Quy tắc bắt buộc

1. **Không tạo instance trước khi người dùng đồng ý trong lượt này**, sau khi đã thấy offer, giá/giờ, số ảnh/video, ước tính giờ và tiền, và **mức trần**. Không có mức trần mặc định: đề xuất một mức, người dùng chốt.
2. Đồng ý một lần chỉ cho **một offer**, trong mức trần đó. Offer đắt hơn, loại GPU khác, pod thứ hai, hay vượt trần đều phải hỏi lại. Đổi sang offer khác vì offer đã đồng ý không chạy: được nếu cùng GPU và giá không cao hơn, và phải huỷ bản lỗi trước.
3. **Mã 2FA do người dùng tự nhập.** CLI báo 401 thì yêu cầu họ tự chạy trong terminal `<venv>/bin/vastai tfa login --method-type totp -c <mã>`, không dán mã vào chat. Không in nội dung `~/.config/vastai/`, và không in JSON thô của `vastai show user` (có thể chứa API key): chỉ lấy trường `credit`.
4. `vastai attach ssh` (thêm khoá vào instance) và cài CLI từ PyPI: hỏi trước.
5. Chỉ huỷ instance do chính lần chạy này tạo, đối chiếu id trước khi huỷ.
6. **Theo dõi pod, không chờ người dùng nhắc.** Bước nào dài phải có watcher chạy nền chờ **file đánh dấu** (không `pgrep -f` chuỗi nằm trong chính lệnh SSH của mình), có trần số vòng. Kiểm tra và báo tiến độ ít nhất 2–3 phút một lần. Bước nào vượt dự kiến: nói ngay số phút, số tiền đã tốn và mốc quyết định huỷ.
7. **Không "sửa" lỗi bằng cách tắt tính năng.** Tìm bản đúng cho GPU đó; chỉ tắt tạm để chạy tiếp và nói rõ là tạm.
8. Không đưa key nào lên pod.
9. **Trần chi tiêu = nhỏ hơn giữa trần người dùng cho và (số dư `credit` trừ lề 0,3 USD).** Đọc `credit` trước khi đề xuất; trần người dùng cao hơn số dư thì nói rõ và đề xuất mức thấp hơn. Giá/giờ thật gồm cả đĩa (cao hơn giá offer).
10. **Cài guard trên pod ngay sau setup** (`scripts/gpu_pod/`, xem README ở đó): trần cứng theo phút tính từ trần chi tiêu, cộng watchdog khi rảnh. Phiên điều khiển có thể bị treo; pod thì không tự dừng tính tiền.
11. **Tín hiệu "xong/lỗi" phải của chính lượt chạy này**: khớp id tác vụ hoặc dòng log sau mốc bắt đầu, không dùng bộ đếm hay dòng log cũ (đã có hai lần báo "xong" giả và một lần "lỗi" giả). Chạy lại script điều khiển thì không ghi đè file danh sách đã xong.
12. **Cấu hình mô hình mới (checkpoint, LoRA, sampler) luôn chạy một mẫu ngắn trước** (2 segment hoặc một clip 4–6 giây), so mặt và tốc độ với clip chuẩn rồi mới chạy cả lô. Ghi tốc độ (giây GPU trên giây video) vào benchmark.
13. 2FA hết hạn mà người dùng không có app tiện tay: `vastai tfa send-email` gửi mã về email tài khoản, người dùng tự nhập `vastai tfa login --method-type email --secret <S> -c <mã>`.

## 0. Pod còn sót

Đọc `runtime/gpu_pod.json` nếu có, và chạy `vastai show instances --raw`. Còn instance: báo id, giờ tạo, chi phí ước tính, hỏi dùng tiếp hay huỷ. Không tạo mới khi chưa xử lý.

## 1. Kiểm kê việc cần làm

- Stack phải đang chạy qua `scripts/start-gpu-stack.sh` (hoặc cấu hình `gpu-stack-*` trong `.claude/launch.json`): `curl http://127.0.0.1:8790/healthz` trả lời được, API ở `:8780`.
- Liệt kê ảnh/video còn thiếu hoặc cần làm lại, gom vào một lượt.
- Kiểm đầu vào **trước khi thuê**: identity phải có mô tả; prompt cần sửa thì sửa trước; mẫu thử phải thể hiện đúng điều cần xem.
- Chỉ tạo những mục người dùng đã nêu.

### Preflight miễn phí (làm trước khi tìm offer)

```
uv run --no-sync python scripts/preflight_gpu_run.py <project_id> <episode> --takes <anchor...> \
    --credit <số dư> --rate <giá/giờ> --ceiling <trần> --db state/<owner>/<project>/data.db
```

Kiểm tra gateway và API có chạy code của checkout không (`/healthz` có `commit`; tiến trình khởi động trước thay đổi mới nhất là code cũ), payload tác vụ qua được phong bì, bảng DB, giới hạn thời gian cho từng take (task, generator, gateway), prompt đã tạo và còn mới, và chi phí so với trần. Có dòng FAIL thì sửa hoặc khởi động lại dịch vụ rồi chạy lại; **không thuê khi còn FAIL**. Sau khi pod chạy, chạy lại với `--comfy` để chắc ComfyUI sau gateway trả lời.

## 2. Tìm offer và báo giá

CLI: dùng `vastai` có sẵn; chưa có thì (sau khi được đồng ý) `python3 -m venv <scratchpad>/vast && <scratchpad>/vast/bin/pip install vastai`. Khoá API ở `~/.config/vastai/`.

Chọn GPU, lọc offer, xếp hạng và chọn dung lượng ổ **đúng theo các file trong `AWS_REPO`** (gồm công cụ xếp hạng offer trong `tools/pod/`).

**Đường video H3 qua gateway này chưa được chạy thật.** Khi làm video, nhắc người dùng: checkpoint v16 là bản trộn của bên thứ ba (tên có chữ "Uncensored"), mỗi model có giấy phép riêng; Qwen-Image 2.1 được ghi là chỉ để nghiên cứu/đánh giá.

Báo offer (id, GPU, nước, $/giờ, tốc độ đã đo hay chưa), ước tính và mức trần đề xuất, hỏi bằng `AskUserQuestion` rồi **dừng lại chờ**.

## 3. Tạo instance

Lưu số dư trước: lấy riêng trường `credit` từ `vastai show user --raw` (xử lý bằng Python, chỉ in số).

Dùng lệnh tạo instance và kiểm tra các bẫy đã ghi trong `AWS_REPO`. Sau lệnh tạo, luôn chạy `vastai show instances` để chắc không có instance dư đang tính tiền.

Ghi ngay `runtime/gpu_pod.json`: `{"provider":"vast","id","offer","gpu","created_at","cost_per_hour","credit_before","limit_usd"}`, thêm `host`, `port` (`ssh_host`, `ssh_port` từ `vastai show instance <id> --raw`). Mở sổ chi phí: `uv run --no-sync python -m scripts.fake_media_gateway billing start --credit-before <số>`.

SSH bị từ chối khoá: xem ghi chú trong `AWS_REPO`; phải hỏi trước khi gắn khoá vào instance. Viết file cấu hình SSH trong scratchpad (zsh không tự tách chuỗi, đừng nhét tuỳ chọn vào biến):

```
Host pod
  HostName <ssh_host>
  Port <ssh_port>
  User root
  IdentityFile <private key>
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  UserKnownHostsFile <scratchpad>/pod_known_hosts
  ConnectTimeout 15
  ServerAliveInterval 20
  ServerAliveCountMax 15
```

## 4. Cài đặt

Cờ setup: chỉ ảnh dùng `--images-only`; có video H3 dùng `--workflow-v16 --with-qwen`.

1. Kiểm GPU đúng loại được phép và `df -h /opt`. Sai thì huỷ.
2. **Đo mạng trước khi tải gì**, bằng công cụ và mức tối thiểu của repo:
   ```bash
   ssh -F <cfg> pod 'bash -s' < "$AWS_REPO/tools/pod/net_probe.sh" | python3 "$AWS_REPO/tools/pod/net_record.py" <host> <port>
   ```
   Mã thoát khác 0: huỷ, thuê offer khác.
3. Chép **đúng hai file** từ bản clone lên pod, không chép gì khác (`run_comfy.sh` do script setup tạo ra cần `tslog.py` ở đúng đường dẫn này):
   ```bash
   ssh -F <cfg> pod 'mkdir -p /opt/video_production/tools/pod /opt/bench'
   ```
   ```bash
   scp -F <cfg> "$AWS_REPO/tools/pod/setup_h3_box.sh" "$AWS_REPO/tools/pod/tslog.py" pod:/opt/video_production/tools/pod/
   ```
4. Chạy trong tmux để SSH rớt không mất lượt:
   `ssh -F <cfg> pod "tmux new -d -s setup 'bash /opt/video_production/tools/pod/setup_h3_box.sh <cờ> > /opt/bench/setup.log 2>&1; echo \$? > /opt/bench/setup.exit'"`
   Cuối log có thể có cảnh báo `import novelvideo lỗi`: đường qua gateway không cần phần đó.
4b. Cài guard trên pod trong tmux riêng: `scp scripts/gpu_pod/pod_hard_cap.sh scripts/gpu_pod/pod_watchdog.sh pod:/opt/bench/` rồi chạy theo `scripts/gpu_pod/README.md` (`MAX_MIN` = trần chi tiêu / giá giờ × 60).
5. Watcher nền chờ `/opt/bench/setup.exit`. SSH rớt không có nghĩa setup hỏng: kiểm trên pod trước khi huỷ. Mã khác 0: xem log.
6. `ssh -F <cfg> pod 'tmux new -d -s comfy /opt/run_comfy.sh'`, đợi `http://127.0.0.1:8188/system_stats` trả lời **trên pod**.
7. Tunnel bằng Bash `run_in_background`: `ssh -F <cfg> -N -o ExitOnForwardFailure=yes -L 8188:127.0.0.1:8188 pod`
8. `curl http://127.0.0.1:8790/healthz` phải có `"ok": true`.

## 5. Tạo ảnh/video

- Giới hạn thời gian của take nhiều segment tự nhân theo số segment (app, generator, gateway); take 4 segment cần khoảng 15–20 phút với stack v16. Tính thời gian dự kiến trước và so với mọi giới hạn trên đường đi (preflight làm việc này).
- Tạo **một** mục mẫu trước, mở xem, gửi người dùng bằng `SendUserFile`, rồi chạy tiếp ngay nếu đúng yêu cầu (đừng để pod chờ duyệt). Mẫu sai rõ ràng thì dừng và hỏi.
- Thứ tự theo phụ thuộc: chân dung → ảnh identity; cảnh gốc → biến thể; đạo cụ; sau cùng là video.
- Mỗi project chạy tối đa **3 tác vụ** hàng đợi cùng lúc (HTTP 429 nghĩa là chờ). Route tạo ảnh identity chạy đồng bộ: nếu client hết giờ chờ, **kiểm tra file kết quả**, đừng gửi lại.
- Theo dõi `task_states` trong `data.db` (mở `mode=ro`). Sau mỗi nhóm, báo số đã xong và chi phí ước tính. Chạm 80% mức trần: dừng nhận thêm việc, hỏi.

## 6. Dọn dẹp (luôn làm, kể cả khi lỗi)

1. Kiểm ảnh/video đã nằm trên máy và mở được.
2. **Kéo `/opt/bench/` về** thư mục scratchpad rồi **ghi benchmark** (bắt buộc theo repo): `python3 "$AWS_REPO/tools/bench_record.py" setup <bench_dir> --note "<GPU>, dramaclaw gateway"`. Thời gian từng ảnh Qwen: nếu đã ghi được `timing_qwen.jsonl` (mỗi dòng `{"utc","name","candidate","seed","seconds"}`, lấy `seconds` từ log ComfyUI) thì `bench_record.py qwen <file>`; chưa ghi được thì nói rõ. Các lệnh này sửa `benchmarks/` trong `AWS_REPO`: báo người dùng, **không commit** ở đó.
3. Đối chiếu id với `runtime/gpu_pod.json`, rồi `echo y | vastai destroy instance <id>` (thiếu `y` lệnh tự bỏ).
4. `vastai show instances` xác nhận không còn. Tắt tunnel.
5. Lấy lại `credit`; `billing close --credit-after <số>`; báo chi phí = trước − sau (có thể cập nhật trễ).
6. Xoá `runtime/gpu_pod.json` và file cấu hình SSH tạm.
7. Xem lại bằng mắt các ảnh đã tạo (video: ghép khung bằng `.claude/skills/h3-prompt-review/contact_sheet.py`, mỗi 1,5 giây hoặc dày hơn, theo danh sách ở Bước 4 của skill `h3-prompt-review`), nói rõ ảnh nào lỗi. Không báo "xong" chỉ vì tác vụ `completed`.

Không cần đổi lại gateway: stack luôn trỏ vào gateway cục bộ, tác vụ text vẫn chạy qua DeepSeek khi không có GPU.
