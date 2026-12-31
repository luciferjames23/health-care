# PROJECT AUDIT — Healthcare Platform (for React Native / Expo mobile app)

Audit date: 2026-12-14 · Branch: `agents` · Method: static reading of the repository only. Nothing was executed against a database or external service. Secret values are never shown; only variable names appear.

---

## 1. OVERVIEW

**Purpose.** This is a hospital operations platform. Its main patient-facing part is an "AI Patient Desk" on WhatsApp. Through it, patients register, book, cancel and reschedule appointments, check doctor availability, and get reports, bills, discharge summaries and X-rays, in 7 Indian languages, by text or voice. Around this sits a large staff web dashboard with about 20 "AG-xx" AI agents: discharge, queue, follow-up, billing transparency, claim denial, pre-auth, SOAP notes, lab critical alerts, RAG, and a management copilot. There is also a radiology AI / PACS demo.

**Top-level tree (2 levels)**

| Path | Purpose |
|---|---|
| `backend/` | FastAPI API, WhatsApp agent, AI agents, SQL migrations |
| `backend/agent/` | WhatsApp/chat conversational engine (intent routing, state, language, LLM) |
| `backend/api/` | Core routers: auth, WhatsApp webhook, dashboard, web agent chat, feedback |
| `backend/routers/` | Feature routers (clinical ops, finance, queue, radiology, patient portal, AG agents…) |
| `backend/services/` | Business/agent services (queue, AG-11 follow-up, RAG, SOAP, billing, patient) |
| `backend/connectors/` | `databricks_connector.py` (Lakehouse/"gold" table queries) |
| `backend/db/` | Postgres connector, clinical-table bootstrap, radiology SQL migrations (`db/migrations`) |
| `backend/migrations/` | Main numbered SQL migrations (001–049) + 2 reconcile scripts |
| `backend/voice/` | WhatsApp Cloud API client, speech-to-text, text-to-speech |
| `backend/whatsapp_flows/` | WhatsApp Flow (native form) JSON for registration in 7 languages + deploy tool |
| `backend/knowledge/` | Hospital knowledge base retriever/seed + AI-trainer demo protocols |
| `backend/radiology_ai/` | X-ray AI (DenseNet121, YOLO11n checkpoints), DICOM/Orthanc/PACS services |
| `backend/utils/` | Phone normalisation, email (SMTP), TTL cache, timing logger |
| `backend/workers/` | Stand-alone AG-10 lab critical evaluation worker |
| `backend/scripts/` | Seed scripts and DB index/pool tuning |
| `backend/tests/` | pytest tests (5 files) |
| `backend/static/` | `welcome_banner.jpg` sent on WhatsApp greeting |
| `backend/scratch/` | Runtime logs/PDF/PNG output (webhook log, discharge PDFs) |
| `frontend/` | React 19 + Vite staff dashboard and patient portal (SPA) |
| `radiology_ohif_demo/` | Docker compose for the OHIF DICOM viewer + nginx gateway to Orthanc |
| `scripts/` | `dev.js`, a Node launcher for backend and frontend (`npm run dev` at root) |

**How it starts today**

| File | What it does | Ports |
|---|---|---|
| `start.bat` | Finds or creates `backend\.venv` (or `venv`) and pip-installs, runs `npm install` if needed, warns if ports are busy, opens 2 windows: `uvicorn main:app --reload --host 0.0.0.0 --port 8000` and `npm run dev`; a key press then calls `stop.bat` | 8000, 5173 |
| `start_backend.bat` | Activates or creates the venv, runs uvicorn with `--reload` | 8000 |
| `start_frontend.bat` | `npm install` if needed, then `npm run dev` | 5173 |
| `stop.bat` | `taskkill` on any process listening on 8000 or 5173 | — |
| `package.json` → `scripts/dev.js` | `npm run dev` at the root. Stops leftover uvicorn/vite processes holding the ports, then starts both .bat files in one console | 8000, 5173 |
| `docker-compose.yml` | `backend` (Dockerfile, python:3.11-slim, uses `backend/.env`, healthcheck `/health`) + `frontend` (Node 20 build → nginx) | `${PORT:-8000}`, `${FRONTEND_PORT:-5173}`→80 |
| `docker-compose.dev.yml` | Backend with `--reload` and a bind mount; frontend in `node:20-alpine` running `npm run dev` | 8000, 5173 |
| `backend/docker-compose.yml` | Same as the root compose, run from `backend/` | 8000, 5173 |
| `radiology_ohif_demo/docker-compose.yml` | `ohif/app:v3.10.1` + nginx gateway, proxying `/dicom-web` and `/wado` to Orthanc at `host.docker.internal:8042` | 3000 |

No database container is defined in any compose file. PostgreSQL is external.

---

## 2. TECH STACK

| Area | Finding |
|---|---|
| Backend language | Python. Dockerfile uses **python:3.11-slim**; Python 3.11 is installed locally |
| Framework | **FastAPI >=0.100.0**, Pydantic >=2.0.0 |
| Server | **uvicorn[standard] >=0.22.0** (ASGI) |
| Other backend libs | requests, httpx, psycopg2-binary, bcrypt, pyjwt (listed but JWT is hand-rolled, see §3), python-multipart, pypdf, python-docx, reportlab, pillow, openpyxl, phonenumbers, databricks-sql-connector, openai >=1.35.0 |
| Optional, not in requirements | torch/torchvision, pydicom, ultralytics: used by `radiology_ai`. `main.py` skips the radiology router if torch is missing |
| Frontend framework | **React ^19.2.8** (JSX and TSX mixed), React Compiler (babel-plugin-react-compiler) |
| Build tool | **Vite ^8.2.2** (+ @rolldown/plugin-babel). Dev proxy `/api` → `http://127.0.0.1:8000` |
| UI | **Tailwind CSS ^4.3.3**, lucide-react ^1.41.0, recharts ^3.10.1, custom CSS. No component library |
| State management | React Context (`context/AuthContext.tsx`, `context/RoleContext.tsx`), sessionStorage. No Redux/Zustand |
| Router | `react-router-dom ^7.18.4` gives only `<BrowserRouter>`. Pages are switched by `activePage` state in `App.jsx` plus `window.history.pushState` (no `<Routes>`) |
| Database | **PostgreSQL** (version NOT FOUND; external host set by env). Optional **Databricks** SQL warehouse for "gold/bronze" lakehouse tables |
| ORM / migrations | **No ORM.** Raw SQL through psycopg2 with a `ThreadedConnectionPool` (`db_config.py`, min 3 / max 20). Migrations are plain `.sql` files run by `backend/run_migrations.py` (no Alembic, no version table) |
| Cache / queue | In-process TTL dict cache (`utils/cache_service.py`). Redis: NOT FOUND. Celery: NOT FOUND. Message broker: NOT FOUND. Background jobs are asyncio loops started at FastAPI startup |
| Vector DB | NOT FOUND. RAG uses Postgres `tsvector` plus embeddings stored as **JSONB** (`migrations/023_create_hybrid_rag_schema.sql`) |
| AI / LLM | `agent/llm_providers.py`: `LLM_PROVIDER` = `gpt6luna` / `openai` / `gemini` / `google` / `mock` (OpenAI-compatible REST through `requests`, Gemini REST). **Groq** (llama-3.3-70b-versatile, whisper-large-v3-turbo for STT) for the discharge/nursing/billing agents and voice. Gemini is the STT fallback. LangChain: NOT FOUND. Anthropic/Claude: NOT FOUND |
| Docker services | `docker-compose.yml`: `backend`, `frontend`. `docker-compose.dev.yml`: `backend` (reload), `frontend` (node dev). Radiology: `ohif`, `gateway` |

---

## 3. BACKEND STRUCTURE

### 3.1 Module map (`backend/`)

| Module | Purpose |
|---|---|
| `main.py` | Builds the FastAPI app, mounts all routers, CORS, startup jobs |
| `db_config.py` | .env loader, Postgres pool, `get_db_connection()` |
| `config/config.py` | `Config` class (Postgres + Databricks env vars) |
| `appointment_service.py` | **Reusable** booking core: slots, book, cancel, reschedule, get |
| `preadmission_service.py` | Pre-admission workflow and WhatsApp notifications |
| `agent/agent_service.py` (12,441 lines) | `process_agent_message()`, the whole conversational orchestrator |
| `agent/llm_intent_router.py` | Primary LLM intent + entity router, with a rule fallback |
| `agent/intent_router.py`, `intent_detector.py` | Rule-based routing, symptom→department mapping, keyword intent detection |
| `agent/state_manager.py` | Conversation state load/save (Postgres) |
| `agent/language_service.py` | Language detection and all translated strings/buttons (7 languages) |
| `agent/tool_registry.py` | Thin "tools" over `appointment_service` + knowledge search; logs to `agent_action_logs` |
| `agent/llm_service.py`, `llm_providers.py` | LLM calls (structured extraction, free-text fallback) |
| `agent/message_aggregator.py` | Debounce that merges rapid consecutive WhatsApp texts (1.5 s window) |
| `agent/message_normalizer.py`, `entity_extractor.py`, `date_normalizer.py` | Text normalisation, entity/date parsing |
| `agent/patient_identification_service.py` | Patient lookup by phone, dependents for a parent |
| `agent/safety_service.py` | Deterministic medical emergency/safety check |
| `agent/feedback_agent.py` | Patient feedback analysis |
| `agent/response_validator.py`, `grounding_validator.py` | Normalise interactive payloads, grounding checks |
| `agent/discharge_pipeline.py`, `agent/router.py` | Discharge-summary agent pipeline (`/api/v1/agent/discharge/*`) |
| `api/*.py` | auth, whatsapp webhook, dashboard (5,122 lines), web agent chat + knowledge, feedback |
| `routers/*.py` | Feature domains (see endpoint list) |
| `services/*.py` | Queue (AG-06), follow-up (AG-11), RAG, SOAP (AG-17), billing, claims, preauth, patient 360, registration flow |
| `voice/` | `whatsapp_client.py` (Meta Graph API), `speech_to_text.py` (Groq Whisper → Gemini), `text_to_speech.py` |
| `radiology_ai/` | Model inference, DICOM, Orthanc client, PACS watcher, worklist |

### 3.2 App creation (`backend/main.py`)

- `app = FastAPI(title="Healthcare Clinical Intelligence API", version="2.1.0")`.
- Most feature routers are imported inside `try/except` and **skipped silently on import error** (only printed). The rest (`api/*`, appointments, rcm_beds, patient_portal, ag21, imaging, rag, ai_trainer, lab, soap) are imported directly.
- **CORS**: `CORSMiddleware` with a fixed list (localhost/127.0.0.1 on 5173, 3000, 8000) + comma-separated `CORS_ORIGINS` + regex `^https?://(localhost|127\.0\.0\.1)(:\d+)?$`, `allow_credentials=True`, all methods and headers.
- Global exception handler returns 500 with `str(exc)` in `detail` and echoes the request `Origin` in the CORS headers. Custom handlers map `EntityNotFoundError`→404 and `AppointmentError`→400 (`{success, error_code, message}`).
- **Startup**: pre-warms the DB pool and WhatsApp HTTP session; `scripts.apply_indexes_and_pool.apply_indexes()`; `initialize_radiology()`; starts 3 background loops (post-discharge feedback every 900 s, AG-11 follow-up every 60 s, queue monitor); `db.init_clinical_tables.init_clinical_tables()`.
- Static mount `/static` → `backend/static`.
- Swagger at `/docs` (FastAPI default).

### 3.3 Endpoints

The complete list (≈437 route decorators) is in **Appendix A**, grouped by file, with METHOD, path, auth dependency and purpose. It was extracted with an AST parse of all `@router/@app` decorators.

Webhook endpoints: `GET /api/whatsapp/webhook` (Meta verify) and `POST /api/whatsapp/webhook` (inbound messages and statuses). Both are in `api/whatsapp_routes.py`.

Auth summary by area:

| Area | Auth |
|---|---|
| `/api/dashboard/*`, `/api/queue/*`, `/api/v1/soap/*`, `/api/feedback/*`, `/api/rag/*` | `get_current_user` (see the dev-fallback caveat below) |
| `/api/v1/patient/*` (patient portal) | `require_patient_auth` (real JWT required) |
| `/api/radiology/*`, `/api/pacs/*`, `/api/imaging-orders/*` | `require_radiologist` / `require_radiologist_or_doctor` (JWT + DB role re-check) |
| `/api/appointments*`, `/api/doctors/{id}/slots`, `/api/patients/{id}/appointments` | **No auth** |
| `/api/agent/chat`, `/api/agent/voice/process` | **No auth** |
| `/api/v1/admin/*`, `/api/v1/clinical-ops/*` (most), finance, bronze, gold, discharge, billing, claims, preauth, AG-11, patient-mgmt | **No auth** |

### 3.4 Authentication / authorization

| Item | Finding |
|---|---|
| Files | `api/auth_helper.py`, `api/auth_routes.py` |
| Staff/doctor login | `POST /api/auth/login` `{username, password, role}`. Matches `users.username`, doctor_code, `users.phone` or `users.email` (special-case alias for one demo doctor) |
| Patient login | Same endpoint. If no staff user matches, looks up `patients` by `patient_code`/phone/email, then finds a user with role `patient` whose username equals the patient_code or phone, **or falls back to a generic user named `patient`** |
| Password check | bcrypt (`verify_password`). **A hard-coded set of fallback passwords is accepted for any account, and the hash is then reset to a default (values redacted)** — `auth_routes.py` `login()` |
| Password-free login | `POST /api/auth/select-account`: issues a token for any active username when the request comes from 127.0.0.1/::1, or from `*.trycloudflare.com` when `ALLOW_TEMPORARY_CLOUDFLARE_LOGIN=true` |
| Token type | Custom HS256 JWT built by hand (`encode_token`/`decode_token`, hmac + base64). Secret `JWT_SECRET_KEY` with a **hard-coded default in code (redacted)** |
| Payload | `user_id, username, role, auth_method, doctor_id, patient_id, patient_code, exp` |
| Expiry | 4 hours (14,400 s). No refresh token. Logout is client-side only |
| Header | `Authorization: Bearer <token>` (`HTTPBearer(auto_error=False)`) |
| Roles | `roles` table (migration seeds ADMIN, DOCTOR). Code also uses PATIENT, RADIOLOGIST, PATHOLOGIST, HOSPITAL MANAGEMENT and others |
| Guards | `get_current_user`, `require_admin`, `require_doctor_or_admin`, `require_radiologist`, `require_radiologist_or_doctor`, `require_patient_auth`; per-router guards (`require_management`, `require_staff`, `require_protocol_admin`, lab guards…) |
| **Dev fallback** | `get_current_user` returns a synthetic **ADMIN** user when there is no valid token, unless `RAG_DEV_MODE` is set to something other than 1/true/yes/empty. **It defaults to `"1"`**, so by default every `get_current_user` route is effectively open. Hard-coded demo bearer tokens are also accepted (values redacted) |
| Permissions table | `GET /api/v1/admin/permissions` exists; fine-grained permission enforcement: NOT FOUND |

### 3.5 Existing OTP logic

| Item | Finding |
|---|---|
| Where | `api/auth_routes.py` → `request_otp()` (`POST /api/auth/forgot-password/request-otp`), `reset_password()` (`POST /api/auth/forgot-password/reset-password`) |
| Scope | **Doctor password reset only** (`WHERE r.name = 'DOCTOR'`). Patient OTP login: NOT FOUND |
| Generation | `random.randint(100000, 999999)` (6 digits, not a CSPRNG) |
| Storage | **In-memory dict `OTP_STORE`**: lost on restart, not shared across workers. No attempt limit or rate limit |
| Expiry | 10 minutes |
| Delivery | Email only through `utils/email_service.send_otp_email()` (SMTP). SMS/WhatsApp delivery: NOT FOUND (the response text mentions a phone, but nothing is sent there). **The OTP is printed to the console** |

---

## 4. WHATSAPP FLOW

### 4.1 Message path, step by step

| # | Step | File → function |
|---|---|---|
| 1 | Meta calls `POST /api/whatsapp/webhook` | `api/whatsapp_routes.py` → `receive_webhook()` |
| 2 | Signature check: computes HMAC-SHA256 of the body with `META_APP_SECRET` against `X-Hub-Signature-256`. **A mismatch or missing header only logs a warning and processing continues.** 403 only if the secret is unset outside mock mode | `receive_webhook()` |
| 3 | Runs the sync handler in a threadpool | `handle_whatsapp_webhook(payload, background_tasks)` |
| 4 | Appends the raw payload to `backend/scratch/whatsapp_webhook_received.log` | same |
| 5 | **Status updates** (sent/delivered/read/failed) → update `messages.metadata`, `notifications`, `pre_admissions.status/remarks` | same |
| 6 | **Idempotency**: atomic claim of `wamid` (`processed_inbound_wamids` table + in-memory set) | `claim_inbound_wamid()` |
| 7 | Typing indicator / read receipt (background) | `voice/whatsapp_client.send_typing_indicator()` |
| 8 | Session: finds the ACTIVE `conversations` row for the number (exact or last-10-digit match); closes it after 24 h idle; otherwise the code is `WA_<number>_<epoch>` | `get_or_create_whatsapp_session()` |
| 9a | `text` → **debounced** by `message_aggregator` (1.5 s), then `process_and_send_reply()` | `_aggregator.add()` → `_global_whatsapp_flush_callback()` |
| 9b | `interactive` `button_reply` / `list_reply` → `process_and_send_reply(..., button_id)` | background task |
| 9c | `interactive` `nfm_reply` (WhatsApp Flow form) → `process_registration_flow_reply()` → `services/registration_flow_service.process_registration_flow_reply()` | background task |
| 9d | `audio`/`voice` → `process_voice_reply()`: `whatsapp_client.download_media()` → `speech_to_text` (Groq Whisper → Gemini fallback, 25 s deadline) → transcript sent into the same agent path | background task |
| 10 | AG-11 interceptor: `ag11_*` buttons or recovery phrases → `services/ag11_followup_service.resolve_patient_for_whatsapp()` / `evaluate_patient_response()` | `process_and_send_reply()` |
| 11 | **Agent**: `agent/agent_service.process_agent_message(conversation_code, patient_code=None, message_text, language_override, interactive_id)` | — |
| 11.1 | Load state | `state_manager.get_conversation_state()` |
| 11.2 | Feedback-workflow gate → `handle_feedback_workflow()` | agent_service |
| 11.3 | Very long keyword → `btn_*` mapping (book, cancel, bill, reports, x-ray, gender, dates, pay…), plus `message_normalizer.normalize_patient_message()` | agent_service ~L3160–3450 |
| 11.4 | Language: language button → `language_override` → `language_service.detect_language_shift()` → `detect_language()` | ~L3450 |
| 11.5 | Many stage gates (profile update, registration, patient identification, payment, booking stages…) | ~L3480–7640 |
| 11.6 | Logs the inbound message (`log_message_to_db`, rule intent from `intent_detector.detect_intent`) | ~L7652 |
| 11.7 | **Safety first**: `safety_service.check_medical_safety()` → EMERGENCY_GUIDANCE / SYMPTOM_GUIDANCE | ~L7656 |
| 11.8 | **LLM intent router**: `llm_intent_router.get_recent_conversation_history()` + `route_patient_message_llm()` → JSON {intent, department, dates, booking_for, relationship, …}. Falls back to `_rule_based_fallback()` / `intent_router.route_patient_message()` | ~L7771 |
| 11.9 | Overrides (registration in progress, farewell, confirmation pending, greeting), then a multi-patient selection gate (several patients on one WhatsApp number) | ~L7800+ |
| 11.10 | Intent handlers inside `process_agent_message` call `tool_registry.tool_*` → `appointment_service.*` (DB), `knowledge_service.answer_knowledge_question()`, `llm_service.extract_structured_info()`, and as a last resort `llm_service.llm_classify_intent_and_respond()` | L7900–12441 |
| 11.11 | State saved: `state_manager.save_conversation_state()`; AI reply logged in `messages` | — |
| 12 | Reply dispatch: welcome banner image, media image/document (X-ray PNG, discharge PDF), registration Flow form, buttons/list (`send_button_message`), or text (`send_text_message`); records the outbound wamid | `process_and_send_reply()` |

### 4.2 Provider

**Meta WhatsApp Cloud API** (Graph API `https://graph.facebook.com/{META_GRAPH_API_VERSION}`, default v25.0) using `requests`, in `voice/whatsapp_client.py`: `send_text_message`, `send_button_message` (auto button vs list), `send_list_message`, `send_template_message` (default template name `hospital_patient_welcome`), `send_image_message`, `send_document_message`, `send_audio_message`, `send_flow_message`, `upload_media`, `download_media`, `mark_message_read`, `send_typing_indicator`. Mock/simulation mode applies when `WHATSAPP_SIMULATION_MODE=true` or credentials are missing (`is_mock_mode()`). Twilio: NOT FOUND.

### 4.3 Intent Router

| Item | Finding |
|---|---|
| Primary | `agent/llm_intent_router.py` → `route_patient_message_llm()` (prompt built in `_build_prompt`, parsed in `_parse_llm_json`, checked in `_validate_and_normalise`) |
| Fallback | `_rule_based_fallback()` → `agent/intent_router.route_patient_message()` (keywords, `map_symptom_to_department`, `check_emergency`) |
| Audit detector | `agent/intent_detector.detect_intent()` (keyword rules; also maps to DB-allowed intents through `get_db_intent`) |
| Last-resort LLM | `agent/llm_service.llm_classify_intent_and_respond()` |
| Definition | `SUPPORTED_INTENTS` set + `INTENT_NORMALISATION_MAP` (aliases → canonical). Then `LLM_TO_HANDLER_INTENT` in agent_service remaps them to handler names |
| Routing style | **Both**: deterministic button/keyword pre-routing and stage gates first, safety rules, then the LLM (department only; the LLM never picks a doctor or writes to the DB), then rule fallback |

**SUPPORTED_INTENTS**: GREETING, PATIENT_REGISTRATION, NEW_PATIENT_REGISTRATION, EXISTING_PATIENT, PATIENT_DETAILS, PATIENT_PROFILE, SWITCH_PATIENT, MY_PROFILE, PATIENT_ID, BOOK_APPOINTMENT, DOCTOR_AVAILABILITY, CANCEL_APPOINTMENT, RESCHEDULE_APPOINTMENT, HOSPITAL_INFORMATION, APPOINTMENT_CONFIRMATION, APPOINTMENT_STATUS, APPOINTMENT_DETAILS, PATIENT_DETAILS_UPDATE, CHANGE_PROFILE, DEPENDENT_BOOKING, CHILD_APPOINTMENT, SYMPTOM_DOCTOR_RECOMMENDATION, GENERAL_MEDICAL_QUERY, CONFIRM_APPOINTMENT, CHANGE_APPOINTMENT_DETAILS, PRE_ADMISSION, EMERGENCY, HUMAN_ESCALATION, PATIENT_REPORTS, PATIENT_DOCUMENTS, BILLING_AND_PAYMENTS, FEEDBACK, THANK_YOU, HELP, UNKNOWN, CLARIFICATION_REQUIRED (+ GOODBYE / LANGUAGE_CHANGE through normalisation). Also used internally: AG11_FOLLOWUP, EMERGENCY_GUIDANCE, SYMPTOM_GUIDANCE.

### 4.4 Agents / handlers

| Agent / handler | File | What it does | Tables / services |
|---|---|---|---|
| Conversation orchestrator | `agent/agent_service.py` `process_agent_message` | All patient intents: registration, identification, booking, cancel, reschedule, status, profile, billing/pay, reports, X-ray, discharge docs, pre-admission, escalation | patients, appointments, doctors, departments, doctor_schedules, conversations, messages, payments, patient_reports, bills, pre_admissions, escalations |
| Registration (chat) | agent_service `start_new_patient_registration`, `handle_registration_confirmation`, `handle_unknown_patient_identification_flow` | Name/DOB/gender collection → `services/patient_service.register_new_patient()` | patients |
| Registration (WhatsApp Flow) | `services/registration_flow_service.py` | Native form, one-time flow tokens, validation, creates the patient | whatsapp_flow_tokens, patients |
| Dependents | agent_service `resolve_or_create_child_patient`; `patient_identification_service.get_dependents_for_parent`, `resolve_dependent_by_input` | Book for son/daughter etc. | patients (guardian_patient_id, relationship_to_contact, is_dependent) |
| Patient switch/selection | agent_service `handle_switch_patient_flow`, `prompt_patient_selection`, `ensure_patient_selected` | Several patients on one number | patients |
| Profile update | agent_service `handle_profile_update_flow` | Edit name/DOB/gender/phone | patients |
| Billing & payments | agent_service `build_billing_response`, `calculate_appointment_balance`, `get_or_create_patient_bill`; `services/appointment_payments.py` | Bill view, balance, Razorpay payment link for new appointments (simulated pay in `PAYMENT_MODE=mock`) | bills, payments, refunds, patient_charges |
| Feedback | agent_service `handle_feedback_workflow` + `agent/feedback_agent.py` | Rating + text/voice feedback, AI sentiment | patient_feedback |
| Knowledge / hospital info | `knowledge/knowledge_service.answer_knowledge_question`, `knowledge_retriever.search` | FAQ / hospital information | knowledge_documents, knowledge_chunks |
| Safety | `agent/safety_service.check_medical_safety` | Emergency guidance | — |
| AG-11 follow-up | `services/ag11_followup_service.py` | Post-discharge recovery check-ins | ag11_* tables |
| AG-06 queue | `services/queue_service.py`, `queue_notification_service.py` | Token/queue WhatsApp updates | queue_sessions, queue_entries, queue_notifications |
| Pre-admission | `preadmission_service.py` | Outbound pre-admission messages and status | pre_admissions, notifications, messages |
| Post-discharge feedback | `services/post_discharge_feedback_scheduler.py` | Triggers feedback requests | — |

### 4.5 Conversation state and history

- `conversations` row per session (`conversation_code` = `WA_<number>_<epoch>`, `whatsapp_number`, `patient_id`, `language`, `current_intent`, `conversation_status`, `last_message_at`). A session expires after 24 h of inactivity.
- **The full state dict is stored as JSON in `messages.metadata` of the latest message.** `get_conversation_state()` reads the newest message whose metadata has `language`. `save_conversation_state()` writes it back. Default shape: `state_manager.get_default_state()`.
- History for the LLM: `llm_intent_router.get_recent_conversation_history(conversation_code, max_turns=6)` reads `messages`.
- In-memory pieces: the aggregator buffer, `_processing_wamids`, `OTP_STORE`, `cache_service`. These are lost on restart and are per process.

### 4.6 Business logic: reusable or tangled?

| Operation | File → function | Verdict |
|---|---|---|
| Slots | `appointment_service.get_available_slots(doctor_id, date_str)` | **Reusable** |
| Doctor availability (one day) | `appointment_service.get_doctor_availability()` | **Reusable** |
| Book | `appointment_service.book_appointment(...)` (wrapped by `tool_registry.tool_book_appointment`, which hard-codes `booking_source="WHATSAPP_TEXT"`) | **Reusable** (core). Booking *conversation* (choosing department/doctor/date/slot, payment, dependent) is **tangled** in `process_agent_message` |
| Cancel | `appointment_service.cancel_appointment()` | **Reusable** |
| Reschedule | `appointment_service.reschedule_appointment()` | **Reusable** (see the shift inconsistency in §5.3) |
| Get appointment / list | `appointment_service.get_appointment()`, `get_patient_appointments()` | **Reusable**. agent_service also has its own `fetch_patient_appointments`, `fetch_appointment_details_by_booking_id` (**tangled**, duplicates) |
| Doctor search by department | `agent_service.get_doctors_by_department()`, `resolve_doctor_details()`, `get_doctor_working_info_and_next_slots()`, `get_verified_doctor_available_dates()` | **Tangled** (inside agent module; plain functions, but they import the 12k-line module) |
| Symptom → department | `intent_router.map_symptom_to_department()` | **Reusable** |
| Patient lookup by phone | `patient_identification_service.identify_patient_by_phone()`, `get_all_patients_by_phone()` | **Reusable** |
| Patient lookup (general) | `agent_service.resolve_patient_info()` | **Tangled** |
| Patient registration | `services/patient_service.register_new_patient()`, `find_identical_registered_patient()` | **Reusable** |
| Dependents | `patient_identification_service.get_dependents_for_parent()` (reusable); `agent_service.resolve_or_create_child_patient()` (**tangled**) | Mixed |
| Payment amounts / refunds | `services/appointment_payments.py`, `services/razorpay_refund_service.py` | **Reusable** |
| Bill creation for an appointment | `agent_service.get_or_create_patient_bill()`, `calculate_appointment_balance()` | **Tangled** |
| Profile update | `agent_service.handle_profile_update_flow()` | **Tangled** |

### 4.7 Languages

ENGLISH, TAMIL, HINDI, TELUGU, MALAYALAM, KANNADA, URDU (enforced by DB CHECK constraints on `conversations.language` / `messages.language`). Detection: language buttons (`btn_lang_*`), `language_override`, `language_service.detect_language_shift()` (explicit "switch to Tamil" etc.), `language_service.detect_language()` (script/keywords), and the LLM router's `language` field. Stored in the state JSON and in `conversations.language`. All UI strings and buttons are in `language_service.py` dictionaries. WhatsApp Flow forms exist per language (`whatsapp_flows/generated/registration_<lang>.json`).

---

## 5. DATABASE

### 5.1 Tables (created in this repo)

Core (`backend/migrations/`):

| Table | Key columns | Relationships | File |
|---|---|---|---|
| roles | id:bigserial, name:varchar unique | — | 001 |
| users | id, role_id:bigint, username:unique, email, password_hash, first_name, last_name, phone, is_active, must_change_password, last_login_at | role_id→roles | 002 (code also uses `staff_name`, `staff_type`, `staff_code`, `department_id`, `patient_id`: **not in any migration**) |
| patients | id, patient_code:unique, first_name, last_name, date_of_birth:date, gender, phone (NOT NULL), whatsapp_number, email, address, city, state, pincode, emergency_contact_*, blood_group, status(ACTIVE/INACTIVE) | 017 adds guardian_patient_id→patients, guardian_phone, relationship_to_contact, is_dependent | 003, 017, 019 (code also uses `preferred_language`, `registration_date`) |
| departments | id, department_code, department_name, description, status | — | 004 |
| doctors | id, doctor_code, user_id, department_id, first/last/display_name, specialization, qualification, experience_years, phone, email, consultation_fee:numeric, status(ACTIVE/INACTIVE/ON_LEAVE) | user_id→users, department_id→departments | 005 |
| doctor_schedules | id, doctor_id, day_of_week(MONDAY…SUNDAY), start_time, end_time, slot_duration_minutes, effective_from, effective_to, status | doctor_id→doctors | 006 |
| appointments | id, booking_id:unique (APTnnnnn), patient_id, doctor_id, department_id, appointment_date, appointment_time, status, booking_source, patient_reason, cancellation_reason, reschedule_reason, cancelled/rescheduled/created_by_user_id, timestamps | →patients, doctors, departments, users; partial unique index (doctor_id, date, time) WHERE status NOT IN (CANCELLED, RESCHEDULED) | 007 |
| pre_admissions | id, pre_admission_code, patient_id, appointment_id, expected_admission_date, admission_type, status, pending/submitted_documents, doctor_id, department_id, expected_checkin_time | →patients, appointments, doctors, departments | 008, 018 |
| conversations | id, conversation_code:unique, patient_id, whatsapp_number (NOT NULL), channel (CHECK = 'WHATSAPP' only), language, current_intent, conversation_status | →patients | 009 |
| messages | id, conversation_id, sender_type, message_type, message_text, language, intent, metadata:jsonb (holds the state) | →conversations | 010 |
| notifications | id, patient_id, appointment_id, notification_type, channel(WHATSAPP/EMAIL), message, status, external_message_id, sent/delivered/failed_at | →patients, appointments | 011, 042 |
| audit_logs | id, user_id, action (enum list), entity_type, entity_id, old_values/new_values:jsonb, reason | →users | 012, 028, 029 |
| knowledge_documents / knowledge_chunks | KB docs and chunks | chunk→document | 013, 014 |
| agent_action_logs | conversation_id, patient_id, action_name (enum), intent, input/output_data jsonb, status | →conversations, patients | 015, 048 |
| escalations | conversation_id, patient_id, escalation_reason, status (OPEN/IN_PROGRESS/RESOLVED), assigned/resolved_by_user_id | →conversations, patients, users | 016 |
| email_logs | email_type, recipient, appointment_id, doctor_id, subject, status | →appointments, doctors | 017 |
| payments / refunds | payment_reference, patient_id, appointment_id, amount, currency(INR), payment_method, payment_status | →patients, appointments | 020, 023_enhance_payments…, 063–066, 068 (Razorpay) |
| patient_reports | report_reference, patient_id, report_type, title, date, doctor_id, department_id, summary, file_reference | →patients, doctors, departments | 021 |
| rag_documents, rag_conversations, rag_messages, rag_query_audit, rag_conversation_context | Hybrid RAG (tsvector + JSONB embeddings) | — | 023–025 |
| patient_feedback | patient_id, conversation_id, whatsapp_message_id, source, rating 1–10, sentiment, categories, severity, status | →patients, conversations, users | 026 |
| queue_sessions / queue_entries / queue_notifications | AG-06 queue (token numbers, positions, statuses) | →doctors, departments, appointments, patients | 027 |
| soap_notes, soap_clinical_actions, soap_clinical_action_events | AG-17 SOAP | — | 027_soap, 030–036 |
| ag11_followup_plans, _tasks, ag11_patient_responses, ag11_callbacks, ag11_clinical_escalations, ag11_communication_consent | AG-11 follow-up | — | 037_ag11 |
| diagnostic_preparation_evidence, lab_specimen_collection_events, lab_critical_rules, lab_critical_evaluation_events, lab_critical_evaluator_state, lab_critical_alerts, _recipients, _lifecycle_events | AG-10 lab | — | 037–041 |
| service_price_master, patient_charges, service_billing_migration_state | Service billing | — | 042–047 |
| whatsapp_flow_tokens | flow_token PK, flow_name, whatsapp_number, conversation_code, language, status, patient_id, expires_at | — | 049 |

Radiology (`backend/db/migrations/`): radiology_orders, radiology_patient_identifiers, radiology_scan_legacy_archive, radiology_clarifications (+ _messages, _reads, _events), radiology_followup_events, radiology_order_studies.

Created from Python at runtime: `db/init_clinical_tables.py` (emergency_triage, consultant_schedules, nursing_tasks, emar_records, ot_surgeries, blood_bank_inventory, mlc_records, death_registry, ward_sbar_handovers, ot_schedules); `db/init_pg_tables.py` (dim_generated_discharge_summaries, dim_revenue_predictions, fact_bed_demand_forecast_7day_detailed); `processed_inbound_wamids` (whatsapp_routes); `agent_configurations`; `billing_transparency_cache`; `claim_appeals`; `radiology_scan`; `dim_admission_inputs`.

**Used by code but never created in this repo** (must already exist in the shared DB): `admissions`, `beds`, `wards`, `rooms`, `bills`, lab/claims/insurance/pharmacy tables and others. Their schemas are NOT FOUND in the repo.

### 5.2 Domain modelling

| Concept | How it is modelled |
|---|---|
| Patients | `patients` (one row per person). `patient_code` (e.g. `MER-PAT-…` style), phone required |
| Dependents / family | **Same `patients` table**: `guardian_patient_id` (self-FK), `guardian_phone`, `relationship_to_contact` (free-text VARCHAR(50), e.g. son/daughter), `is_dependent`. Several patients can share one phone/WhatsApp number |
| Doctors | `doctors`, linked 1:1 to `users` (user_id NOT NULL) and to one department; `consultation_fee`; status includes ON_LEAVE |
| Departments | `departments` (code, name, status) |
| Schedules / availability | `doctor_schedules`: weekly recurring shifts per weekday with `slot_duration_minutes` and an effective date range. Several shifts per day are allowed. Date-specific leave/holiday table: NOT FOUND |
| Appointments | `appointments` + statuses (below). Payment through `payments.appointment_id` |
| Hospitals / tenants / branches | **Single hospital.** No hospital/tenant/branch table or `hospital_id` column (NOT FOUND). Branding text is hard-coded ("Welcome to Hospital", in `agent/language_service.py`) |
| Users / staff | `users` + `roles`; doctors link to users. Patients may also have a `users` row with role `patient` (username = patient_code) |
| Conversations / messages | `conversations` + `messages` (state in `messages.metadata`). Channel CHECK allows only `'WHATSAPP'`, but `state_manager` inserts `'WEB'` for non-`WA_` codes (conflicts unless the live DB constraint was changed) |
| Audit logs | `audit_logs` (staff/appointment changes), `agent_action_logs` (agent tool calls), `rag_query_audit`, SOAP/lab lifecycle event tables |

### 5.3 Slot calculation (today)

`appointment_service.get_available_slots(doctor_id, date_str)`:
1. `validate_doctor()`: the doctor must exist and have status `ACTIVE` (so ON_LEAVE/INACTIVE gives an error).
2. Reads **all** `doctor_schedules` rows for that weekday with `status='ACTIVE'` and `effective_from <= date <= effective_to (or NULL)`.
3. `generate_slots(start, end, slot_duration_minutes)` per shift; de-duplicated `HH:MM` strings.
4. Removes times already used by `appointments` with `status NOT IN ('CANCELLED','RESCHEDULED')`.
5. Rules **NOT FOUND**: per-date leave/holidays, past-time filtering for today (only enforced at booking by `validate_past_datetime`), buffers, max patients per slot. `tool_registry.tool_get_available_slots` adds some timezone handling for "today" (IST, `HOSPITAL_TIMEZONE`).
- Booking re-validates the slot against all shifts and uses `SELECT … FOR UPDATE` + the partial unique index.
- **Inconsistency:** `reschedule_appointment()` uses `get_doctor_schedule_for_date()`, which reads only the **first** shift (`fetchone`), so a valid second-shift slot is rejected on reschedule.

### 5.4 Appointment statuses and transitions

DB CHECK: `BOOKED, CONFIRMED, COMPLETED, CANCELLED, RESCHEDULED, NO_SHOW`.

| Action | Code | Rule |
|---|---|---|
| Book | `book_appointment` | Inserts **CONFIRMED** (BOOKED is never set by the code found) |
| Cancel | `cancel_appointment` | Any status → CANCELLED, except CANCELLED or COMPLETED |
| Reschedule | `reschedule_appointment` | Updates date/time/doctor **in place, status unchanged** (response says "RESCHEDULED"); blocked if CANCELLED/COMPLETED |
| Dashboard PATCH | `dashboard_routes.update_appointment_status` | Sets CONFIRMED/CANCELLED/COMPLETED/NO_SHOW **from any current status** (no transition guard) |
| Queue | `queue_service` | Queue entry statuses WAITING → CALLED/NEXT → IN_CONSULTATION → COMPLETED / CANCELLED / NO_SHOW |

`booking_source` CHECK allows only `WHATSAPP_TEXT, WHATSAPP_VOICE, ADMIN, DOCTOR`. The code accepts more (`WEB_PORTAL`, `WALK_IN`, …), which would fail unless the live constraint differs.

### 5.5 Migrations

- Tool: custom runner `backend/run_migrations.py`. It creates the DB if missing, then runs **every** `migrations/*.sql` in alphabetical order on each run, each in a SAVEPOINT; **errors are printed and skipped**. Then it (re)creates `updated_at` triggers. No applied-version tracking. Duplicate numeric prefixes exist (two `023_`, `027_`, `037_`, `042_`).
- Run: `cd backend && python run_migrations.py` (uses `.env` Postgres vars).
- `backend/db/migrations/*.sql` (radiology): runner NOT FOUND.
- Startup also creates/alters tables (`init_clinical_tables`, `apply_indexes`, several `CREATE TABLE IF NOT EXISTS` inside routers/services).

### 5.6 Seed / sample data

| Script | Seeds |
|---|---|
| `backend/seed_pg_data.py` | roles, users, departments, doctors, doctor_schedules, patients, appointments, pre_admissions, conversations, messages, notifications, audit_logs, agent_action_logs, knowledge, patient_reports |
| `backend/knowledge/seed_knowledge.py` | Hospital knowledge base |
| `backend/scripts/seed_ag04.py`, `seed_ag14_ag15.py`, `seed_all_target_agents.py`, `seed_billing_variance.py`, `seed_fact_bed_demand.py` | Agent demo data |
| `backend/scripts/apply_indexes_and_pool.py` | Indexes (also runs at startup) |
| `backend/scripts/fix_phantom_appointment_payments.py` | Data fix |
| `backend/radiology_ai/scripts/populate_patient_scans.py` | Radiology scans |
| Root `scripts/` | Only `dev.js` (launcher), no seeds |

---

## 6. FRONTEND (existing web UI)

- **Both a staff dashboard and a patient portal** in one SPA. After login, role `patient` → page `portal`, everyone else → `command` (`services/navigation.js` `getPostLoginPage`).
- Pages (by `activePage` id in `App.jsx`, ~100 views). Staff: command centre, dashboard, appointments, doctors, departments, schedules, patients, patient360, pre-admission, admissions, beds/bedboard, ai-desk (AI Patient Desk / WhatsApp conversations), escalations, feedback, queue (`todays-queue`), clinical/soap, lab/criticalvalues, radiology/xray-orders, discharge/discharge-agent, finance/preauth-desk/claims, pharmacy/inventory/procurement, HR/attendance/canteen, RAG/knowledge/trainer, management-copilot, settings, users/roles/permissions. Patient: `portal` / `patient-portal` (`components/PatientPortalView.jsx`), `patient-chat` (`pages/PatientChat.tsx` → `POST /api/agent/chat`, a web simulation of the WhatsApp agent). Additional page components: `pages/admin/*.tsx`, `pages/doctor/*.tsx`, `pages/LoginPage.tsx`.
- **HTTP**: native `fetch` (axios NOT FOUND). Base URL `import.meta.env.VITE_API_BASE_URL ?? ''` (empty = relative, through the Vite proxy `/api` → :8000). Also `VITE_RADIOLOGY_API_URL`, `VITE_OHIF_URL`.
- **Auth header**: `services/authToken.js` `getSessionAuthToken()` reads the token from sessionStorage (`hx_auth`, `hospital_user`, `hc_auth_token`). `services/api.js` adds `Authorization: Bearer <token>`. On 401 it clears the token and dispatches `hc_session_expired`. Some calls fall back to the literal demo token.
- **Reusable pieces**: `services/api.js` (SWR-style cache, 15 s timeout, ~2,300 lines), `services/dashboardApi.ts` (typed dashboard client), `src/agent/types.ts` + `agentApi.ts` (discharge agent types), domain API modules (`radiologyApi.js`, `ragApi.js`, `financialApi.js`, `clarificationApi.js`, `labCriticalAlertsApi.js`…), `context/AuthContext.tsx`, `src/data/*.ts` (mock/static data). `components/MobileSimulatorModal.jsx` / `IOSFrame.jsx` are visual phone mock-ups only.

---

## 7. RADIOLOGY / OTHER MODULES

- `backend/radiology_ai/` + `routers/radiology.py`: chest X-ray AI (DenseNet121 classifier + YOLO11n lung-opacity detector, checkpoints committed in `radiology_ai/models/`), DICOM parsing, **Orthanc** client (`ORTHANC_URL`, `ORTHANC_USERNAME`, `ORTHANC_PASSWORD`), PACS watcher (polls `PACS_POLL_INTERVAL_SECONDS`), worklist, review workflow. Needs torch (not in requirements); skipped if absent.
- `radiology_ohif_demo/`: OHIF v3.10.1 viewer behind nginx on :3000, proxying DICOMweb to an Orthanc server on the host at :8042. Orthanc itself is not defined in any compose file (NOT FOUND).
- `VITE_RADIOLOGY_API_URL` / `RADIOLOGY_SERVICE_URL` point to a standalone service on :8001. The code for that service is NOT FOUND in this repo.
- **Relation to appointments:** independent of booking. Radiology is linked to **patients/admissions** (`radiology_orders`, `radiology_patient_identifiers`). The WhatsApp agent can send a patient their X-ray image/report (`btn_cat_xrays`, `XRAY-<id>`).
- Other modules (independent of patient booking): discharge orchestration, AG-06 queue (uses appointments for check-in), AG-11 follow-up, billing transparency (AG-08), claim denial (AG-20), insurance pre-auth, nursing handover, employee service bot, RAG, AI trainer, lab critical alerts (AG-10), SOAP (AG-17), AG-21 management copilot, finance/revenue, pharmacy/supply, Databricks bronze/gold explorers.

---

## 8. CONFIGURATION

### 8.1 `backend/.env.example` (values for secrets: redacted)

| Group | Variable | Meaning |
|---|---|---|
| Server | PORT | API port (default 8000) |
| | ENVIRONMENT | Environment label |
| | CORS_ORIGINS | Extra allowed CORS origins (comma-separated) |
| Auth | JWT_SECRET_KEY | HS256 signing secret (redacted) |
| Postgres | POSTGRES_HOST, POSTGRES_PORT, POSTGRES_DB, POSTGRES_USER | Connection |
| | POSTGRES_PASSWORD | DB password (redacted) |
| | DATABASE_SSLMODE | SSL mode |
| Databricks | DATABRICKS_SERVER_HOSTNAME, DATABRICKS_HTTP_PATH, DATABRICKS_WORKSPACE_ID, DATABRICKS_CATALOG, DATABRICKS_SCHEMA | Lakehouse connection |
| | DATABRICKS_ACCESS_TOKEN | Token (redacted) |
| LLM | LLM_PROVIDER | gpt6luna / openai / gemini / google / ollama / mock |
| | LLM_MODEL, LLM_API_BASE, LLM_REASONING_EFFORT, LLM_TIMEOUT, SKIP_REMOTE_LLM | Model, endpoint, effort, timeout, disable remote |
| | LLM_API_KEY, GROQ_API_KEY, GEMINI_API_KEY | Keys (redacted) |
| Agent LLMs | DISCHARGE_LLM_MODEL, NURSING_AGENT_MODEL, BILLING_AGENT_MODEL | Per-agent models |
| | NURSING_AGENT_GROQ_API_KEY, BILLING_AGENT_GROQ_API_KEY | Keys (redacted) |
| WhatsApp | META_WHATSAPP_PHONE_NUMBER_ID, META_WHATSAPP_BUSINESS_ACCOUNT_ID, META_GRAPH_API_VERSION | Meta Cloud API ids/version |
| | META_WHATSAPP_ACCESS_TOKEN, META_WHATSAPP_VERIFY_TOKEN, META_APP_SECRET | Secrets (redacted) |
| Registration | REGISTRATION_MODE (flow/chat), WHATSAPP_FLOW_MODE, WHATSAPP_FLOW_TOKEN_TTL_MINUTES, WHATSAPP_FLOW_ID_REGISTRATION_{EN,TA,HI,TE,ML,KN,UR} | WhatsApp Flow form registration |
| SMTP | SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_FROM_EMAIL, SMTP_FROM_NAME | Email sending |
| | SMTP_PASSWORD | Secret (redacted) |
| Radiology | ORTHANC_URL, RADIOLOGY_SERVICE_URL | PACS / radiology service URLs |

**Read by code but missing from `.env.example`:** RAG_DEV_MODE (auth fallback, default on), ALLOW_TEMPORARY_CLOUDFLARE_LOGIN, WHATSAPP_SIMULATION_MODE, WHATSAPP_API_URL, WHATSAPP_REGISTRATION_FLOW_ID, WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_VERIFY_TOKEN (legacy aliases), WELCOME_IMAGE_URL, PUBLIC_WELCOME_IMAGE_URL, VOICE_STT_TIMEOUT_SECONDS, OPENAI_API_KEY, GOOGLE_API_KEY, GOOGLE_AI_API_KEY, SOAP_LLM_MODEL, AG21_INTENT_MODEL, RAG_EMBEDDING_PROVIDER/MODEL/API_URL/API_KEY, ORTHANC_USERNAME, ORTHANC_PASSWORD, PACS_POLL_INTERVAL_SECONDS, HOSPITAL_TIMEZONE, DB_POOL_MIN, DB_POOL_MAX, DATABASE_HOST/PORT/NAME/USER/PASSWORD (overrides), PGSSLMODE, REQUESTS_CA_BUNDLE, AG06_MONITOR_INTERVAL, AG06_DELAY_THRESHOLD_MINUTES, AG10_CRITICAL_POLL_INTERVAL_SECONDS, AG10_CRITICAL_RECONCILE_INTERVAL_SECONDS, AG10_CRITICAL_BATCH_SIZE, AG13_SIMILARITY_THRESHOLD, AG13_RETRIEVAL_TOP_K, AG13_MAX_UPLOAD_BYTES, AG17_LAB_DEMO_RESULTS_ENABLED.

### 8.2 `frontend/.env.example`

| Variable | Meaning |
|---|---|
| VITE_API_BASE_URL | Backend base URL (empty = Vite proxy) |
| VITE_RADIOLOGY_API_URL | Standalone radiology API (:8001) |
| VITE_OHIF_URL | OHIF viewer gateway (:3000) |

### 8.3 External services

| Service | Needed for |
|---|---|
| PostgreSQL (external, shared) | Everything |
| Meta WhatsApp Cloud API | Patient channel (mock mode available) |
| LLM: OpenAI-compatible ("GPT-6 Luna") / Gemini / Groq | Intent routing, agents (mock/rule fallback available) |
| Groq Whisper / Gemini | Voice transcription |
| SMTP (SendGrid in the example) | Doctor OTP, appointment emails, welcome emails |
| Databricks SQL (optional) | Bronze/gold analytics |
| Orthanc + OHIF (optional) | Radiology |
| SMS provider | NOT FOUND |
| Push (FCM/APNs/Expo) | NOT FOUND |
| Object storage (S3 etc.) | NOT FOUND (files on local disk `backend/scratch`, `static`) |
| Payment gateway | **Razorpay, Test Mode only** (updated 2026-12-31, branch `mobile`). Payment links for new WhatsApp appointments, signed webhook with duplicate protection, booking after payment, refunds through the refund API, automatic refund when the slot is gone. Bills and reschedule balances are not paid online yet. `PAYMENT_MODE=mock` keeps the simulated flow and is refused in production. See `docs/PAYMENTS.md` |

---

## 9. NOTIFICATIONS

| Kind | Where | Notes |
|---|---|---|
| Appointment confirm/cancel/reschedule (WhatsApp) | `appointment_service.book_appointment / cancel_appointment / reschedule_appointment` insert into `notifications` with status `PENDING`, channel `WHATSAPP` | **A dispatcher that sends these PENDING rows: NOT FOUND.** The WhatsApp agent replies in-conversation instead |
| Appointment emails | `utils/email_service.send_appointment_notification_email()` (doctor), `send_patient_appointment_confirmation_email()` (patient), called from `book_appointment` | SMTP, logged to `email_logs` |
| Doctor welcome / OTP email | `email_service.send_welcome_email()`, `send_otp_email()` | — |
| WhatsApp templates | `whatsapp_client.send_template_message()` / `send_welcome_message()` (template `hospital_patient_welcome`); used by `POST /api/dashboard/patients/add-whatsapp` | Other templates: NOT FOUND |
| Queue updates (AG-06) | `services/queue_notification_service.py` (`process_token_assigned`, `process_position_update`, `process_you_are_next`, `process_proceed_to_room`, `process_consultation_started`, `process_queue_paused/resumed/cancelled`), idempotent through `queue_notifications` | WhatsApp, multilingual |
| Queue monitor | `services/queue_scheduler.start_queue_scheduler()` (asyncio loop, `AG06_MONITOR_INTERVAL`) | — |
| Pre-admission | `preadmission_service.py` + `POST /api/dashboard/pre-admissions/{id}/notify` | WhatsApp |
| Post-discharge feedback | `services/post_discharge_feedback_scheduler.start_post_discharge_feedback_scheduler()` (every 900 s) | WhatsApp |
| AG-11 follow-up | `services/ag11_followup_scheduler.start_ag11_followup_scheduler()` (every 60 s) → `ag11_followup_service` | WhatsApp check-ins |
| Lab critical alerts | `workers/lab_critical_evaluation_worker.py` (separate process), `services/lab_critical_alert_service.py` | Staff alerts |
| Staff notification centre | `GET/POST /api/v1/admin/notifications*` (`routers/admin_system.py`) | Read/mark-read |
| Patient portal | `GET /api/v1/patient/notifications` | Read only |
| Appointment reminders | `APPOINTMENT_REMINDER` type exists in the DB enum and seed data; **scheduler/sender NOT FOUND** | — |
| SMS | NOT FOUND | — |
| Push notifications | NOT FOUND | — |
| Cron / external scheduler | NOT FOUND (in-process asyncio loops only, one copy per uvicorn process) | — |

---

## 10. TESTS AND QUALITY

| Item | Finding |
|---|---|
| Framework | pytest (not listed in requirements.txt) |
| Location | `backend/tests/`: `test_appointment_payments.py` (13), `test_booking_feedback_routing.py` (10), `test_reason_for_visit.py` (9), `test_registration_flow.py` (30), `test_whatsapp_voice.py` (11). **73 test functions** |
| How to run | `cd backend && python -m pytest tests -q` (per the test docstring; DB is replaced with in-memory fakes) |
| Coverage | Low. Covers payment maths, reason-for-visit cleaning, registration Flow, voice path, some routing. **No tests** for `appointment_service` (slots/book/cancel/reschedule), auth, dashboard routes, the intent router, or the frontend. Coverage tooling: NOT FOUND |
| Backend lint/format | NOT FOUND (no ruff/flake8/black/mypy config) |
| Frontend lint | `oxlint` (`frontend/.oxlintrc.json`: react/rules-of-hooks error, only-export-components warn); `npm run lint` |
| Frontend tests / Prettier / tsconfig | NOT FOUND |
| CI | NOT FOUND |

---

## 11. HOW TO RUN LOCALLY (Windows, from the files)

Prerequisites: Python 3.11, Node 20+, and a reachable PostgreSQL. The repo contains no DB container, so install Postgres locally or point to the shared one.

```bat
:: 1. Backend env
cd backend
copy .env.example .env
:: edit .env: POSTGRES_*, JWT_SECRET_KEY, LLM_PROVIDER=mock (offline), WhatsApp vars (or WHATSAPP_SIMULATION_MODE=true)

:: 2. Python deps
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
:: optional for tests: pip install pytest

:: 3. Database (creates DB if missing, applies migrations/*.sql)
python run_migrations.py
:: optional demo data
python seed_pg_data.py
python knowledge\seed_knowledge.py

:: 4. Start everything (from repo root)
cd ..
start.bat
:: or: npm run dev   (root package.json -> scripts/dev.js)
:: or separately: start_backend.bat  and  start_frontend.bat
```

Frontend alone: `cd frontend && npm install && npm run dev`. Docker alternative: `docker compose up --build` (root), or `docker compose -f docker-compose.dev.yml up`.

| URL | What |
|---|---|
| http://localhost:5173 | Web UI (Vite; proxies `/api` to :8000) |
| http://127.0.0.1:8000 | API root |
| http://127.0.0.1:8000/docs | **Swagger UI** (FastAPI default; `/redoc` also default) |
| http://127.0.0.1:8000/health, `/api/v1/health` | Health checks |
| http://127.0.0.1:8000/api/whatsapp/webhook | Meta webhook (needs a public tunnel; Vite allows `.trycloudflare.com`) |
| http://localhost:3000 | OHIF viewer (`cd radiology_ohif_demo && docker compose up`; needs Orthanc on :8042) |

Stop: `stop.bat` (kills whatever listens on 8000/5173).

---

## 12. GAPS FOR A MOBILE APP

### 12.1 Reusable as-is

- `appointment_service.py`: `get_available_slots`, `get_doctor_availability`, `book_appointment`, `cancel_appointment`, `reschedule_appointment`, `get_appointment`, `get_patient_appointments`, plus its error classes → JSON 400/404 handlers.
- `services/patient_service.register_new_patient()`, `find_identical_registered_patient()`.
- `agent/patient_identification_service.py`: `identify_patient_by_phone`, `get_all_patients_by_phone`, `get_dependents_for_parent`.
- `intent_router.map_symptom_to_department()`; `services/appointment_payments.py`.
- Patient portal read APIs `/api/v1/patient/*` (me, appointments, bills, lab-results, prescriptions, discharge-summaries, notifications, vitals, insurance). They are JWT-protected and work for the app as they are.
- JWT helpers `encode_token` / `decode_token` / `require_patient_auth` (patient_id is already in the token).
- `/api/agent/chat` contract (message, button_id, language → response, interactive_buttons, intent) is close to an app chat channel.
- Translations/buttons in `language_service.py` (7 languages).
- `utils/phone_utils.py` (E.164 normalisation).

### 12.2 Needs refactoring into shared services

| Current (tangled) | Suggested target |
|---|---|
| `agent_service.get_doctors_by_department`, `resolve_doctor_details`, `get_doctor_working_info_and_next_slots`, `get_verified_doctor_available_dates` | `services/doctor_service.py` (list/search doctors, next available dates) |
| `agent_service.resolve_or_create_child_patient` + dependent parts of `handle_unknown_patient_identification_flow` | `services/dependent_service.py` (list/add/update dependents) |
| `agent_service.handle_profile_update_flow` (DB updates) | `patient_service.update_patient_profile()` |
| `agent_service.get_or_create_patient_bill`, `calculate_appointment_balance`, `is_appointment_already_paid`, `build_billing_response` (data part) | `services/billing_service.py` |
| `agent_service.fetch_patient_appointments`, `fetch_appointment_details_by_booking_id` (duplicates `appointment_service`) | Use `appointment_service` only |
| `appointment_service.reschedule_appointment` single-shift lookup | Reuse the multi-shift check from `book_appointment` |
| `tool_registry.tool_book_appointment` hard-coded `booking_source="WHATSAPP_TEXT"` | Pass the channel through (`MOBILE_APP`) and extend the DB CHECK |
| `process_agent_message` (12k lines, WhatsApp-shaped output) | Split channel-neutral orchestration from WhatsApp rendering |

### 12.3 Missing items for the target features

| Feature | Status |
|---|---|
| Phone + OTP login with JWT | **Missing.** OTP exists only for doctor password reset (email, in-memory, non-crypto RNG). Needed: an OTP table (hashed code, expiry, attempts, rate limit), an SMS or WhatsApp-template sender, `POST /auth/otp/request` + `/verify` that issue a patient JWT, refresh tokens, and a way to pick among several patients on one phone |
| Dependents API | **Missing.** The data model exists (`guardian_patient_id`, `relationship_to_contact` free text, `is_dependent`). No REST endpoints to list/add/edit dependents, and no controlled relationship vocabulary |
| Doctor / slot API | **Partial.** `GET /api/doctors/{id}/slots` and `/availability` exist with **no auth**. List of departments/doctors for patients: only staff `/api/dashboard/doctors` (role-gated) and `/api/v1/bronze/doctors` (Databricks/bronze). Needed: public or patient `GET /departments`, `GET /doctors?department=`, `GET /doctors/{id}/available-dates` |
| Appointment book/cancel/reschedule API | **Partial.** `/api/appointments*` exist, but with **no auth and client-supplied `patient_id`**. Needed: patient-scoped endpoints that take the patient from the JWT and check dependent ownership; payment step; idempotency key |
| App chat via Intent Router | **Partial.** `/api/agent/chat` calls the same `process_agent_message`, but it has no auth; the conversation is not bound to the JWT patient; `conversations.channel` CHECK allows only WHATSAPP and `whatsapp_number` is NOT NULL; the agent derives the phone from `WA_<number>` codes; responses are WhatsApp-specific (button ids, 20-char titles, list types, file paths for media) |
| Device token / push registration | **Missing** (no table, endpoint or FCM/APNs/Expo code) |
| Hospital branding/config endpoint | **Missing.** `/api/v1/config` returns DB host info only. Hospital name/logo/address/contacts are hard-coded strings or knowledge-base content; single-hospital |
| Reminder scheduler | **Missing** (APPOINTMENT_REMINDER is never sent; PENDING notification rows are never dispatched) |

### 12.4 Risks noticed

**Security**
- `get_current_user` returns a synthetic **ADMIN** user when there is no token because `RAG_DEV_MODE` defaults to on. Hard-coded demo bearer tokens are accepted (redacted).
- `login()` accepts hard-coded fallback passwords for any account and resets that account's password hash (redacted).
- Default JWT secret and default webhook verify token are hard-coded in code (redacted).
- Many write endpoints have **no auth at all**: `/api/appointments*`, `/api/v1/patients-mgmt/*` (incl. DELETE), `/api/v1/clinical-ops/*`, `/api/v1/admin/*`, `/api/v1/discharge-agent/*` (incl. clear-bill), `/api/v1/bronze/beds/update-status`, `/api/agent/chat`, `/api/auth/users` (lists all users), `/api/auth/profile?username=` (any profile).
- WhatsApp webhook **continues after an HMAC signature mismatch**.
- Global 500 handler returns internal exception text.
- OTP printed to the console; `random` used for OTPs; no rate limiting anywhere.
- `backend/Patient_id.xlsx` is committed to git (contents not inspected; may contain patient data). `backend/.env` exists locally but is git-ignored.

**Data / logic**
- `validate_patient()` **auto-creates a stub patient** (fake DOB/phone) when a `patient_id` is not found, so a typo in an API call creates a patient.
- Reschedule checks only the first shift of the day.
- No transition guard on the dashboard status PATCH; `BOOKED` and `RESCHEDULED` statuses are effectively unused.
- No per-date leave/holiday model.
- Past slots for "today" are not filtered in `get_available_slots`.
- `booking_id` is `APT` + 5 random digits (collision-prone at scale).
- Timezone: `datetime.now()` (server local) is used for past checks, while the agent uses IST helpers.

**Schema drift**
- Code relies on columns and tables that no migration in this repo creates (`users.staff_name`, `staff_type`, `department_id`, `patient_id`; `patients.preferred_language`, `registration_date`; `admissions`, `beds`, `wards`, `bills`, …).
- The code uses values outside the migration CHECK constraints (`conversations.channel='WEB'`, extra `booking_source` values).
- The migration runner swallows errors and has no version tracking. The live DB may differ from the repo.

**WhatsApp-specific assumptions**
- Session code format `WA_<phone>_<epoch>` is parsed for the phone (`state_manager`, `agent_service` multi-patient gate).
- State is stored in `messages.metadata`; the conversation is keyed by WhatsApp number.
- Reply payloads carry Meta interactive limits (button/list types, 20-char titles) and local file paths for media.
- `booking_source` is fixed to `WHATSAPP_TEXT`; the welcome banner is a local file.
- The 24-hour session window is modelled on WhatsApp.

**Single-hospital assumptions**
- No tenant/branch keys anywhere; one Meta phone number id; hard-coded "Welcome to Hospital" text and patient-code prefixes; staff contact text in `language_service.TALK_TO_STAFF_CONTACTS`.

**Operational**
- In-memory state (OTP store, debounce aggregator, processing-wamid set, cache) and in-process schedulers break with several uvicorn workers or several instances.
- Routers that fail to import are silently skipped at startup.
- `agent_service.py` is 12,441 lines and `dashboard_routes.py` is 5,122 lines; changes are high-risk without tests.

**Tests**
- No tests for booking, slots, auth or routing; no backend linter; no CI.

---

## Appendix A — Complete endpoint list

Auth column: `no` = no auth dependency found; `get_current_user` = Bearer JWT, **but falls back to a dev ADMIN user while `RAG_DEV_MODE` is on (default)**; `require_*`/other names = named guard dependency; `inline-check` = checked inside the handler (WhatsApp: verify token / HMAC; `/api/auth/profile`: optional Bearer). The full path includes the router prefix. Purpose is the handler docstring's first line, or the function name.

### `backend/agent/router.py` (7)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/agent/discharge/batch-generate` | no | ONE-CLICK FULLY AUTOMATED WORKFLOW |
| GET | `/api/v1/agent/discharge/batch-status` | no | Dynamically scans all admissions, evaluates the 3 validation pillars using LLM vital evaluation, |
| GET | `/api/v1/agent/discharge/candidates` | no | Dynamically returns currently admitted patients who need a discharge summary drafted. |
| POST | `/api/v1/agent/discharge/extract` | no | Step 1: Dynamically queries PostgreSQL for patient admission, vitals, billing, and diagnosis. |
| POST | `/api/v1/agent/discharge/generate` | no | Step 3: Synthesizes extracted encounter data and clinical protocols into structured summary draft. |
| POST | `/api/v1/agent/discharge/sign-off` | no | Step 4: Records doctor sign-off, commits to PostgreSQL, marks patient Discharged, and releases th... |
| POST | `/api/v1/agent/discharge/validate-gates` | no | Step 2: Evaluates hemodynamic stability, diagnostics completion, and financial clearance. |

### `backend/api/agent_routes.py` (8)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/agent/chat` | no | agent chat endpoint |
| GET | `/api/agent/config` | no | list agent configs |
| GET | `/api/agent/config/{agent_id}` | no | get agent config |
| PUT | `/api/agent/config/{agent_id}` | get_current_user | save agent config |
| POST | `/api/agent/config/{agent_id}/playground` | get_current_user | run agent playground |
| POST | `/api/agent/config/{agent_id}/publish` | get_current_user | publish agent version |
| POST | `/api/agent/voice/process` | no | voice process endpoint |
| POST | `/api/knowledge/search` | no | Search the Hospital knowledge base. |

### `backend/api/auth_routes.py` (8)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/auth/forgot-password/request-otp` | no | Generate & dispatch 6-digit OTP to Doctor's registered phone / email for password recovery. |
| POST | `/api/auth/forgot-password/reset-password` | no | Verify OTP and update password for Doctor account. |
| POST | `/api/auth/login` | no | Authenticate username/password and return standard signed JWT token. |
| POST | `/api/auth/logout` | no | Logout endpoint. Clears token on client side. |
| GET | `/api/auth/profile` | inline-check | Returns canonical authenticated user or doctor profile details from database. |
| GET | `/api/auth/radiology-access` | require_radiologist | radiology access |
| POST | `/api/auth/select-account` | no | Password-free account selection for local or explicitly enabled test access. |
| GET | `/api/auth/users` | no | Returns dynamic users and roles fetched directly from PostgreSQL database 'users' table. |

### `backend/api/dashboard_routes.py` (44)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/dashboard/admissions/{admission_id}/allocate-bed` | get_current_user | Direct bed allocation endpoint for any active admission. |
| GET | `/api/dashboard/analytics/date-wise` | get_current_user | Returns complete date-wise analytics |
| GET | `/api/dashboard/appointments` | get_current_user | Returns a paginated list of appointments with patient, doctor, and department details. |
| PATCH | `/api/dashboard/appointments/{booking_id}/status` | get_current_user | Update appointment status (CONFIRMED, CANCELLED, COMPLETED, NO_SHOW). |
| GET | `/api/dashboard/beds/available` | get_current_user | Returns available beds grouped hierarchically by ward and room. |
| GET | `/api/dashboard/charts/appointment-trend` | get_current_user | Returns daily appointment counts for the past N days for trend charts. |
| GET | `/api/dashboard/charts/department-appointments` | get_current_user | Returns today's appointment counts per department. |
| GET | `/api/dashboard/charts/intent-breakdown` | get_current_user | Returns intent distribution from conversation messages for the past N days. |
| GET | `/api/dashboard/charts/patient-registration-trend` | get_current_user | Returns monthly patient registration counts. |
| GET | `/api/dashboard/conversations` | get_current_user | Returns paginated conversation list with patient and intent info. |
| GET | `/api/dashboard/conversations/{conv_id}/messages` | get_current_user | Returns all messages for a specific conversation. |
| GET | `/api/dashboard/daily-view` | get_current_user | Returns daily operational appointments and doctor schedule/slot utilization breakdown. |
| GET | `/api/dashboard/departments` | get_current_user,require_doctor_or_admin | Returns all departments with doctor count and appointment stats. |
| GET | `/api/dashboard/doctors` | get_current_user,require_doctor_or_admin | Returns all doctors with appointment count and schedule availability. |
| POST | `/api/dashboard/doctors` | get_current_user,require_admin | Create a new doctor. Admin only. |
| PUT | `/api/dashboard/doctors/me/profile` | get_current_user | Doctor self-editing endpoint. Allows doctor to edit their own personal details, username, and pas... |
| PUT | `/api/dashboard/doctors/{doctor_id}` | get_current_user,require_admin | Admin edit Doctor details, department, fees, as well as Username and Password. |
| PATCH | `/api/dashboard/doctors/{doctor_id}/status` | get_current_user,require_admin | Activate, deactivate, or mark doctor as on-leave. |
| GET | `/api/dashboard/escalations` | get_current_user | Returns paginated escalation list. |
| PATCH | `/api/dashboard/escalations/{escalation_id}` | get_current_user | Update escalation status: OPEN → IN_PROGRESS → RESOLVED. |
| GET | `/api/dashboard/patients` | get_current_user | Returns a paginated list of patients. |
| POST | `/api/dashboard/patients` | get_current_user | Registers a new patient dynamically into PostgreSQL 'patients' table, |
| POST | `/api/dashboard/patients/add-whatsapp` | get_current_user | Admin action to initiate WhatsApp Patient Desk conversation for a patient phone number. |
| GET | `/api/dashboard/patients/meta` | get_current_user | Provides dynamic departments, doctors, wards, available beds, and insurers for patient registration. |
| GET | `/api/dashboard/patients/next-id` | get_current_user | Dynamically generates the next available patient ID and registration UHID code. |
| POST | `/api/dashboard/patients/register` | get_current_user | Registers a new patient dynamically into PostgreSQL 'patients' table, |
| GET | `/api/dashboard/patients/{patient_id}` | get_current_user | Returns full patient details including appointment history. |
| PATCH | `/api/dashboard/patients/{patient_id}` | get_current_user | Update patient details. Admin can update any patient. |
| GET | `/api/dashboard/patients/{patient_id}/pre-admissions` | get_current_user | Returns pre-admissions for a specific patient scoped to doctor if Doctor role. |
| GET | `/api/dashboard/pre-admissions` | get_current_user | Returns pre-admissions with optional filters. |
| POST | `/api/dashboard/pre-admissions` | get_current_user | Registers a new pre-admission record. |
| GET | `/api/dashboard/pre-admissions/{id}` | get_current_user | Returns single pre-admission details with strict doctor ownership check. |
| POST | `/api/dashboard/pre-admissions/{id}/allocate-bed` | get_current_user | Allocates a bed for a pre-admission |
| POST | `/api/dashboard/pre-admissions/{id}/confirm-and-admit` | get_current_user | Explicitly confirms a pre-admission and authoritatively creates or links the inpatient admission. |
| GET | `/api/dashboard/pre-admissions/{id}/conversation` | get_current_user | Fetches patient WhatsApp conversation history for pre-admission follow-up view with strict owners... |
| POST | `/api/dashboard/pre-admissions/{id}/notify` | get_current_user | Triggers outbound WhatsApp pre-admission notification for a record with strict doctor ownership c... |
| PATCH | `/api/dashboard/pre-admissions/{id}/status` | get_current_user | Updates status or document status of a pre-admission record with strict ownership check. |
| GET | `/api/dashboard/role-kpis` | get_current_user | Returns dynamic, user-specific KPI counts for the dashboard. |
| GET | `/api/dashboard/schedules` | get_current_user | Get doctor working schedules. Filterable by doctor_id, search, department, day_of_week. |
| POST | `/api/dashboard/schedules` | get_current_user,require_admin | Configure a new working schedule slot for a Doctor. Admin only. |
| DELETE | `/api/dashboard/schedules/{schedule_id}` | get_current_user,require_admin | Delete a doctor schedule entry. Admin only. |
| PUT | `/api/dashboard/schedules/{schedule_id}` | get_current_user,require_admin | Update an existing doctor schedule entry (working day, start/end time, slot duration, status). Ad... |
| PATCH | `/api/dashboard/schedules/{schedule_id}/status` | get_current_user,require_admin | Update status of a schedule slot (e.g. ACTIVE vs ON_LEAVE). Admin only. |
| GET | `/api/dashboard/summary` | get_current_user | Returns KPI counts for the Admin/Doctor Dashboard. |

### `backend/api/feedback_routes.py` (4)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/feedback` | get_current_user | Returns paginated list of feedback records with patient details and AI analysis. |
| GET | `/api/feedback/summary` | get_current_user | Returns live KPI counts: total feedback, positive, negative, neutral, mixed, |
| GET | `/api/feedback/{feedback_id}` | get_current_user | Returns complete details of a single feedback record. |
| PATCH/POST/PUT | `/api/feedback/{feedback_id}/status` | get_current_user | Updates status ('OPEN', 'IN_PROGRESS', 'RESOLVED', 'CLOSED') and resolution notes. |

### `backend/api/whatsapp_routes.py` (2)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/whatsapp/webhook` | inline-check | Handle Meta webhook verification challenge. |
| POST | `/api/whatsapp/webhook` | inline-check | Receive incoming WhatsApp messages (text, voice, delivery logs). |

### `backend/main.py` (8)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/` | no | read root |
| GET | `/api/v1/config` | no | get config |
| GET | `/api/v1/gold/summary` | no | get gold summary |
| GET | `/api/v1/gold/tables` | no | list gold tables |
| GET | `/api/v1/gold/tables/{table_name}/data` | no | query table data |
| GET | `/api/v1/gold/tables/{table_name}/schema` | no | get table schema |
| GET | `/api/v1/health` | no | health check |
| GET | `/health` | no | health alias |

### `backend/routers/admin_system.py` (21)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/admin/attendance` | no | get attendance |
| GET | `/api/v1/admin/canteen` | no | get canteen operations |
| GET | `/api/v1/admin/credentials` | no | get credentials |
| GET | `/api/v1/admin/departments` | no | get departments |
| GET | `/api/v1/admin/employees` | no | get employees |
| GET | `/api/v1/admin/facilities` | no | get facilities |
| GET | `/api/v1/admin/hr-dashboard` | no | get hr dashboard |
| GET | `/api/v1/admin/identity` | no | get identity |
| GET | `/api/v1/admin/insurers` | no | get insurers |
| GET | `/api/v1/admin/integration-arch` | no | get integration architecture |
| GET | `/api/v1/admin/notifications` | no | Live Hospital Notification Centre API |
| GET | `/api/v1/admin/notifications/count` | no | get notification counts |
| POST | `/api/v1/admin/notifications/mark-all-read` | no | mark all notifications read |
| POST | `/api/v1/admin/notifications/{notif_id}/read` | no | mark notification read |
| POST | `/api/v1/admin/notifications/{notif_id}/read` | no | mark single notification read |
| GET | `/api/v1/admin/payment-methods` | no | get payment methods |
| GET | `/api/v1/admin/permissions` | no | get permissions |
| GET | `/api/v1/admin/roles` | no | get roles |
| GET | `/api/v1/admin/services` | no | get services |
| GET | `/api/v1/admin/staff` | no | get staff roster |
| GET | `/api/v1/admin/users` | no | get users |

### `backend/routers/ag11_followup_routes.py` (9)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/ag11-followup/callbacks` | no | Returns Callbacks Queue for Screen D. |
| POST | `/api/ag11-followup/callbacks/{callback_id}/complete` | no | Staff documents completion of callback request. |
| GET | `/api/ag11-followup/escalations` | no | Returns Clinical Escalations Queue for Screen D. |
| POST | `/api/ag11-followup/escalations/{escalation_id}/resolve` | no | Staff resolves a clinical escalation with disposition notes. |
| GET | `/api/ag11-followup/overview-metrics` | no | Returns dynamically calculated metrics for Screen A Follow-up Overview. |
| GET | `/api/ag11-followup/patient/{patient_id}/detail` | no | Returns full AG-11 detail for a patient: Plan, Tasks, Responses, Escalations, Callbacks, WhatsApp... |
| GET | `/api/ag11-followup/queue` | no | Returns paginated patient follow-up queue for Screen B. |
| POST | `/api/ag11-followup/simulate-discharge` | no | Test Simulator Endpoint: Creates a test patient & discharge, creates AG-11 plan + Day 3/7/14 tasks, |
| POST | `/api/ag11-followup/trigger-scan` | no | Manual API trigger to run AG-11 scan & task process cycle immediately. |

### `backend/routers/ag21_management.py` (3)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/ag21/bottlenecks` | require_management | Return currently pending, source-evidenced work items. |
| POST | `/api/v1/ag21/query` | require_management | Answer management questions from verified AG-21 summary and bottleneck data only. |
| GET | `/api/v1/ag21/summary` | require_management | Return source-isolated, read-only AG-21 executive metrics. |

### `backend/routers/ai_trainer.py` (9)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/ai-trainer/audit` | require_protocol_admin | audit |
| GET | `/api/ai-trainer/documents` | require_staff | documents |
| POST | `/api/ai-trainer/documents` | require_protocol_admin | upload document |
| GET | `/api/ai-trainer/documents/{document_id}` | require_staff | document |
| PATCH | `/api/ai-trainer/documents/{document_id}` | require_protocol_admin | update document |
| POST | `/api/ai-trainer/documents/{document_id}/reindex` | require_protocol_admin | reindex document |
| GET | `/api/ai-trainer/health` | require_staff | health |
| POST | `/api/ai-trainer/query` | require_staff | query |
| GET | `/api/ai-trainer/search` | require_staff | search |

### `backend/routers/appointments_proto.py` (7)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/appointments` | no | api book appointment |
| GET | `/api/appointments/{booking_id}` | no | api get appointment |
| POST | `/api/appointments/{booking_id}/cancel` | no | api cancel appointment |
| POST | `/api/appointments/{booking_id}/reschedule` | no | api reschedule appointment |
| GET | `/api/doctors/{doctor_id}/availability` | no | api get doctor availability |
| GET | `/api/doctors/{doctor_id}/slots` | no | api get available slots |
| GET | `/api/patients/{patient_id}/appointments` | no | api get patient appointments |

### `backend/routers/billing_transparency_agent.py` (9)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/billing-transparency/approve-print` | no | Authorizes the plain-language note to appear on the official patient invoice / PDF. |
| GET | `/api/v1/billing-transparency/breakdown/{patient_identifier}` | no | Executes Groq LLM (openai/gpt-oss-120b) synthesis to convert technical line items & OT notes |
| GET | `/api/v1/billing-transparency/cases` | no | Lists inpatient billing files with real-time variance calculation against initial estimate. |
| POST | `/api/v1/billing-transparency/generate-breakdown` | no | Triggers real-time LLM inference for custom patient / model selection. |
| GET | `/api/v1/billing-transparency/necessity/{patient_identifier}` | no | Returns verified clinical audit trail and doctor justifications for contested line items. |
| GET | `/api/v1/billing-transparency/patient/{patient_identifier}/summary` | no | Returns complete master bill, itemized lines, insurance claims, payments, |
| POST | `/api/v1/billing-transparency/query` | no | Answers specific patient billing questions dynamically based on actual database records |
| GET | `/api/v1/billing-transparency/stats` | no | Returns real-time cashier desk metrics, total invoiced, estimates, and variance flags. |
| GET | `/api/v1/billing-transparency/status` | no | Returns AG-08 prototype specification, architecture, tools, knowledge bases, and performance benc... |

### `backend/routers/bronze.py` (18)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/bronze/beds` | no | Query PostgreSQL 'beds' table with live active admissions, occupancy status, and pagination. |
| GET | `/api/v1/bronze/beds/summary` | no | Computes live summary stats for beds directly from PostgreSQL. |
| POST | `/api/v1/bronze/beds/update-status` | no | Updates occupancy status for specified bed_id or patient_id in PostgreSQL. |
| PUT | `/api/v1/bronze/beds/update-status` | no | Updates occupancy status for specified bed_id or patient_id in PostgreSQL. |
| GET | `/api/v1/bronze/beds/{bed_id}` | no | Retrieve a single bed record by bed_id or bed_number. |
| GET | `/api/v1/bronze/doctors` | no | Query 'health_care.bronze.doctors' table with optional filters and pagination. |
| GET | `/api/v1/bronze/doctors/summary` | no | Computes summary stats for Bronze doctors including specialty breakdown and experience averages. |
| GET | `/api/v1/bronze/doctors/{doctor_id}` | no | Retrieve a single doctor record by doctor_id, npi_number, or full_name. |
| GET | `/api/v1/bronze/patients` | no | Query 'health_care.bronze.patients' table with optional filters and pagination. |
| GET | `/api/v1/bronze/patients/summary` | no | Computes summary stats for Bronze patients including gender, insurance, and age metrics. |
| GET | `/api/v1/bronze/patients/{patient_id}` | no | Retrieve a single patient record by patient_id or patient_number. |
| GET | `/api/v1/bronze/rooms` | no | Query 'health_care.bronze.rooms' table with optional filters and pagination. |
| GET | `/api/v1/bronze/rooms/{room_id}` | no | Retrieve a single room record by room_id or room_number. |
| GET | `/api/v1/bronze/summary` | no | Computes high-level counts and status across Bronze tables (beds, doctors, patients). |
| GET | `/api/v1/bronze/table/{table_name}` | no | Dynamic pagination and retrieval for Bronze tables. |
| GET | `/api/v1/bronze/tables` | no | Returns catalog, schema (bronze), table metadata, and definitions for Bronze tables. |
| GET | `/api/v1/bronze/wards` | no | Query 'health_care.bronze.wards' table with optional filters and pagination. |
| GET | `/api/v1/bronze/wards/{ward_id}` | no | Retrieve a single ward record by ward_id or ward_name. |

### `backend/routers/claim_denial_agent.py` (7)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/claim-denials/appeal/{claim_identifier}` | no | Fetches or generates the complete AG-20 Appeal Dossier with retrieved clinical EMR proof and appe... |
| GET | `/api/v1/claim-denials/cases` | no | Lists active claims having deductions / shortfalls or explicit rejections for Appeal Desk. |
| POST | `/api/v1/claim-denials/generate` | no | Triggers generation of the appeal dossier. |
| GET | `/api/v1/claim-denials/profile` | no | Returns AG-20 Claim Denial Agent specification, operational tier, and live KPIs. |
| POST | `/api/v1/claim-denials/resolve-item` | no | Scans and retrieves missing clinical evidence (e.g., Medical Necessity Justification) from EMR ar... |
| GET | `/api/v1/claim-denials/stats` | no | Returns real-time KPIs for Claim Denial & Shortfall Appeal Desk. |
| POST | `/api/v1/claim-denials/submit` | no | 1-Click human submission of the AG-20 Appeal Dossier to TPA / Insurer Portal. |

### `backend/routers/clinical_operations.py` (42)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/clinical-ops/ai-activity` | no | get patient ai activity |
| GET | `/api/v1/clinical-ops/all-patients` | no | Returns unified clinical patient records across all care domains |
| GET | `/api/v1/clinical-ops/bloodbank/units` | no | get blood units |
| PATCH | `/api/v1/clinical-ops/bloodbank/units/{unit_id}` | no | update blood unit |
| GET | `/api/v1/clinical-ops/communications` | no | get patient communications |
| GET | `/api/v1/clinical-ops/consent` | no | get patient consent |
| GET | `/api/v1/clinical-ops/death-registry` | no | get death records |
| POST | `/api/v1/clinical-ops/death-registry` | no | create death record |
| PATCH | `/api/v1/clinical-ops/death-registry/{death_reg_no}` | no | update death record |
| GET | `/api/v1/clinical-ops/diagnoses` | no | get diagnoses |
| GET | `/api/v1/clinical-ops/documents` | no | get patient documents |
| GET | `/api/v1/clinical-ops/emar` | no | get emar records |
| POST | `/api/v1/clinical-ops/emar` | no | create emar record |
| PATCH | `/api/v1/clinical-ops/emar/{record_id}` | no | update emar record |
| GET | `/api/v1/clinical-ops/emergency` | no | get emergency cases |
| POST | `/api/v1/clinical-ops/emergency` | no | create emergency case |
| PATCH | `/api/v1/clinical-ops/emergency/{case_id}` | no | update emergency case |
| GET | `/api/v1/clinical-ops/feedback` | no | get patient feedback |
| GET | `/api/v1/clinical-ops/labs` | require_authenticated_lab_reader | get lab orders |
| GET | `/api/v1/clinical-ops/labs/collection-events/latest` | require_authenticated_lab_reader | get latest lab collection events |
| POST | `/api/v1/clinical-ops/labs/{lab_order_id}/collection-events` | require_laboratory_collection_writer | create lab collection event |
| GET | `/api/v1/clinical-ops/labs/{lab_order_id}/collection-events/latest` | require_authenticated_lab_reader | get latest lab collection event |
| POST | `/api/v1/clinical-ops/labs/{order_id}/generate-demo-result` | get_current_user | generate lab demo result |
| GET | `/api/v1/clinical-ops/mlc` | no | get mlc records |
| POST | `/api/v1/clinical-ops/mlc` | no | create mlc record |
| GET | `/api/v1/clinical-ops/nursing` | no | get nursing tasks |
| POST | `/api/v1/clinical-ops/nursing` | no | create nursing task |
| PATCH | `/api/v1/clinical-ops/nursing/{task_id}` | no | update nursing task |
| GET | `/api/v1/clinical-ops/otschedule` | no | get ot schedules |
| POST | `/api/v1/clinical-ops/otschedule` | no | book ot slot |
| GET | `/api/v1/clinical-ops/sbar` | no | get sbar handovers |
| POST | `/api/v1/clinical-ops/sbar` | no | create sbar handover |
| PATCH | `/api/v1/clinical-ops/sbar/{handover_id}` | no | update sbar handover |
| PATCH | `/api/v1/clinical-ops/sbar/{handover_id}/acknowledge` | no | acknowledge sbar handover |
| GET | `/api/v1/clinical-ops/schedules` | no | get consultant schedules |
| POST | `/api/v1/clinical-ops/schedules` | no | create consultant schedule |
| PATCH | `/api/v1/clinical-ops/schedules/{schedule_id}` | no | update consultant schedule |
| GET | `/api/v1/clinical-ops/surgery` | no | get surgery cases |
| POST | `/api/v1/clinical-ops/surgery` | no | create surgery case |
| PATCH | `/api/v1/clinical-ops/surgery/{case_id}` | no | update surgery case |
| GET | `/api/v1/clinical-ops/vitals` | no | get patient vitals |
| POST | `/api/v1/clinical-ops/vitals` | get_current_user | record patient vitals |

### `backend/routers/diagnostic_preparation.py` (2)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/diagnostic-coordination/fasting-evidence` | get_authenticated_staff | Return latest evidence for each supplied order; this handler performs SELECTs only. |
| POST | `/api/v1/diagnostic-coordination/orders/{order_id}/fasting-evidence` | get_authenticated_staff | Append a Nurse's explicit fasting/NPO evidence without modifying the order. |

### `backend/routers/discharge_agent.py` (18)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/discharge-agent/auto-process-ready` | no | Automated Discharge Agent Trigger |
| POST | `/api/v1/discharge-agent/case/{case_id}/escalate` | no | escalate discharge case by case id |
| POST | `/api/v1/discharge-agent/clear-bill` | no | Clears and settles the outstanding hospital bill for an inpatient or patient. |
| POST | `/api/v1/discharge-agent/escalate-case` | no | Escalates operational bottlenecks and moves patient discharge status to 'Ready'. |
| GET | `/api/v1/discharge-agent/flow-status` | no | Evaluates all admitted patients through the 3-step discharge funnel |
| POST | `/api/v1/discharge-agent/generate-vitals` | no | Generates and saves vital signs report for a patient |
| POST | `/api/v1/discharge-agent/manage-vitals` | no | Manage Patient Vitals by Patient Code |
| POST | `/api/v1/discharge-agent/orchestrate` | no | Coordinates the complete Discharge Orchestration Agent workflow |
| GET | `/api/v1/discharge-agent/patient-code/{patient_code}/vitals` | no | Fetches the current latest vitals and historical readings for a given patient_code. |
| POST | `/api/v1/discharge-agent/patient-code/{patient_code}/vitals` | no | Convenience endpoint to manage vitals directly via URL path |
| POST | `/api/v1/discharge-agent/patient/{patient_id}/clear-bill` | no | Convenience endpoint to clear a patient's bill directly via URL path |
| POST | `/api/v1/discharge-agent/patient/{patient_id}/escalate` | no | escalate discharge case by patient id |
| POST | `/api/v1/discharge-agent/patient/{patient_id}/generate-vitals` | no | Convenience endpoint to generate vitals report directly via URL |
| POST | `/api/v1/discharge-agent/patient/{patient_id}/simulate-insurer` | no | Convenience endpoint to simulate insurer decision by patient ID in URL. |
| GET | `/api/v1/discharge-agent/patients` | no | Returns admitted patients from Gold 'dim_admission_inputs' with their |
| POST | `/api/v1/discharge-agent/run-flow` | no | Executes the user's automated 3-step discharge orchestration flow |
| POST | `/api/v1/discharge-agent/simulate-insurer` | no | Simulates insurer preauth / enhancement approval or rejection and updates PostgreSQL. |
| POST | `/api/v1/discharge-agent/validate` | no | Evaluates whether a patient has met all 4 mandatory criteria for discharge |

### `backend/routers/discharge_summary_llm.py` (9)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/discharge-summary-llm/available-models` | no | Returns all supported LLM providers (Groq, Gemini, OpenAI, Databricks, Local) and active environm... |
| GET | `/api/v1/discharge-summary-llm/generate` | no | Executes the Discharge Summary LLM Generation workflow via GET with optional model selection. |
| POST | `/api/v1/discharge-summary-llm/generate` | no | Executes the Multi-Model Discharge Summary Generation workflow |
| GET | `/api/v1/discharge-summary-llm/records` | no | Queries 'health_care.gold.dim_generated_discharge_summaries' to retrieve stored discharge summaries. |
| GET | `/api/v1/discharge-summary-llm/records/{patient_id}` | no | Retrieves the latest generated discharge summary for a specific patient from Gold Delta table. |
| POST | `/api/v1/discharge-summary-llm/update` | no | Updates the content and approval status for a generated discharge summary using 'summary_id', 'ad... |
| PUT | `/api/v1/discharge-summary-llm/update` | no | Updates the content and approval status for a generated discharge summary using 'summary_id', 'ad... |
| PATCH | `/api/v1/discharge-summary-llm/update/{summary_id}` | no | Updates the content (diagnoses, case_history, treatment, discharge_advice, etc.) |
| PUT | `/api/v1/discharge-summary-llm/update/{summary_id}` | no | Updates the content (diagnoses, case_history, treatment, discharge_advice, etc.) |

### `backend/routers/employee_service_agent.py` (5)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/employee-agent/apply-leave` | no | Submits leave or comp-off request and routes to supervisor. |
| POST | `/api/v1/employee-agent/chat` | no | Main conversational interface |
| GET | `/api/v1/employee-agent/leave-balance` | no | Retrieves comp-off and leave balance from PostgreSQL ledger. |
| GET | `/api/v1/employee-agent/profile` | no | Returns AG-04 agent specification, connected tools, and governed policy documents. |
| GET | `/api/v1/employee-agent/shift` | no | Checks PostgreSQL roster tables for employee shift timing. |

### `backend/routers/financial_revenue.py` (26)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/finance/bills` | no | Get paginated bills joined with patient details and admission encounters. |
| GET | `/api/finance/bills/admission/{admission_id}` | no | Get deep billing details for a specific admission, including room charges, |
| GET | `/api/finance/bills/patient/{patient_id}` | no | Get latest bill details for a specific patient. |
| GET | `/api/finance/bills/{bill_id}` | no | Get deep details of a specific bill |
| POST | `/api/finance/bills/{bill_id}/clear` | no | Clears / settles a specific bill by bill_id. |
| POST | `/api/finance/bills/{bill_id}/gate-pass` | no | Issue official discharge financial clearance gate pass for an inpatient. |
| POST | `/api/finance/bills/{bill_id}/resolve` | no | Honours quoted estimate rate with goodwill adjustment, settling outstanding bill balance. |
| GET | `/api/finance/claims-analytics` | no | Get aggregated claims analytics: provider shares, approval ratios, and disallowances. |
| POST | `/api/finance/claims/{claim_id}/appeal` | no | Submits formal dispute / appeal for a disallowed claim. |
| POST | `/api/finance/claims/{claim_id}/settle` | no | Settles claim cashless in PostgreSQL, matching approved amount and logging settlement date. |
| POST | `/api/finance/clear-bill` | no | Clears / settles the outstanding balance for a patient, admission, or bill. |
| GET | `/api/finance/dashboard` | no | Executive Finance Dashboard data |
| GET | `/api/finance/insurance-claims` | no | Get paginated insurance claims prioritized for currently admitted patients, |
| GET | `/api/finance/overview` | no | Get top-level KPI metrics across Bills, Insurance Claims, and Payments. |
| GET | `/api/finance/patients/{patient_id}/billing-statement` | no | Returns authoritative consolidated billing statement for patient across all sources. |
| POST | `/api/finance/patients/{patient_id}/clear-bill` | no | Clears / settles all outstanding bills for a patient by patient_id. |
| GET | `/api/finance/patients/{patient_id}/statement` | no | Returns authoritative consolidated billing statement for patient across all sources. |
| POST | `/api/finance/pay-balance` | no | Records payment against verified outstanding dues only. |
| POST | `/api/finance/payments` | no | Record a dynamic patient co-pay or settlement payment against a bill. |
| GET | `/api/finance/preauth` | no | Get live insurance preauthorisation cases from PostgreSQL. |
| POST | `/api/finance/preauth/{claim_id}/approve` | no | Approves preauthorisation with live DB update to claimed amount or custom sanction amount. |
| POST | `/api/finance/preauth/{claim_id}/reject` | no | Rejects preauthorisation with official ABDM/NRCeS exclusion code and reason. |
| POST | `/api/finance/preauth/{claim_id}/status` | no | Allows updating preauthorisation claim status directly with database persistence. |
| POST | `/api/finance/preauth/{claim_id}/submit` | no | Submits preauthorisation packet to insurer; updates DB status to 'Submitted · awaiting insurer'. |
| GET | `/api/finance/tax-config` | no | Get billing services tariff catalog with applicable GST/tax rates and HSN codes. |
| POST | `/api/finance/tax-config/slabs` | no | Registers updated GST/tax rules for hospital services. |

### `backend/routers/gold.py` (25)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/gold/bed-demand-forecast` | no | Returns detailed records directly from 'health_care.gold.fact_bed_demand_forecast_7day_detailed'... |
| GET | `/api/v1/gold/bed-demand-forecast/7day-trend` | no | Returns detailed records directly from 'health_care.gold.fact_bed_demand_forecast_7day_detailed'... |
| GET | `/api/v1/gold/bed-demand-forecast/summary` | no | Computes total predicted beds, emergency vs elective breakdown, available vs occupied bed counts,... |
| GET | `/api/v1/gold/bed-management` | no | Provides combined hierarchical data connecting Wards -> Rooms -> Beds -> Assigned Patient dynamic... |
| GET | `/api/v1/gold/current-admission-llm-inputs` | no | Query 'health_care.gold.dim_admission_inputs' table with optional filters and pagination. |
| GET | `/api/v1/gold/current-admission-llm-inputs/summary` | no | Computes summary metrics for LLM admission inputs including total records, average risk, and stat... |
| GET | `/api/v1/gold/current-admission-llm-inputs/{admission_id}` | no | Retrieve a single admission LLM input record by admission_id, admission_number, or patient_number... |
| GET | `/api/v1/gold/executive-kpis` | no | Returns 100% real live operational counts from PostgreSQL for Executive Command Centre. |
| GET | `/api/v1/gold/generated-discharge-summaries` | no | Query 'health_care.gold.dim_generated_discharge_summaries' table with optional filters and pagina... |
| GET | `/api/v1/gold/generated-discharge-summaries/summary` | no | Computes summary metrics for generated discharge summaries including status breakdown and LLM mod... |
| DELETE | `/api/v1/gold/generated-discharge-summaries/{summary_id}` | no | Deletes a discharge summary record from 'health_care.gold.dim_generated_discharge_summaries'. |
| GET | `/api/v1/gold/generated-discharge-summaries/{summary_id}` | no | Retrieve a single discharge summary record by summary_id, admission_id, or patient_number/patient... |
| PATCH | `/api/v1/gold/generated-discharge-summaries/{summary_id}` | no | Updates content fields (course summary, diagnosis, medications, follow-up instructions) |
| PUT | `/api/v1/gold/generated-discharge-summaries/{summary_id}` | no | Updates content fields (course summary, diagnosis, medications, follow-up instructions) |
| GET | `/api/v1/gold/insurance-reviews` | no | Returns real-time insurance claims and pre-auth dossiers awaiting review or adjudication. |
| GET | `/api/v1/gold/live-analytics` | no | Returns 100% real live analytics for AnalyticsView from database tables. |
| GET | `/api/v1/gold/live-before-after` | no | Returns audited live before-and-after clinical impact metrics comparing legacy baseline to AI cop... |
| GET | `/api/v1/gold/live-data-quality` | no | Executes live SQL validation rules across PostgreSQL database to verify data integrity dynamically. |
| GET | `/api/v1/gold/live-forecasting` | no | Generates 7-day predictive bed demand forecast based on current live inpatients and bed allocation. |
| GET | `/api/v1/gold/live-scenario-baseline` | no | Provides current live operational baseline metrics for scenario simulation. |
| GET | `/api/v1/gold/patient-scans` | no | Fetch radiology_scan records for a specific patient. |
| GET | `/api/v1/gold/schema/{table_name}` | no | Returns columns, types, primary keys, and description for a Gold table. |
| GET | `/api/v1/gold/summary` | no | Computes executive KPIs across 7-day bed demand forecasts and clinical capacity. |
| GET | `/api/v1/gold/table/{table_name}` | no | Dynamic pagination and retrieval for PostgreSQL tables. |
| GET | `/api/v1/gold/tables` | no | Returns catalog, schema, table metadata, and definitions for Gold tables. |

### `backend/routers/imaging_history.py` (4)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/imaging-orders/{order_id}/comparison` | discussion_user | compare |
| POST | `/api/imaging-orders/{order_id}/follow-up` | discussion_user | link existing |
| GET | `/api/imaging-orders/{order_id}/history` | discussion_user | history |
| POST | `/api/imaging-orders/{order_id}/separate-problem` | discussion_user | unlink |

### `backend/routers/imaging_orders.py` (3)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/imaging-orders` | order_user | list orders |
| POST | `/api/imaging-orders` | order_user | create order |
| POST | `/api/imaging-orders/{order_id}/upload` | require_radiologist | upload order |

### `backend/routers/jobrun.py` (3)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/job/config` | no | Returns configured Databricks workspace URL and default job details. |
| GET | `/api/v1/job/run-patient` | no | Triggers execution of the registered Databricks Job via GET query parameters. |
| POST | `/api/v1/job/run-patient` | no | Triggers execution of the registered Databricks Job (ID 63391549950619) via Jobs API /run-now, |

### `backend/routers/lab_critical_alerts.py` (4)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/clinical-ops/lab-critical-alerts` | require_alert_user | list alerts |
| GET | `/api/v1/clinical-ops/lab-critical-alerts/{alert_id}` | require_alert_user | get alert |
| POST | `/api/v1/clinical-ops/lab-critical-alerts/{alert_id}/acknowledgements` | require_alert_user | acknowledge alert |
| POST | `/api/v1/clinical-ops/lab-critical-alerts/{alert_id}/close` | require_alert_user | close alert |

### `backend/routers/lab_critical_qa.py` (1)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/clinical-ops/labs/{order_id}/generate-critical-qa-result` | require_laboratory_user | generate critical qa result |

### `backend/routers/lab_critical_rules.py` (7)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/admin/lab-critical-rules` | require_reader | list rules |
| POST | `/api/v1/admin/lab-critical-rules` | require_author | create draft |
| GET | `/api/v1/admin/lab-critical-rules/{rule_id}` | require_reader | get rule |
| POST | `/api/v1/admin/lab-critical-rules/{rule_id}/approve` | require_approver | approve rule |
| POST | `/api/v1/admin/lab-critical-rules/{rule_id}/reject` | require_approver | reject rule |
| POST | `/api/v1/admin/lab-critical-rules/{rule_id}/retire` | require_approver | retire rule |
| POST | `/api/v1/admin/lab-critical-rules/{rule_id}/submit` | require_author | submit rule |

### `backend/routers/notebook.py` (3)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/notebook/config` | no | Returns configured Databricks workspace URL, default job ID, and known notebook IDs. |
| GET | `/api/v1/notebook/run-patient` | no | Triggers execution of the Discharge Summary LLM Generation notebook |
| POST | `/api/v1/notebook/run-patient` | no | Executes the Discharge Summary Generation engine locally for one or more patient IDs |

### `backend/routers/nursing_handover_agent.py` (6)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/nursing-handover-agent/acknowledge/{handover_id}` | no | Completes the selective human gate by recording receiving nurse sign-off. |
| POST | `/api/v1/nursing-handover-agent/batch-generate` | no | Batch executes AG-18 agent across beds with 'Missing' or 'Stale' handovers. |
| GET | `/api/v1/nursing-handover-agent/beds` | no | Lists active inpatient beds joined with latest vitals, EWS, eMAR due status, and SBAR notes. |
| POST | `/api/v1/nursing-handover-agent/generate` | no | Executes AG-18 agent cycle for the given bed |
| GET | `/api/v1/nursing-handover-agent/logs` | no | Returns execution trace logs for AG-18. |
| GET | `/api/v1/nursing-handover-agent/status` | no | Returns full AG-18 agent specification |

### `backend/routers/patient_management.py` (7)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/patients-mgmt/available-beds` | no | Retrieves all available beds in the hospital with room, ward, and daily charge rates. |
| POST | `/api/v1/patients-mgmt/create` | no | Creates a new patient in PostgreSQL with full transactional relational consistency |
| DELETE | `/api/v1/patients-mgmt/{patient_identifier}` | no | Safely and transactionally deletes a patient and all their cascading records across the entire da... |
| GET | `/api/v1/patients/available-beds` | no | Retrieves all available beds in the hospital with room, ward, and daily charge rates. |
| POST | `/api/v1/patients/create-full` | no | Creates a new patient in PostgreSQL with full transactional relational consistency |
| DELETE | `/api/v1/patients/{patient_identifier}/delete-full` | no | Safely and transactionally deletes a patient and all their cascading records across the entire da... |
| GET | `/api/v1/patients/{patient_identifier}/full-details` | no | Retrieves full 360-degree patient profile including demographics, insurance, admissions, visits,... |

### `backend/routers/patient_portal.py` (13)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/patient/admissions` | require_patient_auth | Retrieve all current and historical inpatient admissions for the authenticated patient. |
| GET | `/api/v1/patient/appointments` | require_patient_auth | Retrieve outpatient appointments for the authenticated patient. |
| GET | `/api/v1/patient/bills` | require_patient_auth | Retrieve inpatient & outpatient invoices, itemized bills, and payment statuses. |
| GET | `/api/v1/patient/dashboard` | require_patient_auth | Consolidated, single-query high-performance patient portal summary. |
| GET | `/api/v1/patient/diagnoses` | require_patient_auth | Retrieve recorded clinical diagnoses for the authenticated patient. |
| GET | `/api/v1/patient/discharge-summaries` | require_patient_auth | Retrieve clinical discharge summaries, discharge instructions, and recovery advice. |
| GET | `/api/v1/patient/insurance` | require_patient_auth | Retrieve insurance provider claims, approval statuses, and coverage details. |
| GET | `/api/v1/patient/lab-results` | require_patient_auth | Retrieve laboratory orders, panels, and verified diagnostic test results. |
| GET | `/api/v1/patient/me` | require_patient_auth | Retrieve verified demographics and profile details for the authenticated patient. |
| GET | `/api/v1/patient/notifications` | require_patient_auth | Retrieve health updates, appointment reminders, and billing notifications for the patient. |
| GET | `/api/v1/patient/prescriptions` | require_patient_auth | Retrieve prescribed medications and active pharmaceutical regimens for the authenticated patient. |
| GET | `/api/v1/patient/profile` | require_patient_auth | Retrieve verified demographics and profile details for the authenticated patient. |
| GET | `/api/v1/patient/vitals` | require_patient_auth | Retrieve physiological vital signs recorded for the authenticated patient. |

### `backend/routers/pharmacy_supply.py` (10)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/v1/pharmacy-supply/cssd` | no | get cssd records |
| PATCH | `/api/v1/pharmacy-supply/cssd/{record_id}/release` | no | release cssd pack |
| GET | `/api/v1/pharmacy-supply/drugs` | no | get drug master |
| GET | `/api/v1/pharmacy-supply/inventory` | no | get pharmacy inventory |
| GET | `/api/v1/pharmacy-supply/prescriptions` | no | get prescriptions |
| PATCH | `/api/v1/pharmacy-supply/prescriptions/{rx_id}/dispense` | no | dispense prescription |
| GET | `/api/v1/pharmacy-supply/procurement` | no | get procurement orders |
| GET | `/api/v1/pharmacy-supply/sales` | no | get pharmacy sales |
| GET | `/api/v1/pharmacy-supply/stores` | no | get hospital stores |
| GET | `/api/v1/pharmacy-supply/vendors` | no | get hospital vendors |

### `backend/routers/preauth_agent.py` (9)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/v1/preauth-agent/approve` | no | Approves preauth claim in DB and generates official cashless authorization letter. |
| GET | `/api/v1/preauth-agent/cases` | no | Lists admitted / scheduled insured patients waiting for preauth dossier review. |
| GET | `/api/v1/preauth-agent/dossier` | no | Fetches preauth dossier preview via query param without modifying stage. |
| GET | `/api/v1/preauth-agent/dossier/{patient_identifier}` | no | Fetches preauth dossier preview for a patient WITHOUT modifying stage. |
| POST | `/api/v1/preauth-agent/evaluate-risk` | no | Triggers real-time LLM denial risk evaluation for a patient via Groq LPU (openai/gpt-oss-120b). |
| POST | `/api/v1/preauth-agent/generate` | no | Triggers generation of the preauth dossier and advances patient stage to DOSSIER_READY. |
| GET | `/api/v1/preauth-agent/profile` | no | Returns Insurance Preauth Agent specification, architecture details, benchmarks, and active stats. |
| GET | `/api/v1/preauth-agent/stats` | no | Returns real-time preauth metrics and submission speed benchmarks. |
| POST | `/api/v1/preauth-agent/submit` | no | 1-Click human submission of preauth packet to TPA/Insurer with full audit tracking. |

### `backend/routers/queue.py` (18)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/queue/check-in` | get_current_user | AG-06 Entry Point — Token Assignment + Notification. |
| GET | `/api/queue/doctor/today` | get_current_user | Doctor Portal: returns today's queue session. |
| GET | `/api/queue/entries/{entry_id}` | get_current_user | get queue entry |
| POST | `/api/queue/entries/{entry_id}/cancel` | get_current_user | Cancel a queue entry. Queue positions recalculated. |
| POST | `/api/queue/entries/{entry_id}/complete` | get_current_user | Mark patient's consultation as completed. |
| POST | `/api/queue/entries/{entry_id}/no-show` | get_current_user | Mark a patient as no-show. Queue positions recalculated and patients notified. |
| POST | `/api/queue/entries/{entry_id}/start` | get_current_user | Mark patient as IN_CONSULTATION. AG-06 sends CONSULTATION_STARTED. |
| GET | `/api/queue/notifications` | get_current_user | Admin view of queue notification delivery status. |
| GET | `/api/queue/patient/{patient_id}` | get_current_user | Returns active queue status for patient today. |
| GET | `/api/queue/sessions` | get_current_user | Admin: get all queue sessions for a given date. |
| POST | `/api/queue/sessions` | get_current_user | Create a new queue session (Admin / Front Desk). |
| GET | `/api/queue/sessions/{session_id}` | get_current_user | Get a single queue session with all entries and patient details. |
| POST | `/api/queue/sessions/{session_id}/call-next` | get_current_user | Call the next patient. AG-06 sends PROCEED_TO_ROOM via WhatsApp. |
| POST | `/api/queue/sessions/{session_id}/cancel` | get_current_user | Cancel session. AG-06 sends QUEUE_CANCELLED to all still-waiting patients. |
| POST | `/api/queue/sessions/{session_id}/pause` | get_current_user | Pause queue session. AG-06 sends QUEUE_PAUSED notification to all waiting patients. |
| POST | `/api/queue/sessions/{session_id}/resume` | get_current_user | Resume queue. AG-06 sends QUEUE_RESUMED with updated positions to all waiting patients. |
| PATCH | `/api/queue/sessions/{session_id}/room` | get_current_user | Update the room number of a queue session. |
| GET | `/api/queue/stats/today` | get_current_user | Summary stats: total sessions, patients waiting, completed, notifications sent. |

### `backend/routers/radiology.py` (15)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/pacs/analyze/{study_id}` | require_radiologist | pacs analyze |
| GET | `/api/pacs/health` | require_radiologist | pacs health |
| GET | `/api/pacs/studies` | require_radiologist | pacs studies |
| GET | `/api/radiology/admitted-patients` | require_radiologist_or_doctor | List currently admitted patients available in the PostgreSQL Lakehouse. |
| POST | `/api/radiology/analyze` | require_radiologist | analyze |
| GET | `/api/radiology/health` | no | radiology health |
| GET | `/api/radiology/model-info` | no | model info |
| GET | `/api/radiology/scans` | require_radiologist_or_doctor | Retrieve radiology scans stored in PostgreSQL (accessible to Doctors and Radiologists). |
| GET | `/api/radiology/scans/{scan_id}` | require_radiologist_or_doctor | Retrieve a single radiology scan by scan_id (accessible to Doctors and Radiologists). |
| PUT | `/api/radiology/scans/{scan_id}` | require_radiologist | Update empty image data and/or scan report text for a radiology scan. |
| GET | `/api/radiology/studies/{study_id}` | require_radiologist_or_doctor | study detail |
| POST | `/api/radiology/studies/{study_id}/ohif-localized` | require_radiologist_or_doctor | localized ohif |
| POST | `/api/radiology/studies/{study_id}/review` | require_radiologist | Record radiologist review workflow state and revised clinical report. |
| POST | `/api/radiology/studies/{study_id}/viewed` | require_radiologist_or_doctor | viewed |
| GET | `/api/radiology/worklist` | require_radiologist_or_doctor | worklist |

### `backend/routers/radiology_clarifications.py` (6)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/radiology-clarifications` | discussion_user | list threads |
| POST | `/api/radiology-clarifications` | discussion_user | create thread |
| GET | `/api/radiology-clarifications/{thread_id}` | discussion_user | detail |
| POST | `/api/radiology-clarifications/{thread_id}/actions` | discussion_user | act |
| POST | `/api/radiology-clarifications/{thread_id}/messages` | discussion_user | reply |
| POST | `/api/radiology-clarifications/{thread_id}/read` | discussion_user | mark read |

### `backend/routers/rag.py` (8)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/rag/conversations` | get_current_user | create conversation |
| GET | `/api/rag/conversations/{conversation_id}` | get_current_user | get conversation |
| GET | `/api/rag/health` | no | Returns live health diagnostics for |
| POST | `/api/rag/query` | get_current_user | Executes an isolated, context-grounded Hybrid RAG query |
| POST | `/api/rag/reindex/admission/{admission_id}` | require_admin | reindex admission endpoint |
| POST | `/api/rag/reindex/discharge/{admission_id}` | require_admin | reindex discharge endpoint |
| POST | `/api/rag/reindex/patient/{patient_id}` | require_admin | reindex patient endpoint |
| POST | `/api/rag/reindex/radiology-order/{order_id}` | require_admin | reindex radiology endpoint |

### `backend/routers/rcm_beds.py` (9)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/admissions/forecast` | no | admissions forecast |
| GET | `/api/beds` | no | get beds |
| GET | `/api/beds/forecast` | no | bed forecast |
| GET | `/api/claims` | no | Paginated list of claims from PostgreSQL Lakehouse. |
| GET | `/api/claims/{claim_id}` | no | Full claim detail. |
| PATCH | `/api/claims/{claim_id}/review` | no | mark reviewed |
| GET | `/api/claims/{claim_id}/risk` | no | get claim risk |
| GET | `/api/dashboard/beds` | no | beds dashboard |
| GET | `/api/dashboard/rcm` | inline-check | rcm dashboard |

### `backend/routers/service_billing.py` (1)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/billing/patients/{patient_id}/charges` | get_current_user | patient charges |

### `backend/routers/soap_notes.py` (19)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| PATCH | `/api/v1/soap/actions/{action_id}` | get_current_user | update clinical action |
| POST | `/api/v1/soap/actions/{action_id}/confirm` | get_current_user | confirm clinical action |
| POST | `/api/v1/soap/actions/{action_id}/reject` | get_current_user | reject clinical action |
| GET | `/api/v1/soap/notes` | get_current_user | list notes |
| POST | `/api/v1/soap/notes` | get_current_user | create note |
| POST | `/api/v1/soap/notes/ensure-admission-visit` | get_current_user | ensure admission visit |
| GET | `/api/v1/soap/notes/{soap_note_id}` | get_current_user | retrieve note |
| PATCH | `/api/v1/soap/notes/{soap_note_id}` | get_current_user | update note |
| GET | `/api/v1/soap/notes/{soap_note_id}/actions` | get_current_user | list clinical actions |
| POST | `/api/v1/soap/notes/{soap_note_id}/actions/confirm-batch` | get_current_user | confirm clinical actions batch |
| POST | `/api/v1/soap/notes/{soap_note_id}/actions/detect` | get_current_user | detect clinical actions |
| POST | `/api/v1/soap/notes/{soap_note_id}/actions/dispatch` | get_current_user | dispatch signed clinical actions |
| POST | `/api/v1/soap/notes/{soap_note_id}/amendments` | get_current_user | amend note |
| POST | `/api/v1/soap/notes/{soap_note_id}/clinical-resolution` | get_current_user | clinical resolution |
| POST | `/api/v1/soap/notes/{soap_note_id}/clinical-validation` | get_current_user | clinical validation |
| POST | `/api/v1/soap/notes/{soap_note_id}/events/{event_name}` | get_current_user | note event |
| POST | `/api/v1/soap/notes/{soap_note_id}/generate` | get_current_user | generate note |
| POST | `/api/v1/soap/notes/{soap_note_id}/sign` | get_current_user | sign note |
| POST | `/api/v1/soap/notes/{soap_note_id}/transcribe` | get_current_user | transcribe |

Total route handlers listed: **437** (FastAPI also serves `/docs`, `/redoc`, `/openapi.json`, and the `/static` mount). Note: `POST /api/v1/admin/notifications/{notif_id}/read` is declared twice in `routers/admin_system.py`; the first declaration wins.

