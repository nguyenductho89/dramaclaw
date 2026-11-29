# Luồng Auto-extract characters (`structured_v1`)

Tài liệu này mô tả điều gì xảy ra khi bấm **Auto-extract** ở Asset Library → Characters. Nội dung được đối chiếu giữa code và một lần chạy thật.

Phạm vi: project `structured_v1`. Project cũ (`cognee_legacy`) đi nhánh khác ([§8](#8-nhánh-cognee_legacy)).

## 1. Lần chạy được đối chiếu

| Mục | Giá trị |
|---|---|
| Project | `Maya`: `structured_v1`, `spine_template=drama`, `asset_language=en` |
| Nguồn | `Untitled.md`, 8.039 ký tự, kịch bản tiếng Anh |
| Thời gian | 29/11/2026, 11:53:21 → 11:53:31 (giờ máy), khoảng 10,4 giây |
| Task | `build_characters`, chạy `inline`, `completed` |
| Model | `deepseek-flash` qua gateway custom `https://api.deepseek.com/v1` (xem lưu ý) |
| Kết quả | Thêm 7 nhân vật, bỏ qua 0, lưu 39 dòng bằng chứng |

**Lưu ý về model:** bản ghi của task không lưu tên model cho từng lời gọi. `deepseek-flash` được suy ra từ cấu hình đang hiệu lực (`CHARACTER_BUILD_MODEL` và `settings.db`).

## 2. Tổng quan

```mermaid
flowchart TD
    A["Nút Auto-extract / Re-extract"] --> B["Hộp thoại xác nhận"]
    B --> C["POST /characters/build"]
    C --> D["Task build_characters"]
    D --> E["B1. Chia đoạn (code)"]
    E --> F["B2. Trích nhân vật từng đoạn (LLM)"]
    F --> G["B3. Gộp theo luật (code)"]
    G --> H["B4. Phân xử trùng tên (LLM đề xuất, code quyết định)"]
    H --> I["B5. Viết ngoại hình (LLM)"]
    I --> J["B6. Lưu nhân vật, chỉ thêm tên mới (code)"]
    J --> K["B7. Lưu bằng chứng, đóng analysis run (code)"]
```

Không có knowledge graph, embedding hay `cognee.search` trong nhánh này.

## 3. Từ giao diện tới task

1. Nút **Auto-extract** và **Re-extract** cùng mở hộp thoại "Re-extract characters" rồi gọi `handleBuild` ([characters.lazy.tsx](../../frontend/src/routes/_app/projects.$project/characters.lazy.tsx)).
2. `useBuildCharacters` gọi `POST /api/v1/projects/{id}/characters/build` ([characters.py](../../src/novelvideo/api/routes/characters.py)).
3. Route yêu cầu quyền `editor` và nguyên văn đã import. Sau đó nó **xếp task vào hàng đợi** rồi trả về ngay. `200 OK` chưa có nghĩa là trích xuất thành công.
4. Giao diện theo dõi tiến độ qua `/tasks/build_characters/0/stream`.
5. Runner [graph_build.py](../../src/novelvideo/task_backend/runners/graph_build.py) thấy project là `structured_v1` nên gọi `build_characters_structured` ([structured_builders.py](../../src/novelvideo/structured_builders.py)). Tên file `graph_build.py` không có nghĩa nhánh này dùng graph.

## 4. Các bước xử lý

Các hàm trích xuất, gộp, phân xử và viết ngoại hình nằm trong [structured_extraction.py](../../src/novelvideo/structured_extraction.py).

### B1. Chia đoạn (code)

`chunk_source_text` ([story_analysis.py](../../src/novelvideo/story_analysis.py)):

- Kịch bản drama được cắt theo tiêu đề cảnh. Phần trước cảnh đầu tiên cũng được giữ lại.
- Mục dài hơn 6.000 ký tự bị tách thành các cửa sổ.
- Các mục ngắn liền nhau được gộp tới cỡ mục tiêu 3.000 ký tự.
- Mỗi đoạn giữ vị trí ký tự trong nguyên văn và một mã băm.

Lần chạy này có **4 đoạn**: `0–1402`, `1402–4067`, `4067–6370`, `6370–8039`.

Lúc import, hệ thống đã tạo sẵn một *analysis run* cho 4 đoạn này. Run chỉ được dùng lại khi mã băm nguyên văn, phiên bản schema, phiên bản pipeline và `spine_template` đều khớp.

### B2. Trích nhân vật từng đoạn (LLM)

| Mục | Giá trị |
|---|---|
| Agent | `Structured Character Extractor` |
| Biến model | `CHARACTER_BUILD_MODEL` |
| Số lời gọi | 1 cho mỗi đoạn chưa có kết quả lưu sẵn |
| Chạy song song | `STRUCTURED_LLM_CONCURRENCY` (mặc định 2; `.env` lúc chạy cũng là 2) |
| Đầu ra | `name`, `aliases`, `appellations`, `gender`, `description`, `evidence[]` |
| Reasoning | Gửi `reasoning_effort: "none"` |

Prompt yêu cầu mỗi nhân vật có ít nhất một câu trích nguyên văn. Narrator/voice-over và nhóm đông người không được coi là nhân vật.

Đoạn xong được lưu ngay vào `story_analysis_chunks`. Đoạn lỗi bị bỏ qua và ghi `failed`, các đoạn khác vẫn tiếp tục. Lần chạy này **4/4 đoạn thành công**:

| Đoạn | Tên model trả về |
|---|---|
| 0 | `Maya` |
| 1 | `Maya`, `Old Woman`, `ANNOUNCER OS` |
| 2 | `Maya`, `MOM`, `MOTHER FIGURE`, `old woman` |
| 3 | `Maya`, `MOM`, `OLD WOMAN`, `MOTHER FIGURE` |

### B3. Gộp theo luật (code)

`merge_character_candidates`:

1. **Kiểm tra tên:** tên phải xuất hiện trong nguyên văn hoặc danh sách nhân vật của cảnh. Tên xưng hô chung bị loại.
2. **Kiểm tra bằng chứng:** câu trích phải có trong đoạn, cho phép lệch khoảng trắng. Ứng viên không còn bằng chứng nào bị loại.
3. **Gộp tên chỉ khác hoa thường** (`Old Woman`, `old woman`, `OLD WOMAN`). Cách viết được giữ: ưu tiên dạng viết hoa lẫn viết thường, rồi tới dạng viết hoa toàn bộ, cuối cùng là viết thường toàn bộ. Kết quả không phụ thuộc thứ tự các đoạn. Cách gọi chỉ khác hoa thường với tên chính không trở thành alias. *Lần chạy được đối chiếu diễn ra trước thay đổi này, khi bước này còn phân biệt hoa thường.*
4. **Gán cách xưng hô** (`appellations`) làm alias, nếu cách gọi đó có trong đoạn. Khi nhiều nhân vật cùng nhận một cách gọi, cần ít nhất 2 vị trí khác nhau và phải thắng rõ ràng.
5. **Gộp alias được nói rõ** và **tên kèm chức danh** (ví dụ `校长吴显德` → `吴显德`).

Alias do model đề xuất trong `aliases` chỉ được nhận khi nguyên văn nói rõ.

### B4. Phân xử trùng tên (LLM đề xuất, code quyết định)

Một lời gọi `Structured Character Adjudicator`, cùng `CHARACTER_BUILD_MODEL`. Đầu vào là danh sách ứng viên kèm bằng chứng. Ứng viên có tối đa 6 bằng chứng được kèm thêm ngữ cảnh 220 ký tự mỗi phía. Bước này bỏ qua nếu chỉ có dưới 2 ứng viên.

Code kiểm soát đề xuất của model:

- Chỉ gộp được các tên đã có trong danh sách ứng viên.
- Tên chính do code chọn: ưu tiên tên có trong danh sách nhân vật của cảnh, rồi tới tên nhiều bằng chứng nhất.
- Một ứng viên chỉ bị gộp vào tên khác khi có **tối đa 2 bằng chứng** (`_MERGEABLE_EVIDENCE_CEILING`) và không được danh sách nhân vật của cảnh bảo vệ (so tên không phân biệt hoa thường).
- Danh sách "không phải nhân vật" **chỉ được ghi log, không xoá**.
- Nếu lời gọi lỗi, hệ thống giữ kết quả của B3.

Log của lần chạy:

```
拒绝归并 OLD WOMAN → Old Woman：证据 4 条
拒绝归并 old woman → Old Woman：证据 3 条
裁决认为不是角色（仅记录，未删除）：ANNOUNCER OS
裁决完成: 7 → 7 个角色
```

Nghĩa là: model đề xuất gộp ba tên bà lão, nhưng code từ chối vì `OLD WOMAN` có 4 bằng chứng và `old woman` có 3, đều vượt ngưỡng 2.

Khi không đoạn nào lỗi, danh sách sau phân xử được lưu vào `story_analysis_artifacts` (`artifact_type=characters`).

### B5. Viết ngoại hình (LLM)

| Mục | Giá trị |
|---|---|
| Agent | `Structured Character Appearance`, cùng `CHARACTER_BUILD_MODEL` |
| Lô | 5 nhân vật mỗi lời gọi. 7 nhân vật = **2 lời gọi** |
| Đầu vào | Tên, alias, giới tính, mô tả, tối đa 4 câu trích, phần mở đầu trước cảnh đầu tiên (nếu có) |
| Đầu ra | `role`, `is_main`, `age_group`, `body_type`, `face_prompt` |

Khác với B2, bước này **được phép suy đoán** miễn không mâu thuẫn với nguyên văn. Chi tiết khuôn mặt và vóc dáng trong kết quả có thể do model tự đặt ra, nên cần người duyệt.

- `age_group` ngoài `child/youth/middle/elder` được đổi thành `youth`.
- Câu trả lời không có `face_prompt` bị loại, nhân vật đó để trống ngoại hình.
- Chỉ giữ tối đa một `is_main`. Lần này là `Maya`.
- Giọng Fish Audio (`fish_voice_id`) được gán theo tuổi và giới tính.
- Kết quả được cache theo từng nhân vật. Lần này có 7 dòng ngoại hình và 1 dòng `character_narrator` trong `story_analysis_item_cache`.

### B6. Lưu nhân vật (code)

- `add_characters_atomic(skip_existing=True)` ghi vào bảng `characters` trong một transaction.
- Trước khi viết ngoại hình và lưu bằng chứng, `fold_case_variants` đưa tên về cách viết **đã có trong bảng**. Ví dụ đã có `MAYA` thì `Maya` không được thêm. Các mục rơi vào cùng một tên được gộp bằng chứng.
- Tên khớp chính xác một dòng đã có thì được giữ riêng. Re-extract **không xoá, không đổi tên** các bản ghi đã tồn tại, kể cả khi chúng chỉ khác hoa thường.
- Khoá chính của bảng vẫn phân biệt hoa thường. Việc tạo nhân vật bằng tay không đi qua bước này.
- Trường chữ đã có nội dung **không bị ghi đè**. `_repair_missing_appearances` chỉ điền `face_prompt`, `role`, `body_type` đang trống. `is_main` chỉ được bật nếu project chưa có nhân vật chính.
- `age_group` chỉ được ghi khi nó còn là mặc định `youth`, cả `role` và `body_type` đều trống, và chưa gắn giọng.
- `fish_voice_id` đang trống chỉ được điền khi tra ra preset khác rỗng. Giọng được chọn theo `age_group` được giữ lại.
- Bước này không tạo identity hay ảnh chân dung (`identities_json = []`). Các request `portrait.png` trả 404 trong log là do chưa có ảnh.

### B7. Lưu bằng chứng và đóng run (code)

Bằng chứng kèm vị trí ký tự được ghi vào `entity_evidence` (39 dòng). Sau đó run chuyển sang `completed`, hoặc `partial` nếu có đoạn lỗi.

## 5. Số lời gọi LLM của lần chạy

| Bước | Số lời gọi |
|---|---|
| B2. Trích xuất | 4 |
| B4. Phân xử | 1 |
| B5. Ngoại hình | 2 |
| **Tổng** | **7** |

Con số này suy ra từ code và các bản ghi trong database, **với giả định không có lần thử lại**. Hệ thống không lưu log từng request cho lần chạy này, nên chưa xác nhận được số request thật, token hay chi phí.

## 6. Kết quả và vấn đề chất lượng

| Tên | Alias | Tuổi | Bằng chứng | Ghi chú |
|---|---|---|---|---|
| `Maya` | | youth | 15 | `is_main` |
| `MOM` | `MOM (PHONE` | middle | 6 | alias hỏng |
| `MOTHER FIGURE` | 3 alias, gồm `the woman` | middle | 6 | alias quá chung |
| `OLD WOMAN` | | elder | 4 | nghi trùng |
| `Old Woman` | | elder | 4 | nghi trùng |
| `old woman` | | elder | 3 | nghi trùng |
| `ANNOUNCER OS` | | youth | 1 | không phải nhân vật |

### 6.1. Một vai bà lão thành 3 bản ghi

- Lúc chạy, B3 và B6 phân biệt hoa thường, nên ba cách viết là ba tên.
- B4 đề xuất gộp nhưng bị chặn bởi ngưỡng 2 bằng chứng.
- Hệ quả: ba bản ghi có ba `face_prompt` khác nhau. Nếu giữ nguyên, các bước sau có thể coi đây là ba người.

Việc ba tên này có đúng là một người hay không thì người viết kịch bản cần quyết định.

Ngưỡng này là chủ ý trong code: gộp nhầm làm mất dữ liệu một cách âm thầm, còn tách nhầm thì người dùng còn thấy và sửa được.

**Đã sửa:** tên chỉ khác hoa thường giờ được gộp ở B3, trước khi tới ngưỡng này. Gộp lại từ 4 kết quả thô đã lưu của lần chạy trên cho **5 ứng viên** (trước đây 7), trong đó `Old Woman` có 11 bằng chứng. Đây là kết quả của bước gộp theo luật, chưa gồm B4. Ngưỡng 2 không đổi. Đổi lại, hai nhân vật cố ý chỉ phân biệt bằng cách viết hoa sẽ bị coi là một.

Ba bản ghi đã nằm trong database của Maya **không tự gộp lại**. Cần xoá tay các bản thừa.

### 6.2. Alias `MOM (PHONE` thiếu dấu đóng ngoặc

`normalize_character_name` cắt các ký tự `()` ở hai đầu chuỗi. Với `MOM (PHONE)`, dấu `)` cuối bị cắt còn `(` ở giữa được giữ lại. Chuỗi bị cắt vẫn khớp với nguyên văn nên được nhận làm alias.

### 6.3. `the woman` thành alias của `MOTHER FIGURE`

`GENERIC_ADDRESS_TERMS` chỉ có từ tiếng Trung, nên cách gọi chung bằng tiếng Anh không bị lọc. Theo thiết kế, alias được dùng để nhận diện nhân vật ở các bước sau. Vì vậy `the woman` có nguy cơ trỏ nhầm người.

Cùng nguyên nhân: danh sách chức danh và mẫu "alias được nói rõ" ở B3 cũng chỉ hỗ trợ tiếng Trung.

### 6.4. `ANNOUNCER OS` vẫn được tạo

Prompt B2 yêu cầu bỏ voice-over nhưng model vẫn trả về tên này. B4 nhận ra nó không phải nhân vật nhưng theo thiết kế chỉ ghi log. B5 còn tạo cho nó một `face_prompt` mô tả "không có khuôn mặt".

### Nên làm gì trước các bước tiếp theo

1. Xem lại ba bản ghi bà lão. Nếu là một người, giữ một bản và xoá hai bản kia. Bằng chứng không được chuyển sang bản được giữ cho tới khi Re-extract.
2. Xoá `ANNOUNCER OS` nếu không cần tài sản cho giọng này.
3. Sửa alias `MOM (PHONE` và cân nhắc xoá `the woman`.
4. Duyệt `face_prompt`, `age_group`, `body_type`.
5. Sau khi dọn dẹp, hạn chế bấm Re-extract: bản ghi đã xoá vẫn quay lại, **trừ bản chỉ khác hoa thường** với một tên còn lại (xem [§7](#7-bấm-re-extract)).

## 7. Bấm Re-extract

Hộp thoại ghi *"re-extract from the graph and overwrite existing character data"*. Với nhánh này, phần "graph" **không đúng**. Phần "overwrite" cũng không đúng: trường đã có nội dung được giữ nguyên.

Khi nguyên văn, template và phiên bản pipeline không đổi, và run đã xong không có đoạn lỗi, theo code:

| Bước | Hành vi |
|---|---|
| B2, B3, B4 | Dùng lại artifact đã lưu, không gọi model |
| B5 | Dùng cache nếu đầu vào ngoại hình không đổi |
| B6 | Gộp tên chỉ khác hoa thường, thêm tên chưa có trong bảng, điền trường trống của nhân vật đã có |

> ⚠️ **Xoá rồi Re-extract làm nhân vật quay lại.** `delete_character` chỉ xoá dòng trong bảng `characters`, không sửa artifact. Lần Re-extract sau thấy tên đó "chưa có" và thêm lại. Theo cùng cơ chế, tên cũ của nhân vật đã đổi tên cũng có thể được thêm lại (trường hợp đổi tên chưa chạy thử). **Ngoại lệ:** tên chỉ khác hoa thường với một nhân vật còn trong bảng thì không được thêm lại, kể cả khi artifact được lưu trước thay đổi này.

**Lỗi ghi đè `age_group` (đã sửa).** Trước đây `_repair_missing_appearances` coi `fish_voice_id` trống là "chưa ai chọn tuổi", rồi ghi lại `age_group` theo kết quả của model. Preset giọng mặc định là rỗng, nên trong lần chạy được đối chiếu cả 7 nhân vật đều trống `fish_voice_id` và tuổi sửa tay bị mất ở mỗi lần Re-extract. Quy tắc hiện tại nằm ở [B6](#b6-lưu-nhân-vật-code), có test trong [test_structured_builders.py](../../tests/test_structured_builders.py).

Giới hạn còn lại: bảng không ghi tuổi là do ai chọn. Một nhân vật được tạo tay với tuổi `youth`, **không có** `role`, `body_type` và giọng, vẫn nhận tuổi từ model.

### Đã chạy thử trên bản sao database

Điều kiện: bản sao `data.db` của Maya, mọi lời gọi model bị chặn. Database thật không đổi.

| Thử nghiệm | Kết quả |
|---|---|
| Xoá `ANNOUNCER OS` rồi chạy lại | Được thêm lại. Log: `已新增 1 个角色，跳过已有 6 个`. 0 lời gọi model |
| Xoá `Old Woman` và `old woman`, giữ `OLD WOMAN`, rồi chạy lại | Hai bản đã xoá **không quay lại**. 0 lời gọi model |
| Giữ đủ 3 bản ghi bà lão rồi chạy lại | Cả 3 được giữ nguyên, không thêm bản nào |
| Trước khi sửa lỗi: đổi tay `MOM` sang `elder` | `age_group` bị đổi về `middle` |
| Sau khi sửa lỗi: `MOM` → `elder`, `MOTHER FIGURE` → `youth` | Cả hai được giữ nguyên. 0 lời gọi model, không có dòng nào bị cập nhật |

## 8. Nhánh `cognee_legacy`

Project không có trường `knowledge_pipeline` đi nhánh cũ: `cognee.search` lấy ngữ cảnh từ knowledge graph, rồi LLM của Cognee (`COGNEE_LLM_MODEL`) trả danh sách nhân vật. Nhánh này cũng chỉ thêm nhân vật còn thiếu. Nó không nằm trong lần chạy được đối chiếu.

## 9. Tự kiểm tra lại

| Muốn xem | Nơi xem trong `state/<owner>/<project>/data.db` |
|---|---|
| Log từng bước của task | `task_states.logs_json`, `task_type='build_characters'` |
| Trạng thái run | `story_analysis_runs` |
| Kết quả thô từng đoạn | `story_analysis_chunks.result_json` |
| Danh sách sau phân xử | `story_analysis_artifacts` |
| Cache ngoại hình | `story_analysis_item_cache` |
| Bằng chứng | `entity_evidence` |
| Kết quả cuối | `characters` |

Mở ở chế độ chỉ đọc:

```bash
sqlite3 'file:state/local/Maya/data.db?mode=ro' "select logs_json from task_states where task_type='build_characters'"
```

Log của API có dòng `Project task completed: build_characters/...` hoặc `Project task failed: ...`.
