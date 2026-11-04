# CyberCover AI: Interview Walkthrough

This guide is for explaining the project in an interview. Read the files in this order. For each one you'll learn **what it does**, **why it exists**, and the **2–3 lines worth knowing by heart**.

## Your 30-second pitch

> "CyberCover AI is a chat assistant that helps small businesses understand their cyber risk. You describe your setup in plain English, and a LangGraph agent works out which of three assessments you want: a security posture score, a breach cost and insurance estimate, or a phishing risk check. It extracts the inputs with OpenAI structured output and asks a follow-up question if something's missing. Then it runs deterministic Python calculators. The key design rule is that the LLM never does arithmetic: every number comes from tested Python functions, and the LLM only explains them. It's FastAPI and SQLite on the backend, Streamlit on the front, all in Docker."

## How one request flows (memorise this)

```
User types in Streamlit
  -> POST /api/chat {session_id, message}                  (main.py)
  -> load past messages from SQLite, append the new one     (db.py)
  -> run the LangGraph agent on the FULL conversation       (graph.py)
       intent_parser (LLM) -> route in Python ->
         clarify (LLM) | calculator_dispatch (Python) -> explainer (LLM) | out_of_scope
  -> save conversation (+ assessment if a calculator ran)   (db.py)
  -> return {type, message, result}                         (schemas.py)
  -> Streamlit shows metric cards + explanation + assumptions
```

---

## 1. `backend/app/calculators.py`: the source of truth for numbers

**What it does:** Three pure functions: `posture_score`, `breach_exposure` and `phishing_risk`. There are also small helpers: `to_inr` (crore/lakh → rupees), `format_inr` (Indian comma grouping) and input validators.

**Why it exists:** LLMs are bad at arithmetic and can produce different answers each run. Putting all the math in plain Python makes the results correct, repeatable and testable. Every weight is a **named constant at the top** (`MFA_POINTS = 25`, `COST_PER_RECORD_INR`, ...), so business rules can change without touching the logic.

**Key lines:**
```python
score = max(MIN_SCORE, min(MAX_SCORE, sum(breakdown.values())))
```
Add up the points per control (including the negative incident penalty), then clamp to 0–100. The worst case is 10 − 20 = −10, so the clamp is needed.

```python
cover_basis = max(candidates, key=candidates.get)
suggested_cover = _round_up_to(candidates[cover_basis], COVER_ROUNDING_INR)
```
This picks the largest of high expected loss, 1% of revenue and the ₹25 lakh floor, remembers *which* one won (so the explanation can say why), then rounds **up** to the next ₹10 lakh with `math.ceil`.

```python
return math.floor(value + 0.5)
```
Half-up rounding for `likely_clickers`. Python's built-in `round()` uses *banker's rounding* (`round(2.5) == 2`), which looks like a bug to a business user. This is a good "attention to detail" story.

## 2. `backend/app/schemas.py`: the contracts

**What it does:** Pydantic models in three groups: (1) what the LLM must return, (2) validated calculator inputs, (3) API request/response bodies.

**Why it exists:** Every boundary in the app (LLM → code, code → calculator, client → API) has a typed contract. Bad data is rejected at the edge with a clear error instead of crashing deep inside.

**Key lines:**
```python
class IntentResult(BaseModel):
    scenario: Literal["posture_score", "breach_exposure", "phishing_risk", "out_of_scope"]
    params: ExtractedParams
```
The LLM is *forced* (via OpenAI structured output) to return exactly this shape. `Literal` means it can't invent a fifth scenario.

```python
click_rate_pct: float = Field(ge=0, le=100)
```
Validation rules live in the schema: `ge` = greater-or-equal, `le` = less-or-equal. If the user says "150%", validation fails and the agent asks again.

```python
SCENARIO_INPUTS = {"posture_score": PostureInput, "breach_exposure": BreachInput, ...}
```
One lookup table drives both "which fields are required" and "which model validates them". Adding a scenario means adding one entry.

## 3. `backend/app/db.py`: persistence with plain SQL

**What it does:** Creates two tables (`sessions`, `assessments`) and provides five short functions: `init_db`, `load_messages`, `save_messages`, `save_assessment`, `list_assessments`.

**Why it exists:** Multi-turn chat needs the conversation stored somewhere between HTTP requests, and the history sidebar needs past results.

**Key lines:**
```python
conn.execute("SELECT messages_json FROM sessions WHERE session_id = ?", (session_id,))
```
A **parameterized query**: the `?` is filled in by the SQLite driver, never by string formatting, so a malicious `session_id` like `'; DROP TABLE sessions;--` is treated as plain text. This blocks SQL injection.

```sql
ON CONFLICT(session_id) DO UPDATE SET messages_json = excluded.messages_json, ...
```
An **upsert**: insert a new session or update the existing one in a single statement.

```python
@contextmanager
def _connect(): ... yield conn; conn.commit() ... finally: conn.close()
```
Each call opens a short-lived connection, commits on success and always closes. That's simple and safe across FastAPI's worker threads.

## 4. `backend/app/graph.py`: the LangGraph agent

**What it does:** Defines the shared `AgentState`, five nodes, two router functions and the compiled graph. `run_agent()` is the single entry point.

**Why it exists:** It makes the agent's control flow **explicit**. You can point at the diagram and say exactly when the LLM is called and when it isn't.

| Node | LLM? | Job |
|---|---|---|
| `intent_parser` | yes (structured) | pick the scenario, extract params; missing fields computed in code |
| `clarify` | yes | ask ONE question covering all missing/invalid fields |
| `calculator_dispatch` | **no** | Pydantic-validate → run calculator → save to DB |
| `explainer` | yes | explain the calculator JSON in words, no new numbers |
| `out_of_scope` | no | fixed message listing the 3 capabilities |

**Key lines:**
```python
parser = _llm().with_structured_output(IntentResult)
```
Structured output: LangChain sends the Pydantic schema to OpenAI in strict JSON-schema mode and hands back an `IntentResult` object. You never parse JSON by hand.

```python
missing = [name for name in required if name not in params]
```
The LLM *extracts*, but **code** decides what's missing. It's a deterministic check, so the LLM can't "forget" to flag a field.

```python
graph.add_conditional_edges("intent_parser", route_after_intent, {...})
```
After a node runs, LangGraph calls the router (a plain Python function reading the state) to choose the next node. **The LLM classifies; code routes.**

## 5. `backend/app/main.py`: the HTTP layer

**What it does:** Three endpoints (`POST /api/chat`, `GET /api/history`, `GET /api/health`), DB setup on startup, and error handling.

**Why it exists:** It keeps HTTP concerns (status codes, request validation, error messages) apart from the agent logic. `main.py` has no business rules.

**Key lines:**
```python
messages = load_messages(request.session_id)
messages.append({"role": "user", "content": request.message})
state = run_agent(request.session_id, messages)
```
The whole multi-turn mechanism in three lines.

```python
except Exception:
    logger.exception(...)
    return _error_response(request.session_id, GENERIC_ERROR)
```
If OpenAI times out or the key is wrong, the full stack trace goes to the **server log** and the user gets a clean `{"type": "error"}` with HTTP 502 ("an upstream service failed"). The turn isn't saved, so a retry starts clean.

```python
assumptions=output.get("assumptions", [])
```
The assumptions in the response come from the **calculator**, not from the LLM's text, so they're always accurate.

## 6. `frontend/app.py`: the Streamlit UI

**What it does:** A chat page. It creates a `session_id` per browser session, sends each message to the backend, and renders results as metric cards, then the explanation, then the assumptions. A sidebar button loads history.

**Why it exists:** It gives a demo-able UI with almost no frontend code. It's deliberately "dumb": it does no calculations.

**Key lines:**
```python
if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())
```
Streamlit re-runs the whole script on every interaction. `st.session_state` is what survives those reruns. It's unique per browser tab, which gives each user their own conversation.

```python
requests.post(f"{BACKEND_URL}/api/chat", json={...}, timeout=90)
```
The call happens **server-side** (Streamlit's Python process → FastAPI), not from the browser, so no CORS setup is needed. In Docker, `BACKEND_URL` is `http://backend:8000`, because containers find each other by service name.

```python
left.metric("Security score", f"{output['score']}/100")
```
Headline numbers come from `calculator_output`, never parsed out of the LLM's prose.

## 7. `backend/tests/test_calculators.py`

There are 30+ pytest cases (including parametrized ones) covering perfect and worst posture, the penalty cap, band boundaries (exactly 80, 60, 40), unknown industry, the minimum cover floor, rounding up, zero employees and invalid percentages. They need no API key because the calculators are pure. Run them with `cd backend && python -m pytest -v`.

---

## Interview questions, answered in plain English

### How does the agent decide which scenario to run?
The `intent_parser` node sends the whole conversation to the LLM with a system prompt that describes the three scenarios. It uses **structured output**, so the model must return an `IntentResult` whose `scenario` is one of four fixed values: the three scenarios or `out_of_scope`. It can't return free text or a made-up category. After that, the decision is **plain Python** in `route_after_intent`: out of scope goes to a fixed message, missing fields go to clarify, otherwise the calculator runs. So the LLM does the language understanding and deterministic code does the control flow.

### How is hallucination of numbers prevented?
It's layered. No single trick does it:
1. **All math is in `calculators.py`.** That covers scores, losses, rounding and comparisons, and even "8 crore" → 80000000: the LLM reports `amount=8, unit="crore"` and Python multiplies.
2. **Extraction is constrained.** The LLM is told to leave a value null rather than guess, and not to turn counts into percentages.
3. **Pydantic validates** every input before a calculator runs (no negatives, percentages 0–100).
4. **The explainer only sees the calculator's JSON**, including pre-formatted money strings like `₹6,80,00,000`, and its prompt forbids inventing, rounding or recomputing numbers.
5. **The UI's headline numbers and assumptions come straight from `calculator_output`**, not from the LLM's paragraph. Even if the wording slipped, the numbers on screen are right.

*Honest limit:* a prompt can't *guarantee* the explainer behaves. A production upgrade would be a post-check that extracts every number from the explanation and verifies it appears in the calculator output, regenerating if not.

### How does multi-turn clarification work?
Streamlit generates a `session_id` and sends it with every message. The backend keeps the whole conversation for that session in the `sessions` table. On each new message it loads the history, appends the message and runs the graph **from the start** (`intent_parser`) on the full conversation. Because extraction reads the whole conversation, details from earlier turns ("we have MFA") are picked up again alongside new ones ("we patch monthly"). If fields are still missing, `clarify` asks **one** question covering all of them. The graph itself is stateless between requests; all memory lives in SQLite.

*Trade-off:* re-reading the whole conversation costs more tokens as chats get longer. That's fine at this size. At scale you'd use a LangGraph checkpointer or summarise old turns.

### Why SQLite and plain SQL?
SQLite is built into Python, needs no server and stores everything in one file that's easy to inspect (`sqlite3 data/cybercover.db`). For two tables and a single-instance app, an ORM would add a dependency and hide the queries. Plain SQL shows I understand what's actually happening, especially **parameterized queries** for SQL-injection safety and the upsert. The limit is that SQLite allows only one writer at a time and lives on one machine, so it doesn't fit multiple backend replicas.

### What would you change to scale this?
- **Database:** move to PostgreSQL with a connection pool, and store messages as rows instead of one JSON blob.
- **Conversation state:** use LangGraph's checkpointer instead of re-sending full history, and truncate or summarise long chats.
- **Concurrency:** use async endpoints with `ainvoke`, and run several backend replicas behind a load balancer. That's easy because the app is already stateless (all state is in the DB).
- **Safety and abuse:** add authentication (right now anyone with a `session_id` can read its history), rate limiting, and the number-check guardrail above.
- **Quality:** build an evaluation set of example messages to measure intent-parser accuracy, and add tracing (e.g. LangSmith) for each LLM call.
- **Business rules:** move the weights and costs per record from code constants to versioned config, so an underwriting team can tune them without a deploy.

---

## Decisions you should be ready to defend

These go slightly beyond the literal spec. Each one is a good talking point.

| Decision | Why |
|---|---|
| `missing_fields` is computed in code, not by the LLM | Deterministic, and the LLM can't forget a field |
| Revenue is extracted as `amount + unit`, converted by `to_inr()` | Lakh/crore conversion is where LLMs drop zeros, and it keeps the "no LLM arithmetic" rule strict |
| Half-up rounding instead of `round()` | `round(2.5) == 2` in Python (banker's rounding), which is confusing for headcounts |
| Extra state field `validation_error` | So `clarify` can say *why* a value was rejected, not just that it's missing |
| Every calculator returns `assumptions`; breach also returns `display` and `cover_basis` | The UI and explainer can show them verbatim, with no formatting or comparing by the LLM |
| `session_id` passed via LangGraph `config`, not state | Only the DB save needs it; it isn't part of the reasoning state |
| `temperature=0` | Consistent extraction. (Some reasoning models reject this parameter. If you change `OPENAI_MODEL` to one of those, remove it.) |
| Spec quirk: the minimum cover is effectively ₹30 lakh | ₹25 lakh is then rounded **up** to the next ₹10 lakh. Implemented exactly as specified, and worth mentioning if asked |

### Likely follow-ups
- **"Why LangGraph instead of if/else?"** For five nodes, a plain function would work. LangGraph makes the flow an explicit, drawable state machine with typed state, makes adding a node (say, a "compare two scenarios" node) a one-line edge change, and gives checkpointing and tracing for free later.
- **"How do you test the LLM parts?"** The calculators have unit tests. For the graph, you swap `_llm()` for a fake that returns fixed `IntentResult`s, then assert on routing (missing → clarify, invalid → clarify, complete → result). That's how this project was smoke-tested. Next step: an evaluation set of real phrasings.
- **"What if OpenAI is down?"** `ChatOpenAI` retries twice with a 30s timeout. After that the API returns a clean 502 `error` response and the UI shows a red message. Nothing is saved, so the user can just resend.

---

## Running and debugging in VS Code

1. **Open the project:** `code /Users/rohitdiggi/cybercover`, or File → Open Folder.
2. **Install the "Python" extension** (by Microsoft) if VS Code suggests it.
3. **Pick the interpreter:** `Cmd+Shift+P` → *Python: Select Interpreter* → choose `./.venv/bin/python`. New terminals will then activate the venv automatically.
4. **Add your key:** copy `.env.example` to `.env` and paste your `OPENAI_API_KEY`.
5. **Run the tests:** open a terminal (`` Ctrl+` ``) and run `cd backend && python -m pytest -v`.
6. **Run with the debugger:** open the *Run and Debug* panel (`Cmd+Shift+D`). `.vscode/launch.json` provides:
   - **Backend (FastAPI)**: uvicorn with `.env` loaded
   - **Frontend (Streamlit)**: the chat UI
   - **Backend + Frontend**: both at once
   - **Calculator tests**: pytest under the debugger
7. **Good breakpoints for understanding the flow** (click left of the line number):
   - `graph.py` → the `missing = [...]` line in `intent_parser`: inspect what the LLM extracted
   - `graph.py` → `route_after_intent`: see which branch is taken
   - `graph.py` → `calculator_dispatch`: watch Pydantic validation and the calculator call
   - `calculators.py` → `cover_basis = max(...)`: see which candidate wins
8. **Try the API without the UI:** with the backend running, open http://localhost:8000/docs (FastAPI's automatic Swagger page) and call `/api/chat` directly.
9. **Peek at the database:** `sqlite3 backend/data/cybercover.db "SELECT id, scenario, created_at FROM assessments;"`

**Exercise before your interview:** set a breakpoint in `intent_parser`, send "We have MFA and backups" in the UI, and step through. You'll land in `clarify`. Then answer the question and step through again. This time you'll reach `calculator_dispatch` → `explainer`. If you can narrate that out loud, you can explain the whole project.
