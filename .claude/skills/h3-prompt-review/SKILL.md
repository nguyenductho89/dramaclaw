---
name: h3-prompt-review
description: Review prompt H3 Shots (MiniMax H3, chế độ full-reference Ref2VA) đã lưu của một số beat theo tài liệu H3 trong docs/nndaDocs/minimax-h3, trước khi thuê GPU tạo video. Chỉ đọc, không sửa prompt; lỗi tìm thấy thì truy về code.
argument-hint: "<project_id> <episode> <beat> [<beat> ...]"
---

# Review prompt H3 Shots

Việc cần review: $ARGUMENTS

Trả lời bằng tiếng Việt. Skill này **chỉ đọc**. Không sửa prompt đã lưu và không dùng `prompt_guidance` để vá một đầu ra sai: lỗi nào cũng phải truy về code (`seedance2_i2v/h3_prompt.py`, `workflows/literal_script_writing.py`, …), sửa code, xoá prompt cũ, tạo lại qua app, rồi review lại.

## Nguồn quy tắc (đọc lại khi cần)
- `docs/nndaDocs/minimax-h3/VIDEO_PROMPT_WRITING_GUIDE_ref_en.md`: định dạng 6 mục, nhãn tham chiếu, retention, thoại.
- `docs/nndaDocs/minimax-h3/comfy/minimax-h3-prompt-guide.md`: mẹo chung, "No negatives", reference sheets, thoại và người nói.
- `docs/nndaDocs/minimax-h3/h3-prompt-writing/SKILL.md`: tóm tắt quy tắc đầu ra.

## Bước 1: kiểm tự động bằng chính code của app
```
uv run --no-sync python .claude/skills/h3-prompt-review/check.py <project_id> <episode> <beat> [<beat> ...]
```
Mỗi beat in: `source` (phải là `generated`, `fallback` là lỗi), `fallback_reason`, `guidance` (phải rỗng, vì guidance là chỉnh tay), `stale` (phải `false`), `reference_issues`, danh sách ảnh gửi đi (`<Picture N>=key`), `duration` so với `duration_needed`, `hard_error` (vi phạm hợp đồng, do `validate_h3_prompt`) và `soft_issues` (câu phủ định, độ dài ngoài 350–500 từ, do `h3_prompt_soft_issues`).

## Bước 2: checklist đọc tay theo tài liệu
Lấy prompt từ `GET /projects/{p}/episodes/{n}/beats/{b}/seedance2-status` (trường `seedance2_config_json` → `final_prompt`), text beat từ `GET …/episodes/{n}/beats`, mô tả identity từ `GET …/characters`, văn bản scene từ `GET …/scenes`. Mở ảnh reference thật (`output/…/assets/…`) và so bằng mắt.

1. **Cấu trúc:** đủ 6 mục đúng thứ tự (`subject_definitions`, `summary`, `retention_analysis`, `detailed_description`, `overall_soundscape`, `non_diegetic_music`); viết tiếng Anh, trừ thoại trong `<d>` và chữ hiện trên màn hình.
2. **Nhãn:** chỉ dùng `<Picture N>` / `<Audio N>` có trong danh sách gửi đi; nghĩa của nhãn không đổi giữa các mục; không còn token `{{…}}` hay `图片N`.
3. **`subject_definitions`:**
   - Mỗi `<Subject N>` nêu đặc điểm của ảnh, và đặc điểm đó **khớp văn bản đã sinh ảnh** (mô tả identity, `environment_prompt` của scene) **và khớp ảnh nhìn thấy**.
   - Ảnh identity và prop là sheet nhiều ô (identity: cận mặt, toàn thân chính diện, 3/4, từ sau; prop: chính diện, nghiêng, từ sau): có dòng `<Picture N> is the reference sheet of <Subject M>, with …panels…`.
   - Ảnh scene không có dòng riêng và không bị tả vật liệu, màu, ánh sáng trái với ảnh.
   - Scene có ảnh reverse (`scene_reverse:*`, cùng vị trí camera xoay 180°, góc nhìn phía sau camera của ảnh scene): `<Subject>` của scene trích **cả hai ảnh** (xuôi và ngược), không có dòng riêng cho ảnh reverse, và mỗi shot chọn camera theo một trong hai góc.
4. **`summary`:** mở bằng `[reference generation]` (thêm ` + audio reference` nếu dùng audio), một đoạn ngắn, không nhãn mới.
5. **`retention_analysis`:** mỗi `<Subject N>` và `<Audio N>` một dòng, marker hợp lệ (`fully_preserved`, `partially_preserved`, `attribute_transfer`, `weak_reference`).
6. **`detailed_description`:**
   - Mở bằng một hai câu về style; `[Shot 1]` không có mốc thời gian; các shot sau có `At MM:SS.mmm` tăng dần, cách nhau từ 1,2 giây, nằm trong thời lượng.
   - 350–500 từ (cảnh dày thoại thì theo mốc thời gian của lời thoại).
   - Mỗi câu về khung hình có từ chuyển động camera hoặc "static shot".
   - Tả cái **xuất hiện**, không có câu phủ định hay danh sách cấm (H3 không có nhánh negative).
   - Hướng và bố cục không gian khớp ảnh scene (và ảnh reverse nếu có) và beat text; không bịa phần không gian mà cả hai ảnh đều không có; không bịa sự kiện, địa điểm, nguồn sáng hay thời tiết mà beat không nêu.
   - Ánh sáng khớp `time_of_day` của beat.
7. **Thoại:** `<Subject N> (Sx) says, <d>[Language] …</d>` giữ nguyên văn lời thoại; beat im lặng không có thẻ `(Sx)` hay câu "says"; thoại cuối câu có `.`, `?` hoặc `!`.
8. **`overall_soundscape`:** 1–4 câu, không lặp thoại. **`non_diegetic_music`:** `N/A` nếu beat không có nhạc.
9. **Thời lượng:** `duration` ≥ `duration_needed`; đủ cho câu thoại cộng thời gian lắng nghe.
10. **Giữa các beat cùng scene:** ngoại hình nhân vật và môi trường nhất quán; hành động khớp nhau và không trùng lặp vô nghĩa.

## Bước 3: đầu ra
Một bảng theo từng beat (đạt / không đạt, mỗi lỗi kèm trích dẫn từ prompt), rồi kết luận: **đủ điều kiện thuê GPU** (mọi beat đạt) hay **chưa** (liệt kê lỗi và nguyên nhân trong code). Chưa đạt thì dừng ở đó; không thuê GPU.

## Bước 4: review hình sau khi render (chỉ đọc)

Ghép khung từ clip đã render, **mỗi 1,5 giây hoặc dày hơn** (lấy mẫu 2,5 giây đã bỏ sót điện thoại quay màn hình ra ngoài, đồng hồ sai kim và chữ méo):

```
uv run --no-sync python .claude/skills/h3-prompt-review/contact_sheet.py <out_dir> output/<owner>/<project>/videos/beats/ep001/beat_*.mp4 --every 1.2
```

Mở từng ảnh và đối chiếu văn bản beat. Mỗi clip kiểm:
1. **Tay và vật cầm:** đủ ngón, đúng tay; điện thoại, sách, báo quay mặt về người cầm (màn hình ra camera chỉ khi cận cảnh màn hình là chủ thể).
2. **Chữ trên hình:** tiêu đề, biển, màn hình khớp từng chữ với beat; không có chữ lạ (tên báo, nhãn). Chữ lạ lặp ở nhiều clip thì nằm trong ảnh tham chiếu prop: sửa ở prompt sinh ảnh prop.
3. **Đồng hồ và giờ:** kim đúng giờ của beat, hoặc dùng chữ số.
4. **Trang phục từng lớp** giữ nguyên giữa các clip (khăn, áo khoác, phụ kiện); khuôn mặt cùng một người giữa clip v16 và multishot.
5. **Hướng và vị trí:** đi vào hay ra qua cửa, lên hay xuống cầu thang khớp kịch bản và ảnh cảnh; chỗ ngồi, hướng nhìn không đổi trong take.
6. **Cảnh tĩnh** vẫn có thở, chớp mắt, tóc hoặc vải lay; không đứng như tượng.
7. **Điểm nối segment (multishot):** cùng không gian, ánh sáng, không nhảy cảnh.
8. Artifact: vệt mờ ở sàn, nếp gấp lệch, vật dư; ghi mức nặng nhẹ.

Kết quả là bảng lỗi (clip, mô tả, mức, nguyên nhân, hướng sửa **trong code**). Không đánh giá được âm thanh bằng cách này: nghe riêng.
