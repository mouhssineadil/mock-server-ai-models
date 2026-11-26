# Mock server: per-test expected results ("scenarios")

Date: 2026-10-22
Status: Draft — awaiting review
Repos touched: `mock-server-ai-models` (main work), `ai-connect-cloud-functions` (small change), `mk-brain` (none, config only)

## 1. Goal

Today the mock returns the same sample VTT / MP4 for every job. Testers want to
upload the **expected** result before a test, run the pipeline, and have the mock
return exactly that content when the job completes.

Success criteria:

- A tester can register expected files under an id of their choice, set that id
  in the pipeline extras, and receive those files as the job result.
- Jobs without an id behave exactly as today.
- Works with more than one mock replica (no reliance on in-memory state for the
  expected files).
- First providers: **Lingopal** and **Camb.AI**. The mechanism (header + resolver)
  is provider-agnostic so Azure dubbing can be added later without redesign.

Out of scope (YAGNI): simulating failures/timing per scenario, automatic expiry,
validating the result content inside the mock.

## 2. End-to-end flow

```
tester ──PUT /admin/scenarios/{id}/files/{kind}/{lang}──► mock (stores in blob)
tester ──pipeline with extra arg mock_scenario_id={id}──► mk-brain
mk-brain ──POST /jobs {options:{apiKey, mock_scenario_id}}──► Azure Function
Azure Function ──job-creation request + header X-Mock-Scenario: {id}──► mock
mock: stores scenario id on the job record
Azure Function ──status / result requests (no header)──► mock
mock: resolves result by (job.scenario_id, kind, lang) → blob → copy + SAS → 302
tester (optional) ──DELETE /admin/scenarios/{id}──► mock
```

## 3. mk-brain

No code change. Any pipeline argument not in the reserved set
(`provider`, `operation`, `apiKey`, `sourceLanguage`, `languages`) already goes to
`extra_params` (`custom_model.py:103-113`) and reaches the Function as
`options.mock_scenario_id`.

Open check: if the control plane rejects arguments not declared on the model,
add `mock_scenario_id` (type `str`, optional, contexts `runtime`, `global`) to
`api/models/Predefined_CustomModel*.json`.

## 4. Azure Function (`ai-connect-cloud-functions`)

Add header `X-Mock-Scenario: <value>` when `options.mock_scenario_id` is a
non-empty string, on the **job-creation** request only:

- `provider_client.py` `_make_request` (around `:343`): when the context
  contains `mock_scenario_id`, add the header. `start_job` already merges
  `options` into the context (`:592`); status/result contexts do not, so the
  header is naturally limited to job creation.
- `file_transfer_service.py` upload calls (`:271`, `:313`, `:386`): same rule.
  Required because Camb.AI transcription creates its task during upload and
  skips `start_job` (`orchestrator.py:187`). The job request / options must be
  passed down to the upload path if not already available there.

Implemented in code, not via `providers.*.json` `headers`, because
`_substitute_placeholders` leaves unresolved `{mock_scenario_id}` as literal text.

Real providers never receive the header unless a tester sets the extra.

## 5. Mock server

### 5.1 Scenario admin API (new `src/scenarios.py`)

Open, like the existing `/admin/*` routes (no API key).

| Method | Path | Behaviour |
|---|---|---|
| `PUT` | `/admin/scenarios/{id}/files/{kind}/{lang}` | Raw body = file content. Creates or replaces. Returns `201` with the blob key. |
| `GET` | `/admin/scenarios/{id}` | Lists stored files (`kind`, `lang`, size, created_at). `404` if none. |
| `DELETE` | `/admin/scenarios/{id}` | Deletes all files of the scenario. `404` if none. |

Validation:

- `id`: `^[A-Za-z0-9_-]{1,64}$`, else `422`.
- `kind`: one of `vtt`, `mp4`, `mp3`, `wav`, else `422`.
- `lang`: `^[A-Za-z0-9_-]{1,16}$` (provider language code, or `source`), else `422`.
- Empty body → `422`.

### 5.2 Storage

Blob storage, same account/container/credentials as today
(`settings.blob_container`):

```
mock-scenarios/{id}/{kind}/{lang}.{kind}
```

`created_at` is recorded as blob metadata so a cleanup job can be added later.
No in-memory state for files → works across replicas.

### 5.3 Linking a job to a scenario

On job creation, read the `X-Mock-Scenario` header (if present and valid) and
store it on the job record as `scenario_id`:

- Lingopal: `POST /v1/videos/`, `POST /v1/subtitles/`
- Camb.AI: `POST /apis/dub`, `POST /apis/transcribe`

Job records stay in memory as today (existing multi-replica limitation for
status polling is unchanged; pin `maxReplicas=1` for tests if it bites).

### 5.4 Result resolution

Single helper, e.g. in `src/scenarios.py`:

```
async def resolve_result_url(job, kind, lang, default_url) -> str
```

Order:

1. `job.scenario_id` set and `mock-scenarios/{id}/{kind}/{lang}.{kind}` exists → that blob URL.
2. Same with `lang = "source"` → that blob URL (one VTT can serve all languages).
3. Otherwise → `default_url` (current sample). If a scenario id was set, log a
   warning naming the missing key.

The returned URL then goes through the existing `copy_blob_with_new_name` +
SAS + 302 path, so callers see no difference.

Call sites:

| Provider | Endpoint | kind / lang |
|---|---|---|
| Lingopal | `GET /v1/videos/{id}/download/{file_type}` | `file_type` / `language` query |
| Lingopal | subtitles download | `vtt` / `language` query |
| Camb.AI | `GET /apis/dub-result/{run_id}` → `video_url` | `mp4` / first target language |
| Camb.AI | `GET /apis/dub-result/{run_id}` → `audio_url` | `mp3` / first target language |
| Camb.AI | `GET /apis/transcript/{run_id}/{lang}` (`data_type=file`) | `vtt` (or requested ext) / `lang` |

### 5.5 Camb.AI JSON segment endpoints

`GET /apis/transcription-result/{run_id}` and the `transcript` field of
`dub-result` return JSON segments, not files. When the job has a scenario with a
resolvable `vtt`, the mock downloads it and converts each cue to
`{"start": ms, "end": ms, "text": "...", "speaker": "Speaker 1"}`.
Multi-line cue text is joined with a space; cue identifiers and `NOTE` blocks
are ignored. Without a scenario VTT, the current hard-coded segments are
returned.

Consequence: the Function rebuilds VTT from segments, so the final output has
the same cues (timings + text) but is not byte-identical to the uploaded file.
Tests must compare cues, not raw bytes.

### 5.6 Unknown scenario id

A job created with an id that has no files still completes and returns the
default samples, with a warning log. Chosen over failing the job so a typo is
not mistaken for a pipeline bug.

## 6. Testing

Mock server (pytest, alongside `tests/test_functional_*.py`; blob access mocked
as existing tests do):

- Admin API: put / list / replace / delete; validation errors.
- Lingopal video + subtitle jobs created with `X-Mock-Scenario` return the
  scenario file; without header return the sample.
- Camb.AI dub + transcription with header return scenario files / segments.
- Resolution fallback: exact lang → `source` → default.
- VTT → segments conversion (timings, multi-line text, NOTE/ids ignored).

Azure Function:

- Unit tests: header present when `options.mock_scenario_id` set, absent
  otherwise, for `start_job` and the upload path.

## 7. Rollout

1. Mock server change (backward compatible; deploy first).
2. Function change (no effect unless the extra is set).
3. Document the tester workflow (PUT files → set `mock_scenario_id` → run → DELETE) in the mock README.
