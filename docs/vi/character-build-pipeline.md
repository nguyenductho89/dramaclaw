# Pipeline build nhân vật (`structured_v1`)

Tài liệu này mô tả từng bước của `POST /projects/{id}/characters/build`: LLM đề xuất ở đâu, code kiểm tra ở đâu, và vì sao thiết kế như vậy. Nội dung được rút ra từ code, các tham chiếu dạng `file:hàm` có thể tra lại.

| Thành phần | File |
|---|---|
| Route | `src/novelvideo/api/routes/characters.py` (`build_characters`) |
| Task runner | `src/novelvideo/task_backend/runners/graph_build.py` (`_run_build_characters`) |
| Điều phối | `src/novelvideo/structured_builders.py` (`build_characters_structured`, `_publish_characters`) |
| Trích xuất, gộp, phân xử, ngoại hình | `src/novelvideo/structured_extraction.py` |
| Cắt nguyên tác | `src/novelvideo/story_analysis.py` (`chunk_source_text`) |
| Ghi DB | `src/novelvideo/sqlite_store.py` (`add_characters_atomic`) |

## 1. Tổng quan

Nguyên tắc xuyên suốt: **LLM chỉ được báo cáo những gì một đoạn văn bản chứng minh được, và mọi thứ nó trả về phải qua kiểm tra bằng code trước khi vào DB.**

```
 nguyên tác (novel/screenplay)
        │
 [1] Code  chia chunk (theo scene/chương, ~3000 ký tự, có hash)
        │
 [2] LLM   trích ứng viên nhân vật theo từng chunk (song song, có cache)
        │
 [3] Code  kiểm chứng + gộp theo luật (quote, tên có trong nguyên tác,
        │  alias tường minh, tiền tố chức danh)
        │
 [4] LLM   phân xử danh tính liên-chunk (1 lần gọi) ── Code giữ quyền chặn
        │
 [5] Code  fold case theo tên đã có trong DB
        │
 [6] LLM   bổ sung ngoại hình (theo batch 5 người, có cache)
        │  Code kiểm tra (age_group, face_prompt, 1 narrator duy nhất)
        │
 [7] Code  ghi DB nguyên tử, chỉ thêm người chưa có; chỉ vá ô trống
        │
 [8] Code  ghi evidence + đóng run
```

LLM xuất hiện ở bước 2, 4, 6. Cả ba dùng model cấu hình bởi biến `CHARACTER_BUILD_MODEL` (qua `get_newapi_text_pydantic_model`, mặc định code `gemini-3-flash-preview`; alias chính thức là `DC-character-builder-LLM` trong `official_defaults.py`).

### Triết lý: tách sai là rẻ, gộp sai là đắt

Tên nhân vật đồng thời là khoá chính SQLite, định danh REST và tên thư mục asset. Vì vậy:

- **Gộp sai** làm mất dữ liệu âm thầm, rất khó hoàn tác.
- **Tách sai** chỉ để lại một bản trùng nhìn thấy được, user tự gộp.

Mọi luật gộp bên dưới đều nghiêng về phía "thà để trùng". Khi nghi ngờ thì không gộp.

### Hai track pipeline

Dự án có thuộc tính vĩnh viễn `knowledge_pipeline` trong `project_config.json` (`knowledge_pipeline.py`):

- `structured_v1`: trích trực tiếp từ nguyên tác vào SQLite, không embedding, không graph. **Đây là pipeline mô tả trong tài liệu này.**
- `cognee_legacy` (mặc định khi thiếu field): đi qua `store.build_characters_from_graph()` trên knowledge graph Cognee.

`_run_build_characters` rẽ nhánh theo `is_structured_pipeline(ctx.state_dir)`. Track không bao giờ migrate.

## 2. Bước 0: vào pipeline

1. Route `POST /projects/{project}/characters/build` yêu cầu quyền `editor`, kiểm tra đã import novel (`has_imported_novel`), rồi enqueue task `build_characters` (episode 0). Body có cờ `fresh`.
2. Runner `_run_build_characters` mở store. Nếu `fresh=true` thì gọi `store.reset_character_analysis()` trước khi build.
3. `reset_character_analysis` đặt mọi chunk về `pending`, xoá artifact `characters` và cache `character_appearance`, `character_narrator`. Cache của scene dùng chung bảng nhưng không bị đụng.

Docstring của route còn ghi "从知识图谱补充缺失角色" (từ knowledge graph), đó là mô tả của track legacy, không còn đúng với `structured_v1`.

## 3. Bước 1: chia chunk (code, không LLM)

`chunk_source_text(text, spine_template)` trong `story_analysis.py`:

1. **Cắt theo ranh giới tự nhiên**
   - `spine_template == "drama"` (screenplay): `_chunk_by_scene`, cắt tại scene heading. Phần trước scene đầu (synopsis, cast list, tiểu sử nhân vật) thành chunk `scene-preamble`, vì thường là đoạn mô tả nhân vật dày nhất.
   - Còn lại (văn xuôi): `_chunk_by_chapter` qua `ChapterDetector`. Nếu không có marker chương thì rơi về `_chunk_by_window`.
2. **Chia nhỏ phần quá lớn**: `_split_oversized` cắt cửa sổ 6000 ký tự, overlap 200 (`_WINDOW_CHARS`, `_WINDOW_OVERLAP`).
3. **Gom phần quá nhỏ**: `_pack_small` gộp các section liền kề cùng loại tới mục tiêu ~3000 ký tự (`_TARGET_CHUNK_CHARS`), vì mỗi lần gọi model tốn vài giây bất kể ngắn hay dài.
4. Đánh lại `chunk_index`.

Mỗi `SourceChunk` mang `chunk_id`, `source_start/source_end` (offset tuyệt đối trong nguyên tác), `text`, `source_hash`, và `characters` (cast list tác giả viết sẵn trong scene heading nếu có).

Offset tuyệt đối là thứ giúp mọi evidence về sau trỏ ngược được về đúng vị trí trong nguyên tác.

### Run và resume

`_current_run` tìm analysis run theo khoá `(source_sha256, schema_version, pipeline_version, spine_template)`. Cùng một novel cắt theo screenplay và theo văn xuôi cho ra hai kế hoạch chunk khác nhau, nên `spine_template` nằm trong khoá để không kế thừa kết quả của nhau.

Chunk đã `done` được phát lại từ `result_json`, nhưng chỉ khi `source_hash` khớp byte-by-byte. Nếu văn bản đổi thì chunk đó bị tính lại. Nhờ vậy bấm "build" lần hai hoặc retry task không phải trả tiền lại cho cả cuốn.

**Replay cast cuối cùng**: nếu run đã xong hết chunk và có artifact `characters` thì dùng luôn, không gọi phân xử lại. Lý do (ghi trong code): một lần phân xử thứ hai có thể quyết định khác, khiến alias lại hiện thành nhân vật riêng. Ngoại lệ: nếu artifact lưu trước khi `normalize_character_name` thay đổi (ví dụ còn `"MOM (PHONE"`) thì bỏ artifact và phân xử lại.

## 4. Bước 2: LLM trích ứng viên theo chunk

`extract_characters_from_chunks` → `analyse(chunk)`:

- Agent: `Structured Character Extractor`, system prompt `CHARACTER_EXTRACTION_SYSTEM_PROMPT` (zh) hoặc `_EN` (project `asset_language=en`, theo quy tắc "mọi request cho en project hoàn toàn bằng tiếng Anh").
- Chạy song song giới hạn bởi `map_bounded(limit=default_llm_concurrency())`.
- Output theo schema `ChunkCharacterOutput`, mỗi `CharacterCandidate` có: `name`, `aliases` (chỉ alias nguyên tác nói thẳng), `appellations` (nickname, chức danh, danh xưng phải xuất hiện nguyên văn trong chunk), `gender` (`male`/`female`/rỗng), `description`, `evidence[]` (mỗi evidence có `quote` nguyên văn và `kind`: `mention`/`dialogue`/`description`).
- Prompt yêu cầu: chỉ dựa vào chunk này; không bịa quote; không chắc hai cách gọi là một người thì xuất hai nhân vật; narration, voice-over, chỉ dẫn máy quay, loa phát thanh, đám đông không phải nhân vật.
- Retry output do `model_gateway_output_retries(2)`. Khi hết retry, `_run_structured` biến lỗi thành `StructuredOutputFailure` kèm lý do từ retry prompt (`describe_output_failure`) để task log đọc được.

**Lỗi cục bộ**: chunk lỗi bị ghi log, đánh dấu `failed` (`mark_analysis_chunk_failed`), bỏ qua, không làm hỏng cả build. Chunk thành công được `mark_analysis_chunk_done` ngay lập tức nên build bị kill giữa chừng không mất phần đã làm.

## 5. Bước 3: kiểm chứng và gộp bằng luật (code)

`merge_character_candidates(outcomes)` chạy hoàn toàn bằng luật, không model. Đầu vào là cả chunk mới và chunk phát lại từ cache.

### 5.1 Các cổng loại bỏ (theo thứ tự cho từng ứng viên)

1. **`normalize_character_name`**: gộp khoảng trắng, bỏ dấu câu rìa, và bỏ phần ngoặc đuôi (speaker extension) như `MOM (PHONE)`, `MAYA (V.O.)`, `林默（画外音）`. Regex chấp nhận cả dấu đóng ngoặc bị thiếu.
2. **`is_generic_address`**: loại các từ chỉ vai trò thay vì người cụ thể (`GENERIC_ADDRESS_TERMS`: 母亲, 医生, 陛下, 女主, 大小姐, 校霸…). Tiền tố sở hữu không làm nó cụ thể: `你妈`, `他的母亲` vẫn bị loại.
3. **`name_is_attested(name, source)`**: tên phải xuất hiện ít nhất một lần trong **toàn bộ** nguyên tác (cộng cast list của các chunk). Chặn trường hợp model trả một câu có thật nhưng gắn tên không tồn tại (ví dụ quote `林默回到了家` gắn tên `王五`).
   - Cố ý kiểm trên toàn nguyên tác thay vì trong chunk đề xuất: code ghi rõ đã đo trên dữ liệu thật, luật chặt hơn không loại thêm gì, nhưng khi sai thì xoá mất nhân vật thật. Toàn nguyên tác "fail open" (sai thì chỉ gắn quote nhầm tên, là lỗi provenance chứ không phải đổi tên).
   - Ranh giới đã chốt: **bịa tên thì không vào được, gán nhầm quote thì có thể**. Gán nhầm chỉ giảm bằng prompt tốt hơn hoặc adjudicator, không bằng guard xoá nhân vật.
4. **`verify_evidence(quote, chunk)`**: tìm quote nguyên văn trong `chunk.text`, trả offset tuyệt đối. Nếu không thấy thì thử lại bỏ hết khoảng trắng (model hay chuẩn hoá khoảng trắng trong tiếng Trung); khớp kiểu này trả cả khoảng chunk. Không có quote nào hợp lệ thì **ứng viên bị loại**, dù model khẳng định thế nào.
   - Giới hạn đã nêu rõ: bước này chỉ chứng minh câu đó có trong đoạn, không chứng minh câu đó nói về nhân vật đó.

### 5.2 Ghép các ứng viên còn lại

- **Chuẩn hoá chữ hoa/thường**: `_spellings_by_case` + `_spelling_rank` chọn một cách viết cho các biến thể chỉ khác hoa/thường. Thứ tự ưu tiên: mixed-case, rồi ALL CAPS, rồi lowercase, hoà thì so tên, nên kết quả không phụ thuộc thứ tự chunk (screenplay viết cue lời thoại bằng chữ hoa, action line bằng sentence case).
- **Gender**: lấy giá trị `male`/`female` đầu tiên gặp. **Description**: lấy mô tả không rỗng đầu tiên.
- **Alias do model đề xuất**: chỉ thành alias thật nếu `find_explicit_aliases` tìm thấy câu nguyên tác nói thẳng. Ngược lại nó vào `ambiguous_with` (gợi ý cho user), không bao giờ tự gộp. Alias là từ chung chung thì bỏ hẳn.

### 5.3 `find_explicit_aliases`: alias tường minh

Dùng regex trên văn bản chunk, ba nhóm mẫu: `又名/本名/原名/真名/化名/人称/即`, `又/也 叫/称/唤`, `小名/乳名/别号/外号/绰号 (叫/是/为)`. Mỗi vế chỉ cắt 2 đến 6 chữ Hán.

Vì cửa sổ 2–6 chữ có thể mở giữa câu (ví dụ bắt được `家都知道林默`), `_resolve_side` chỉ chấp nhận vế nào khớp với một tên **đã được attest và đã extract**. Vế không resolve được bị coi là văn xuôi, không phải tên. Hệ quả có chủ đích: đôi khi bỏ lỡ một alias thật nếu chỉ một trong hai tên được extract, vì alias thiếu thì thấy được và gộp tay được, alias sai thì âm thầm đổi tên nhân vật.

Tập tên dùng làm "mỏ neo" chỉ gồm tên đã qua attest và không chung chung, gom từ tất cả chunk, để một chunk có thể neo tên của chunk khác nhưng một capture rác không tự neo chính nó.

### 5.4 `appellations`: biệt danh, chức danh, bỏ phiếu

Model có thể khai `appellations` (ví dụ `郑太`, `郑总` đều là 郑玉琴). Code:

1. Bỏ nếu rỗng, trùng tên chính, hoặc chung chung.
2. Phải tìm thấy nguyên văn trong chunk (`chunk.text.find`), nếu không bỏ.
3. Ghi một "phiếu" theo **vị trí tuyệt đối trong nguyên tác** (không theo số chunk, vì chunk overlap có thể đếm đôi một lần xuất hiện).

`_apply_appellation_claims` xử lý sau cùng:

- Một ứng viên duy nhất nhận → gán luôn.
- Nhiều người cùng nhận một biệt danh → người thắng phải có ít nhất `_APPELLATION_MIN_OCCURRENCES = 2` vị trí riêng biệt **và** hơn á quân ít nhất gấp đôi (hoặc hơn 1 nếu á quân có ít). Sát nhau thì không ai nhận.
- Biệt danh trùng tên một nhân vật đã tồn tại thì bỏ qua (nó là nhân vật riêng).

### 5.5 Gộp tiền tố chức danh

`_apply_title_qualified_merges` + `title_qualified_of(long, short)`: gộp `校长吴显德` vào `吴显德`. Điều kiện: `short` nằm trong `long` và phần dư, sau khi bỏ chữ `的` và bóc dần các token trong `TITLE_TOKENS` (校长, 董事长, 教授, 校霸, 佣人…), phải rỗng. Từ chỉ quan hệ họ hàng **cố ý không có trong danh sách**: `郑玉琴的女儿` trừ `郑玉琴` còn `女儿`, đó là người khác, gộp sẽ nhập cha mẹ và con làm một.

### 5.6 Gộp alias tường minh

`_apply_explicit_alias_merges`: với mỗi cặp alias tìm được, nếu cả hai đều là nhân vật thì gộp. Bên có nhiều evidence hơn thắng (tên chính là cái nguyên tác phát triển, không phải biệt danh thoáng qua); bên kia thành alias, evidence/chunk/gender/description được hợp nhất. Nếu một vế chưa từng được extract thì vế còn lại nhận nó làm alias.

Kết quả sắp xếp theo `(-số evidence, tên)`.

## 6. Bước 4: LLM phân xử danh tính liên-chunk

Luật không thấy được rằng `郑太` là `郑玉琴`, chỉ khi nhìn cả tập ứng viên mới thấy. `adjudicate_characters` làm đúng **một** lần gọi trên tập ứng viên (không đọc lại nguyên tác):

- Bỏ qua nếu có ít hơn 2 ứng viên.
- `_adjudication_prompt`: mỗi ứng viên kèm số lần xuất hiện, gender, description. Ứng viên hiếm (≤ `_CONTEXT_WINDOW_EVIDENCE_THRESHOLD = 6` evidence) được gửi kèm **cửa sổ ngữ cảnh ±220 ký tự** quanh mỗi lần xuất hiện, vì một quote đơn lẻ hiếm khi chứng minh danh tính (`小阳，你又闯祸了` không chứa `郑旭阳`, nhưng tên đầy đủ thường nằm gần đó). Ứng viên phổ biến chỉ gửi 3 quote đầu (`_ADJUDICATION_SAMPLE_QUOTES`).
- Output: `groups[]` (cùng một người: `canonical_name` + `alias_names`) và `non_characters[]`.
- Prompt dặn: chỉ dùng tên có trong input, không chắc thì không gộp, hai ứng viên đều nhiều bằng chứng độc lập không liên quan thì không gộp.

### Code giữ quyền quyết định cuối

Model chỉ **đề xuất**. Với mỗi group, code:

1. Chỉ nhận tên có thật trong tập ứng viên.
2. **Tự chọn tên chính**, không dùng `canonical_name` của model: ưu tiên tên có trong cast list của scene, rồi tên nhiều evidence nhất. (Để model chọn thì tên chính thức có thể bị gộp vào một biệt danh thoáng qua.)
3. Chỉ cho gộp "đi" một ứng viên nếu `may_merge_away`: **không** nằm trong cast list (`_roster_protects`) và có **tối đa 2 evidence** (`_MERGEABLE_EVIDENCE_CEILING`). Nhân vật có bằng chứng tốt đứng một mình, bị từ chối gộp và ghi log `拒绝归并`.
4. `non_characters` chỉ được **ghi log**, không xoá gì. Code giải thích: mọi ứng viên đã qua kiểm chứng nguồn, xoá thì đổi một bản trùng nhìn thấy được lấy một sự thiếu vắng vô hình, nên để tinh chỉnh luật trên dữ liệu thật trước.

Nếu lời gọi phân xử lỗi thì **giảm cấp** về kết quả chỉ-luật (ghi log cảnh báo), không làm hỏng build.

## 7. Bước 5: khớp chữ hoa/thường với DB

`fold_case_variants(merged, tên_đã_có_trong_DB)` chạy đầu `_publish_characters`. Tên là khoá chính phân biệt hoa/thường, nên `Maya` sẽ được chèn bên cạnh `MAYA` đã lưu. Quy tắc: tên khớp chính xác với tên đã lưu thì giữ nguyên (không bao giờ xoá hay đổi tên hàng có sẵn); còn lại lấy cách viết đã lưu nếu có, các mục rơi vào cùng một tên thì gộp thành một. Bước này cũng sửa trường hợp replay cast từ run cũ lưu trước khi extraction bỏ qua case.

## 8. Bước 6: LLM bổ sung ngoại hình

Tách riêng khỏi bước trích xuất vì hai hợp đồng khác nhau: trích xuất bị ràng buộc bằng chứng (mọi field phải có nguyên văn trong chunk, đó là thứ chặn nhân vật bịa), còn `face_prompt`, `role`, `body_type`, `age_group` thì không trích dẫn được (kịch bản viết "郑家悦" và việc cô ấy làm, không viết xương hàm cô ấy ra sao). Nhét vào chung sẽ phải nới đúng guard làm extraction đáng tin. Nên bước này chạy **sau khi cast đã chốt**, chỉ nhận tên đã sống sót qua kiểm chứng, và được phép suy luận hợp lý (không mâu thuẫn nguyên tác).

`enrich_character_appearances`:

- **Cache theo từng nhân vật**: `character_appearance_cache_key` là SHA-256 của `{version, language, name, aliases, gender, description, quotes (tối đa 4), synopsis}`. Sửa tiểu sử trong synopsis sẽ vô hiệu hoá mọi ngoại hình đã lưu, đúng ý vì đó là nguồn của hầu hết chúng.
- Chưa có trong cache thì chia **batch 5 nhân vật** (`_APPEARANCE_BATCH_SIZE`), chạy song song. Prompt kèm toàn văn synopsis/character bible (`_source_synopsis`, phần screenplay trước scene đầu) vì đó là nguồn mô tả ngoại hình dày nhất.
- Schema `CharacterAppearance`: `role`, `is_main` (người dẫn truyện/ngôi thứ nhất), `age_group` ∈ `child/youth/middle/elder`, `body_type`, `face_prompt` (chỉ đặc điểm khuôn mặt, **không** trang phục; trang phục để bước identity plan lo).
- Prompt có quy tắc ngôn ngữ nhãn riêng (`appearance_label_rule`), vì model coi `role`/`face_prompt` là nhãn chứ không phải văn xuôi, và schema description tiếng Trung từng khiến project `en` ra nhãn tiếng Trung.

### Các kiểm tra bằng code sau LLM

- **Khớp tên**: kết quả được tra theo `normalize_character_name(entry.name)` rồi lưu theo tên đã chốt (khoá chính), không theo cách model viết lại.
- **`normalize_age_group`**: ép về 1 trong 4 giá trị, mặc định `youth`. Giá trị này chọn giọng (`get_fish_voice_id`) và dẫn xuất băng tuổi của identity; giá trị lạ sẽ âm thầm vô hiệu hoá cả hai.
- **`is_usable_appearance`**: bắt buộc có `face_prompt` (portrait runner từ chối chạy khi thiếu). Không dùng được thì **không lưu cache và không xuất bản**; nhân vật đó vắng mặt, để ô trống nhìn thấy được thay vì chèn boilerplate mà mọi lần rebuild sẽ phát lại.
- **Batch lỗi** chỉ ghi log và bỏ batch, không raise.

### Chọn narrator (`is_main`) duy nhất, ổn định

`is_main` xếp hạng một nhân vật so với cả cast, mà cache key không thấy cả cast, nên **không bao giờ lưu `is_main` vào row của từng nhân vật** (`appearance_to_cache_payload` bỏ nó; nhân vật phát lại từ cache sẽ "bỏ phiếu trắng").

- Mỗi batch ghi phiếu `character_narrator` cho người được đề cử, mỗi người một khoá `narrator_vote_key(cast_key, character_key)`, nên các batch chạy song song không ghi đè nhau. Phiếu được ghi **trước** row của batch: nếu crash giữa chừng thì batch vẫn đang pending và lần sau sẽ hỏi lại.
- `_settle_narrator_nomination`: `_enforce_single_main` giữ tối đa một người theo **thứ tự cast** (không phụ thuộc batch nào xong trước), rồi `_recover_narrator` đọc mọi phiếu đã ghi và lấy người đầu tiên theo thứ tự cast. Nhờ đó build bị ngắt rồi chạy lại cho ra cùng narrator với build liền mạch.
- `_settle_narrator(store, appearances)` ở bước xuất bản: nếu DB đã có ai giữ cờ `is_main` thì tất cả đề cử trong lần build này bị gỡ. Build chỉ gieo narrator khi dự án chưa có, không bao giờ tranh với quyết định của user trong character workbench, và không để dự án có hai narrator.

## 9. Bước 7: xuất bản vào DB (code)

`_publish_characters`:

1. Tạo `NovelCharacter(name, aliases, gender, description)` cho từng ứng viên, rồi `_apply_appearance` ghi `role, is_main, age_group, body_type, face_prompt` và `fish_voice_id = get_fish_voice_id(age_group, gender)`.
   - `get_fish_voice_id` nhận cả `女`/`female` làm giới nữ; mặc định là nam nếu không nhận ra. Giọng lấy từ biến môi trường `FISH_VOICE_<BAND>_<GENDER>`, không cấu hình thì rỗng.
2. **`add_characters_atomic(candidates, skip_existing=True)`**: một transaction `BEGIN … COMMIT` (lỗi thì rollback), `INSERT … ON CONFLICT(name) DO NOTHING`. Hoặc tất cả cùng vào hoặc không ai vào, tránh một nửa cast khi lỗi giữa chừng. Nhân vật đã tồn tại bị bỏ qua hoàn toàn vì có thể đã có chỉnh sửa tay, portrait, identity, voice.
3. **`_repair_missing_appearances`** cho nhân vật đã có: chỉ điền **từng field còn trống**, mỗi field kiểm riêng (`face_prompt`, `role`, `body_type`). Không khoá cả bộ vì một field người dùng đã gõ tay.
   - Với `fish_voice_id` trống: `age_group` chỉ được thay bằng đáp án của model nếu nhân vật "chưa được mô tả" (không có role, không có body_type) và đang giữ mặc định `youth`; giọng được chọn từ băng tuổi cuối cùng được giữ để hai thứ không mâu thuẫn.
   - `is_main` chỉ được bật nếu hàng chưa có (một build trước giai đoạn này để mọi nhân vật `False` thì kể chuyện ngôi thứ nhất lỗi `未找到解说主角`).
   - Không bao giờ ghi đè thứ user đã gõ.

## 10. Bước 8: evidence và đóng run

- `replace_entity_evidence(run_id, "character", name, evidence)` ghi cho **mọi** nhân vật đã gộp, không chỉ người mới thêm. Xuất bản nhân vật và ghi evidence là hai bước; nếu bước 1 xong mà bước 2 lỗi thì lần retry thấy nhân vật đã có, nên nếu chỉ ghi cho người "mới" thì họ mất provenance vĩnh viễn. Hàm này ghi đè thay vì nối thêm nên idempotent, và không đụng hàng nhân vật user có thể đã sửa.
- `finish_analysis_run(status, error)` chỉ chạy **sau cùng**: `completed`, hoặc `partial` nếu có chunk lỗi (ghi `"{n} chunks failed"`).
- Artifact `characters` (cast cuối) chỉ lưu khi **không có chunk lỗi**. Lưu cast từ run thiếu chunk sẽ khiến lần sau phát lại một cast thiếu đúng những nhân vật nằm trong chunk lỗi đó.
- Nếu không có ứng viên nào còn lại thì run vẫn được đóng, trả `[]` và giữ nguyên dữ liệu nhân vật hiện có (không xoá gì).

## 11. Bảng phân vai LLM và code

| Giai đoạn | LLM làm | Code kiểm tra/ràng buộc |
|---|---|---|
| Chia chunk | không | cắt theo scene/chương/cửa sổ, hash từng chunk |
| Trích ứng viên | đề xuất tên, alias, quote | quote phải nguyên văn trong chunk; tên phải có trong nguyên tác; loại tên chung chung; chuẩn hoá tên |
| Gộp alias | khai alias/appellation | chỉ gộp khi nguyên tác nói thẳng hoặc tiền tố chức danh trong danh sách đóng; biệt danh tranh chấp phải thắng bỏ phiếu theo vị trí |
| Phân xử | đề xuất nhóm cùng người | code chọn tên chính, chỉ gộp ứng viên ≤ 2 evidence và không nằm trong cast list; `non_characters` chỉ ghi log |
| Ngoại hình | suy luận role, tuổi, thể hình, mặt | ép `age_group`, bắt buộc `face_prompt`, tên phải khớp, một narrator duy nhất |
| Ghi DB | không | transaction nguyên tử, chỉ thêm mới, chỉ vá ô trống, không ghi đè |

## 12. Các điểm cần nhớ khi sửa

- Thêm LLM call mới cho project `en`: phải có prompt/schema tiếng Anh, bọc `language_scope(...)`, lấy ngôn ngữ từ `store_asset_language(store)`, và thêm test vào `tests/test_english_requests.py` (xem `CLAUDE.md`).
- Đổi `normalize_character_name` hoặc luật gộp: artifact `characters` cũ có thể không còn hợp lệ. Hiện có kiểm tra "tên lưu ≠ tên chuẩn hoá thì phân xử lại"; đổi luật khác có thể cần bump version (`STRUCTURED_ANALYSIS_VERSION` trong khoá run, `CHARACTER_APPEARANCE_CACHE_VERSION` cho ngoại hình).
- Muốn ép tính lại toàn bộ: gọi build với `fresh=true`.
- Mở rộng danh sách `GENERIC_ADDRESS_TERMS` / `TITLE_TOKENS` thay vì nới luật gộp. Đặc biệt không đưa từ quan hệ họ hàng vào `TITLE_TOKENS`.
- Giới hạn đã biết: guard chặn tên bịa, không chặn việc gán nhầm quote cho nhân vật khác; một biệt danh chỉ có một chủ nhận được lấy ngay mà không bỏ phiếu.
