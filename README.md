# KLH-AI Tutor: One Tutor, Every Course

An AI lecturer web platform built for the **8-Hour GenAI Hackathon (Dept. of AI & DS, KLH)**.  
Instead of a chatbot, an animated KLH robot tutor stands beside a KLH-branded 16:9 PowerPoint deck generated from each course's own sources, explains it bullet by bullet with Indian English voice-over and live captions, pauses when a student raises a hand by voice, scores multimodal work, and keeps working offline via Ollama + Piper + local embeddings.

---

## Architecture Diagram

```mermaid
flowchart TD
    Browser["React + Vite Web App\n(10-part Robot Tutor Player, Q&A, Practice, Faculty, Admin)"]
    GW["API Gateway (ONLY public port :8000)\nJWT & RBAC • Guardrails • Tracing • /health"]
    Auth["Auth Service (:8001)\n15m Access / 7d Refresh • bcrypt"]
    RAG["RAG Service (:8002)\nIngest • Local Embeddings • Top-5 • Eval"]
    Teach["Teach Mode (:8003)\nPlan • JSON • Fact-Check • python-pptx"]
    TTS["TTS Worker (:8004, scalable)\nedge-tts (en-IN) / Piper offline"]
    Practice["Practice Service (:8005)\nImage Check • Whisper STT • Quiz • Viva • Progress"]
    Chroma["ChromaDB (1 collection/course)"]
    Mongo["MongoDB (users, chunks, lessons, attempts, traces)"]
    Ollama["Ollama (:11434) — Offline LLM"]
    Cloud["Cloud APIs (Gemini / Groq free tier)"]

    Browser --> GW
    GW --> Auth
    GW --> RAG
    GW --> Teach
    GW --> TTS
    GW --> Practice
    Teach --> RAG
    Teach --> TTS
    Practice --> RAG
    RAG --> Chroma
    RAG --> Mongo
    Auth --> Mongo
    Teach --> Mongo
    Practice --> Mongo
    GW --> Mongo
    RAG --> Ollama
    Teach --> Ollama
    Practice --> Ollama
    RAG -. online only .-> Cloud
    Teach -. online only .-> Cloud
    Practice -. online only .-> Cloud
```

---

## Setup Steps (One-Command Docker Run)

1. Copy `.env.example` to `.env` (never commit `.env`):
   ```bash
   cp .env.example .env
   ```
2. Set a strong `JWT_SECRET`, demo passwords (`DEMO_STUDENT_PASSWORD`, `DEMO_FACULTY_PASSWORD`, `DEMO_ADMIN_PASSWORD`), and **at least one** free-tier cloud key (`GEMINI_API_KEY` recommended for text + vision; `GROQ_API_KEY` optional).
3. Start all 10 containers (only `gateway` publishes port `8000`):
   ```bash
   docker compose up -d --build
   ```
4. Scale the stateless TTS worker horizontally:
   ```bash
   docker compose up -d --scale tts=2
   ```
5. Pull the local offline LLM model once inside the `ollama` container:
   ```bash
   docker compose exec ollama ollama pull qwen2.5:3b
   ```
   *(Optional for offline image checks if GPU is available: `docker compose exec ollama ollama pull llava:7b`)*
6. Open `http://localhost:8000` (or the host VM IP on the venue network).
7. Log in as `admin` or `faculty`, open **Faculty Console**, and click **Re-Ingest Course** for each course (then run **Run eval/questions.jsonl** under **Course Q&A & Eval**).

### Surprise Course (Zero Code Changes, <10 Minutes)
1. Either drop a folder into `courses/<new-id>/` with `course.yaml` + `sources/`, **OR** create it from **Admin → Add Surprise Course Pack**.
2. Upload the judges' PDFs in **Faculty Console** → click **Re-Ingest Course**.
3. Switch to the new course in the top dropdown to run Q&A and generate slides immediately — no Python or React changes required.

---

## Online & Offline Model / Voice Choices & Rationale

| Layer | Online Choice | Offline Choice | Why (Size, Licence, Speed) |
| :--- | :--- | :--- | :--- |
| **LLM** | Gemini `gemini-flash-lite-latest` (free tier; supports vision + JSON mode). Optional `GROQ_API_KEY` (`qwen/qwen3.8-27b`) | Ollama `qwen2.5:3b` (CPU-friendly, ~1.9 GB, Apache 2.0) | Strong structured JSON adherence, low latency, permissive licence. Vision fallback notes `llava:7b` when GPU RAM permits. |
| **Embeddings** | Local `sentence-transformers/all-MiniLM-L6-v2` | Same (`all-MiniLM-L6-v2` baked into Docker image) | ~80 MB, Apache 2.0, fast CPU encoding, zero API key required, seamless online/offline parity. |
| **TTS** | `edge-tts` (`en-IN-NeerjaNeural`, Indian English default, no API key) | **Piper** (`en_US-lessac-medium.onnx`, ~63 MB, MIT) with `espeak-ng` backup | Clear Indian English prosody online; fast CPU neural synthesis offline with stateless worker scaling (`--scale tts=2`). |
| **STT** | Local `faster-whisper` (`tiny`, ~75 MB, MIT, int8 CPU) | Same | Works identically online and offline with no external API dependency. |

---

## Course Sources Table (Starter Packs — Replace/Expand with Assigned Team Courses)

> **Important:** Before judging, verify you have at least **3 sources and 30 pages (or equivalent records)** per course, with every source's exact URL, open licence, and file size recorded below.

### 1. `sdp42-genai-ml-tutor` (Cluster D — Computing, default course)
| File | Title | URL | Licence | Format / Notes |
| :--- | :--- | :--- | :--- | :--- |
| `transformers_and_llms.txt` | Tokenization, Self-Attention, Multi-Head & KV Cache | Self-written | CC BY 4.0 / Self-written | Multi-page text (`4` pages) |
| `rag_and_prompting.csv` | Prompt Engineering, RAG, Chunking & Refusal | Self-written | CC BY 4.0 / Self-written | Structured CSV (`6` records) |
| `lora_and_evaluation.json` | Loss Curves, F1, LoRA, Quantization & RAG Metrics | Self-written | CC BY 4.0 / Self-written | Structured JSON (`5` records) |

### 2. `sdp41-sql-query-coach` (Cluster D — Computing)
| File | Title | URL | Licence | Format / Notes |
| :--- | :--- | :--- | :--- | :--- |
| `dbms_normalisation_notes.txt` | Normalisation 1NF to 3NF (Starter Notes) | Self-written | CC BY 4.0 / Self-written | Multi-page text (`4` pages) |
| `sql_joins_reference.csv` | SQL Joins, Grouping & Window Functions | Self-written | CC BY 4.0 / Self-written | Structured CSV (`5` records) |
| `indexing_and_acid.json` | Indexing & ACID Transactions Reference | Self-written | CC BY 4.0 / Self-written | Structured JSON (`4` records) |

### 3. `sdp16-electronics-lab-viva` (Cluster C — Science & Engineering Labs)
| File | Title | URL | Licence | Format / Notes |
| :--- | :--- | :--- | :--- | :--- |
| `electronics_lab_manual.txt` | Op-Amps, K-Maps, BJT vs MOSFET Switching | Self-written | CC BY 4.0 / Self-written | Multi-page text (`3` pages) |
| `lab_measurement_guide.csv` | Multimeter, Oscilloscope & Breadboard Safety | Self-written | CC BY 4.0 / Self-written | Structured CSV (`4` records) |
| `circuit_troubleshooting.json` | Voltage Dividers, RC Time Constant & Decoupling | Self-written | CC BY 4.0 / Self-written | Structured JSON (`3` records) |

### 4. `sdp13-research-paper-coreader` (Cluster E — Language, Learning & Careers)
| File | Title | URL | Licence | Format / Notes |
| :--- | :--- | :--- | :--- | :--- |
| `reading_ai_papers_guide.txt` | 3-Pass Reading, Benchmarks, Ablations & Citations | Self-written | CC BY 4.0 / Self-written | Multi-page text (`3` pages) |
| `figures_and_plots_checklist.csv` | Architecture, Loss, Scaling & Pareto Plots | Self-written | CC BY 4.0 / Self-written | Structured CSV (`4` records) |
| `landmark_ai_concepts.json` | Attention, RAG & Limitations Analysis | Self-written | CC BY 4.0 / Self-written | Structured JSON (`3` records) |

---

## RAG Evaluation Results (Hit Rate@5 & MRR)

Measured live against ChromaDB (`all-MiniLM-L6-v2`):

| Course ID | Questions | Hit Rate@5 | MRR |
| :--- | :-: | :-: | :-: |
| `sdp42-genai-ml-tutor` | 12 | **100.0% (1.000)** | **0.958** |
| `sdp41-sql-query-coach` | 12 | **100.0% (1.000)** | **0.850** |
| `sdp16-electronics-lab-viva` | 12 | **100.0% (1.000)** | **0.958** |
| `sdp13-research-paper-coreader` | 12 | **100.0% (1.000)** | **0.917** |

---

## Security & Role-Based Access Checks

- **401 (no/expired token):** `curl -i http://localhost:8000/api/courses`
- **403 (student calling faculty/admin endpoint):** call `/api/admin/traces` or `/api/courses/<id>/sources` with a student access token.
- **No secrets in repo:** `.env` is ignored by `.gitignore`; automated check in `tests/test_platform.py` scans tracked files for API key patterns.

## Running Backend Unit Tests Locally

```bash
pytest -q
```
