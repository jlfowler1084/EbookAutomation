# R1 request-shape probe: blackwell

- probe: probe-blackwell-20261212T180508Z
- job kind: measurement
- started: 2026-12-12T18:05:08Z, finished: 2026-12-12T18:05:21Z
- identity hash: 774b2bad9d1d288270f458f3211906bff7afb1c3c6704b649e38a9f76dc7dd06
- serving run id: None
- observed max status age (s): None
- overall: pass

R1 margin: for each shape, both repeats must return HTTP 200, a parseable and valid answer, finish_reason stop, and no thinking output. Whether the two repeats are identical is recorded, not gated.

| shape | verdict | reasons | repeat identical | requests | latency max (s) | prefill ms max | decode ms max |
|---|---|---|---|---|---|---|---|
| intake_json_schema | pass | - | True | 2 | 2.047 | 437.2 | 1446.5 |
| text_json_object | pass | - | True | 2 | 0.984 | 495.8 | 214.5 |
| intake_json_schema_large | pass | - | None | 1 | 4.344 | 3145.6 | 1108.1 |
| text_json_object_large | pass | - | None | 1 | 4.421 | 4007.6 | 236.4 |

Answers are not stored: only a digest and a length per request, in the JSON record.
