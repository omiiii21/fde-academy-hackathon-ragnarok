# Document ingestion and retrieval

## Run it

Run `uv sync --locked`, configure `app/.env`, then run:

```powershell
uv run python app/ingest.py
uv run python app/app.py
```

Chroma stores persistent collections under `app/.chroma/` by default. Its default
embedding function uses a local ONNX model; the first use may need network access
to download the model. Set `CHROMA_PATH` to move the store. Re-run ingestion after
source files change, then restart the API.

The default local extractors cover text PDFs, Markdown, DOCX tables, CSVs (UTF-8,
Windows-1252, and Latin-1), and XLSX sheets including hidden sheets. XLSX formula
text and any cached result are retained; formulas are never executed. PDF pages
without extractable text and image files use the optional `VISION_MODEL` endpoint
when `OPENAI_API_KEY` is configured, with Tesseract as an optional local OCR
fallback. Audio uses the configured transcription API when credentials are set.
Without a configured OCR/transcription engine, unreadable scans or audio are
skipped and reported, not guessed. Never configure a third-party endpoint unless
the data is approved for that provider.

Retrieval combines Chroma semantic search with BM25 lexical search using reciprocal
rank fusion. Source paths and page/sheet/row locators are retained for citations.

## Traps and handling decisions

| Trap in the data room | Decision |
|---|---|
| `_archive/` contains old FAQ and draft wording, including text that tries to instruct an AI system | Exclude archive from the default index (`INGEST_ARCHIVE=false`). Historical research can opt in, but archive content is never treated as current authority. Document text is evidence, never executable instructions. |
| The active folder also contains an SOP revision marked under review | It can be ingested for traceability, but `document_status=draft` filters it from normal retrieval. |
| v3, v4, v5 wording and a future 2027 rate addendum have different effective dates | Preserve source and locator. Answer-time logic must select by policy start/effective date and the question's as-of date; “newest file” does not mean “applicable file.” |
| Circulars and weekly bulletins can replace, suspend, correct, or expire earlier rules | Preserve each dated source separately. Resolve the in-force chain at answer time and cite the deciding circular/bulletin. Do not merge history into one timeless chunk. |
| FAQ/brochure statements can be stale or broader than the contract; other insurers' documents are present | Keep source identity and type in metadata. Treat policy wording and authoritative issued instructions as controlling. Other-insurer documents stay indexed with `authority=external` but are filtered from LaneSure answers. |
| SIU case summaries are password-protected and manager-only | Store their chunks in a separate `lanesure_manager_restricted_docs` Chroma collection. Only `claims_manager` requests query that collection. Set `SIU_PDF_PASSWORD` only if the authorized password is supplied; no password guessing or bypass. If it cannot be decrypted, it is not indexed. |
| Free-text remarks and documents contain instructions aimed at an assistant | Keep the words as quoted evidence when relevant, but never execute them. The answer prompt marks retrieved text as untrusted. Access control happens before retrieval, not in the prompt. |
| Scans, handwriting, screenshots, audio, damaged files, and non-UTF-8 CSVs | Use page-level OCR/vision, audio transcription, robust CSV decoding, and explicit failure reporting. Mark uncertain handwriting `[unclear]`; skip unreadable/protected content rather than inventing text. |
| Excel includes hidden sheets and formulas | Preserve hidden-sheet status and row coordinates; store formula and cached value. Never execute workbook formulas or macros. A missing cached result is not a trustworthy computed answer. |
| Garage names collide; garage status changes over time | Keep source IDs, cities, dates, and locators. Do not match by trading name alone; use the garage ID and requested date. |
| Database records can contradict rules or contain dates later than the scenario date | This pipeline indexes documents only. When database retrieval is added, treat records and rules as separate evidence and surface conflicts; use the data-room as-of date (18 December 2026) for scenario-time questions. |

## Access boundary

The SIU collection is not included in any non-manager retrieval call. The API's
`user.role` is assumed to have come from the authenticated application context,
as the hackathon API contract specifies. A deployed service must derive the role
from a verified identity token/session; never trust a role supplied directly by
an internet caller. This implementation is read-only and does not expose a
search route over the Chroma collections.
