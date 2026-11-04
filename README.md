<div align="center">

# 🛡️ CyberCover AI

**An AI agent that turns a plain-English description of a small business's security setup into a cyber risk score, a breach cost estimate and a phishing risk rating, without letting the LLM touch a single number.**

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-agent-1C3C3C?logo=langchain&logoColor=white)
![OpenAI](https://img.shields.io/badge/OpenAI-structured%20output-412991?logo=openai&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-UI-FF4B4B?logo=streamlit&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-plain%20SQL-003B57?logo=sqlite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/tests-32%20passing-brightgreen?logo=pytest&logoColor=white)

</div>

---

## 📌 Table of contents

- [What it does](#-what-it-does)
- [The core design rule](#-the-core-design-rule)
- [Example conversation](#-example-conversation)
- [Architecture](#-architecture)
- [Tech stack](#-tech-stack)
- [Getting started](#-getting-started)
- [API contract](#-api-contract)
- [Worked examples](#-worked-examples-real-calculator-output)
- [Project structure](#-project-structure)
- [Non-goals](#-non-goals)

---

## 💡 What it does

A small business owner types something like *"We're a 40-person clinic, we use MFA and back up daily, but we patch only every few months"*. CyberCover AI then:

1. **Understands** which of three assessments they want (LLM with structured output)
2. **Extracts** the inputs, and asks **one** follow-up question if anything is missing
3. **Calculates** the result with deterministic, unit-tested Python
4. **Explains** it in plain language, always listing the assumptions

| Assessment | Question it answers | Output |
|---|---|---|
| 🔐 **Posture score** | *How secure are we?* | Score /100, risk band, top 3 gaps |
| 💸 **Breach exposure** | *What would a breach cost, and how much cyber insurance should we buy?* | Loss range + suggested cover (INR) |
| 🎣 **Phishing risk** | *How exposed are we to phishing?* | Risk level + likely clickers |

## 🧠 The core design rule

> ### The LLM never does arithmetic.
> Every number the user sees comes from [`backend/app/calculators.py`](backend/app/calculators.py).

| The LLM does | Python does |
|---|---|
| Understand the request | Every score, multiplication and comparison |
| Extract values the user stated | Rounding (half-up, round-up-to-₹10-lakh) |
| Ask a clarifying question | Unit conversion ("2.5 crore" → `25000000`) |
| Explain the result in words | Validation (no negatives, percentages 0–100) |
| | Indian currency formatting (`₹6,80,00,000`) |

The explainer only sees the calculator's JSON and is told not to invent or recompute numbers. The UI's headline metrics and assumptions are read straight from the calculator output, never parsed from LLM text.

## 💬 Example conversation

```text
👤  We use MFA and back up everything daily.

🛡️  Thanks! To score your security posture, could you tell me how often you patch
    your systems, whether you have antivirus on all devices, whether staff get
    security training, and how many security incidents you've had in the past?

👤  We patch every few months, antivirus yes, no training, one incident last year.

🛡️  Security score: 75/100      Risk band: Moderate
    • Patch systems monthly (+10 points)
    • Run security awareness training for staff (+10 points)
    ...plain-English explanation + assumptions
```

Details from earlier turns are remembered: each message re-runs the agent on the **full stored conversation** for that session.

## 🏗️ Architecture

```mermaid
flowchart TD
    START([User message]) --> IP[intent_parser<br/><i>LLM · structured output</i>]
    IP -- "fields missing" --> CL[clarify<br/><i>LLM · asks ONE question</i>]
    IP -- "all fields present" --> CD[calculator_dispatch<br/><i>pure Python · validate → calculate → save</i>]
    IP -- "not one of the 3 scenarios" --> OOS[out_of_scope<br/><i>fixed message · no LLM</i>]
    CD -- "success" --> EX[explainer<br/><i>LLM · explains given numbers</i>]
    CD -- "validation error" --> CL
    CL --> END([END])
    EX --> END
    OOS --> END

    style CD fill:#d1fae5,stroke:#059669,color:#064e3b
    style OOS fill:#f3f4f6,stroke:#6b7280,color:#111827
```

```text
 ┌──────────────┐   HTTP    ┌──────────────┐        ┌─────────────────┐      ┌────────────────┐
 │  Streamlit   │ ───────▶  │   FastAPI    │ ─────▶ │ LangGraph agent │ ───▶ │ calculators.py │
 │  :8501       │           │   :8000      │        │  (5 nodes)      │      │ (pure Python)  │
 └──────────────┘           └──────┬───────┘        └────────┬────────┘      └────────────────┘
                                   │      SQLite (sessions + assessments)    │
                                   └─────────────────────────────────────────┘
```

**The LLM classifies; code routes.** Router functions are plain Python `if` statements that read the graph state.

## 🧰 Tech stack

| Layer | Choice | Why |
|---|---|---|
| Agent | **LangGraph** `StateGraph` + conditional edges | Explicit, drawable control flow |
| LLM | **OpenAI** via `langchain-openai`, `with_structured_output` | Typed Pydantic output, no manual JSON parsing |
| Validation | **Pydantic v2** | One contract per boundary: LLM, calculator, API |
| API | **FastAPI** | Typed endpoints, auto docs at `/docs` |
| Storage | **SQLite** (`sqlite3`, plain parameterized SQL) | Zero setup, no ORM needed for two tables |
| UI | **Streamlit** | Chat UI in ~150 lines of Python |
| Tests | **pytest** | 32 tests, no API key needed |
| Deploy | **Docker** + docker-compose | One command to run both services |

## 🚀 Getting started

### 1. Configure

```bash
cp .env.example .env
```

Add your `OPENAI_API_KEY` to `.env`. `OPENAI_MODEL` defaults to `gpt-4.1-mini`.

### 2a. Run with Docker (recommended)

```bash
docker compose up --build
```

| Service | URL |
|---|---|
| Chat UI | http://localhost:8501 |
| API docs (Swagger) | http://localhost:8000/docs |

SQLite data lives in the `cybercover-data` Docker volume.

### 2b. Run locally (Python 3.11)

```bash
python3.11 -m venv .venv && source .venv/bin/activate
```

```bash
pip install -r backend/requirements.txt -r frontend/requirements.txt
```

```bash
cd backend && uvicorn app.main:app --reload --env-file ../.env
```

In a second terminal:

```bash
cd frontend && streamlit run app.py
```

> **VS Code:** open the folder, select `.venv` as the interpreter, then use **Run and Debug → "Backend + Frontend"**. See [WALKTHROUGH.md](WALKTHROUGH.md).

### 3. Run the tests (no API key needed)

```bash
cd backend && python -m pytest -v
```

## 📡 API contract

### `POST /api/chat`

```json
// request
{ "session_id": "abc-123", "message": "We have 40 staff, 18% click phishing links, 8% report them" }
```

```json
// response
{
  "session_id": "abc-123",
  "type": "result",
  "message": "<plain-English explanation>",
  "result": {
    "scenario": "phishing_risk",
    "calculator_output": { "risk_level": "High", "likely_clickers": 7, "reason": "Report rate of 8% is below 10%." },
    "explanation": "<same text as message>",
    "assumptions": ["High risk if click rate >= 20% or report rate < 10%.", "..."]
  }
}
```

| `type` | When | `result` |
|---|---|---|
| `clarifying_question` | Required details are missing or invalid | `null` |
| `result` | A calculator ran | object |
| `out_of_scope` | Not one of the 3 scenarios | `null` |
| `error` | LLM/server failure (HTTP 502) with a user-safe message | `null` |

### `GET /api/history?session_id=abc-123`

Returns past assessments, newest first: `[{ "id", "scenario", "inputs", "result", "created_at" }]`

### `GET /api/health`

Returns `{ "status": "ok" }`

## 🧮 Worked examples (real calculator output)

The explanation wording varies between runs. These numbers never do.

<details>
<summary><b>🔐 Posture score</b>: "MFA everywhere, daily backups, patch every few months, antivirus yes, no training, one incident" → <b>75 / Moderate</b></summary>

Extracted: `mfa=true, backups=true, patching_frequency="quarterly", endpoint_protection=true, staff_training=false, past_incidents=1`

```json
{
  "score": 75,
  "band": "Moderate",
  "gaps": [
    { "control": "patching", "points_lost": 10, "recommendation": "Patch systems monthly" },
    { "control": "staff_training", "points_lost": 10, "recommendation": "Run security awareness training for staff" }
  ],
  "breakdown": { "mfa": 25, "backups": 20, "patching": 10, "endpoint_protection": 15,
                 "staff_training": 0, "base": 10, "incident_penalty": -5 }
}
```

25 + 20 + 10 + 15 + 0 + 10 − 5 = **75**, which falls in the 60–79 band: **Moderate**.
</details>

<details>
<summary><b>💸 Breach exposure</b>: "Clinic, ~5,000 patient records, 8 crore revenue" → <b>suggested cover ₹6,80,00,000</b></summary>

Extracted: `records_held=5000, industry="healthcare"`, revenue `amount=8, unit="crore"`, which Python converts to `80000000`.

```json
{
  "industry_used": "healthcare",
  "cost_per_record": 9000,
  "base_exposure": 45000000,
  "expected_loss_low": 22500000,
  "expected_loss_high": 67500000,
  "revenue_floor": 800000,
  "suggested_cover": 68000000,
  "cover_basis": "expected_loss_high",
  "display": { "expected_loss_low": "₹2,25,00,000", "expected_loss_high": "₹6,75,00,000",
               "suggested_cover": "₹6,80,00,000" }
}
```

5,000 × ₹9,000 = ₹4.5 crore base. The loss range is 0.5× to 1.5× that. The high estimate (₹6.75 crore) beats 1% of revenue and the ₹25 lakh floor, so it's rounded **up** to the next ₹10 lakh: **₹6,80,00,000**.
</details>

<details>
<summary><b>🎣 Phishing risk</b>: "40 employees, 18% clicked, 8% reported" → <b>High, 7 likely clickers</b></summary>

```json
{
  "risk_level": "High",
  "likely_clickers": 7,
  "reason": "Report rate of 8% is below 10%."
}
```

An 18% click rate alone would be Medium, but reporting below 10% makes it **High**. 40 × 18% = 7.2, rounded to **7** people.
</details>

## 📁 Project structure

```text
cybercover/
├── backend/
│   ├── app/
│   │   ├── calculators.py   # pure functions: the ONLY source of numbers
│   │   ├── schemas.py       # Pydantic: LLM output, calculator inputs, API bodies
│   │   ├── db.py            # SQLite, plain parameterized SQL
│   │   ├── graph.py         # LangGraph state, nodes, routers
│   │   └── main.py          # FastAPI endpoints + error handling
│   ├── tests/
│   │   └── test_calculators.py
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── app.py               # Streamlit chat UI
│   ├── requirements.txt
│   └── Dockerfile
├── docker-compose.yml
├── .env.example
├── README.md
└── WALKTHROUGH.md           # file-by-file guide + interview Q&A
```

## 🚫 Non-goals

- **No auth:** anyone who knows a `session_id` can read its history.
- **Not actuarial advice:** weights and costs per record are illustrative constants.
- **No extra infrastructure:** no React, queues, caches or ORM.
- **No streaming responses.**
- **Three calculators only.** Anything else gets a polite out-of-scope reply.

---

<div align="center">

Built as a portfolio project · See [WALKTHROUGH.md](WALKTHROUGH.md) for a file-by-file explanation and interview Q&A

</div>
