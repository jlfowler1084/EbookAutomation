# scan_bench report -- row0

| id | track | status | verdict | format | score | coverage | chapters | bookmarks | alignment | words | quality | footnotes L/U | ligatures | dbl-sp | anchor ratio | garble | convert s | vqa s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A1 | A | vqa_skipped_by_flag | scan_with_text | kfx | - | - | 1 | 0 | None | 265470 | 100 | 79/236 | 135 | 0 | 1.0 | - | 177.44 | None |
| A2 | A | vqa_skipped_by_flag | scan_with_text | kfx | - | - | 1 | 0 | None | 862683 | 100 | 0/0 | 4 | 35 | 1.0 | - | 663.36 | None |
| A3 | A | convert_timeout | scan_no_text | None | - | - | - | - | - | - | - | -/- | - | - | - | - | 1200.05 | None |
| A4 | A | vqa_skipped_by_flag | scan_with_text | kfx | - | - | 21 | 0 | None | 408576 | 100 | 0/0 | 0 | 0 | 1.0 | - | 191.98 | None |
| A5 | A | vqa_skipped_by_flag | scan_no_text | kfx | - | - | 0 | 0 | None | 704 | 100 | 0/0 | 0 | 0 | 1.0 | - | 454.06 | None |
| A6 | A | vqa_skipped_by_flag | scan_with_text | kfx | - | - | 1 | 0 | None | 117651 | 100 | 0/0 | 0 | 0 | 1.0 | - | 240.66 | None |
| A7 | A | vqa_skipped_by_flag | scan_no_text | kfx | - | - | 0 | 0 | None | 198066 | 100 | 0/0 | 2 | 0 | 0.0 | - | 456.89 | None |
| B1 | B | vqa_skipped_by_flag | digital_native | kfx | - | - | 22 | 21 | 0 | 221907 | 97 | 0/0 | 0 | 0 | 1.0 | - | 161.84 | None |
| B2 | B | vqa_skipped_by_flag | scan_with_text | kfx | - | - | 93 | 106 | 0 | 40597 | 100 | 0/51 | 0 | 0 | 1.0 | - | 128.8 | None |
| B3 | B | vqa_skipped_by_flag | digital_native | kfx | - | - | 34 | 42 | 0 | 76627 | 97 | 468/169 | 0 | 0 | 1.0 | - | 101.42 | None |
| B4 | B | vqa_skipped_by_flag | digital_native | kfx | - | - | 0 | 0 | None | 111230 | 97 | 370/187 | 0 | 0 | 1.0 | - | 101.25 | None |
| B5 | B | vqa_skipped_by_flag | scan_with_text | kfx | - | - | 0 | 0 | None | 209156 | 100 | 1/2082 | 1 | 0 | 1.0 | - | 283.23 | None |
| B6 | B | vqa_skipped_by_flag | digital_native | kfx | - | - | 114 | 18 | 0 | 46126 | 100 | 19/315 | 0 | 0 | 1.0 | - | 34.72 | None |

## Measurement artifacts (NOT findings)

- n_ctx: 32768 (source: models)
- total_slots: 1
- model_path: /srv/llm/models/Qwen3-VL-30B-A3B-Instruct-GGUF/Qwen3VL-30B-A3B-Instruct-Q4_K_M.gguf
- model_served: sb-vision
- pinned batch size: 1
- cloud_policy: off
- text target: http://localhost:8000/v1 / sb-chat (timeout 120.0s, identity 774b2bad9d1d)
- gate subject: None
- gate exit code: None
- gate deterministic: None
- post-run canary ok: None (n/a)
- provider_drift rows: none
- partial-coverage rows: none
- vqa_trusted False rows: none