"""
The LangGraph agent.

Flow:
    intent_parser --(missing info)--> clarify ------------------> END
                  --(complete)------> calculator_dispatch --ok--> explainer --> END
                  |                                       --bad-> clarify ----> END
                  --(not one of 3)--> out_of_scope -------------> END

Only three nodes use the LLM (intent_parser, clarify, explainer), and none of
them is allowed to produce numbers. calculator_dispatch is plain Python.
"""

import json
import os
from functools import lru_cache
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from app.calculators import breach_exposure, phishing_risk, posture_score, to_inr
from app.db import save_assessment
from app.schemas import SCENARIO_INPUTS, ExtractedParams, IntentResult

DEFAULT_MODEL = "gpt-4.1-mini"

# Scenario name -> calculator function.
CALCULATORS = {
    "posture_score": posture_score,
    "breach_exposure": breach_exposure,
    "phishing_risk": phishing_risk,
}

INTENT_PROMPT = """You route messages for CyberCover AI, a cyber risk assistant for small businesses.

Pick ONE scenario based on what the user is asking for now:
- posture_score: rate how secure their setup is (MFA, backups, patching, antivirus, training, incidents)
- breach_exposure: estimate data breach cost / how much cyber insurance cover they need
- phishing_risk: assess phishing risk from staff click and report rates
- out_of_scope: anything else (greetings, general questions, other topics)
If the latest message answers a question the assistant just asked, keep the same scenario.

Extract parameter values from the WHOLE conversation. Rules:
- Only fill a value the user stated or clearly implied. Otherwise use null. Never guess.
- "no incidents" means past_incidents = 0.
- patching_frequency: weekly or monthly -> "monthly"; every few months -> "quarterly"; rarely, never, ad hoc -> "rarely".
- industry: map to healthcare, finance, tech, retail or other (e.g. clinic -> healthcare, SaaS -> tech, shop -> retail).
- Revenue: copy the number and unit as said (e.g. "2.5 crore" -> amount 2.5, unit "crore"). Do NOT convert units.
- Percentages: only fill click/report rates if the user gave a percentage. Do NOT do any arithmetic."""

CLARIFY_PROMPT = """You are CyberCover AI, a friendly cyber risk assistant for small businesses.
We are running the "{scenario}" check but need more information.

{problem}

Ask exactly ONE short, friendly question that covers everything listed above.
Do not calculate, estimate or mention any scores, amounts or results."""

EXPLAINER_PROMPT = """You are CyberCover AI. Explain a cyber risk calculation to a small business owner in plain English.

STRICT RULES:
1. Use ONLY numbers that appear in the calculator output. Copy them exactly as written.
   For money, use the pre-formatted values in "display" when present.
2. Never invent, estimate, round or recompute any number. Do no arithmetic.
3. Explain what the result means and suggest 1-3 practical next steps.
4. Always finish with a section titled "Assumptions:" that lists every item in "assumptions".
Keep it under 200 words."""

OUT_OF_SCOPE_MESSAGE = (
    "I can help with three things:\n"
    "1. **Security posture score**: tell me about MFA, backups, patching, antivirus, "
    "staff training and past incidents.\n"
    "2. **Breach exposure and insurance cover**: tell me how many customer records you "
    "hold, your industry and your annual revenue.\n"
    "3. **Phishing risk**: tell me your number of employees and what percentage click "
    "on, and report, phishing emails.\n"
    "Which one would you like to try?"
)


# Everything the graph passes between nodes. Each node returns only the keys
# it changes and LangGraph merges them into the state.
class AgentState(TypedDict):
    messages: list[dict]               # full conversation: [{"role", "content"}]
    scenario: str | None               # one of the 3 scenarios or "out_of_scope"
    params: dict                       # extracted calculator inputs
    missing_fields: list[str]          # required fields still missing or invalid
    validation_error: str | None       # why validation failed, shown to clarify
    calculator_output: dict | None     # result from calculators.py
    response_type: str                 # "clarifying_question" | "result" | "out_of_scope"
    response_text: str                 # the message shown to the user


# Create the chat model once and reuse it. ChatOpenAI reads OPENAI_API_KEY
# from the environment. temperature=0 keeps extraction consistent.
@lru_cache(maxsize=1)
def _llm() -> ChatOpenAI:
    return ChatOpenAI(
        model=os.getenv("OPENAI_MODEL", DEFAULT_MODEL),
        temperature=0,
        timeout=30,
        max_retries=2,
    )


# Keep only the fields the chosen scenario needs, dropping nulls, and convert
# revenue "amount + unit" into rupees in Python.
def _clean_params(scenario: str, extracted: ExtractedParams) -> dict:
    values = extracted.model_dump()
    if values["annual_revenue_amount"] is not None and values["annual_revenue_unit"]:
        values["annual_revenue"] = to_inr(
            values["annual_revenue_amount"], values["annual_revenue_unit"]
        )
    required = SCENARIO_INPUTS[scenario].model_fields
    return {name: values.get(name) for name in required if values.get(name) is not None}


# NODE (LLM): decide the scenario and extract parameters as a typed object.
# with_structured_output makes the model return an IntentResult, not free text.
def intent_parser(state: AgentState) -> dict:
    parser = _llm().with_structured_output(IntentResult)
    intent: IntentResult = parser.invoke(
        [{"role": "system", "content": INTENT_PROMPT}, *state["messages"]]
    )
    if intent.scenario == "out_of_scope":
        return {"scenario": "out_of_scope", "params": {}, "missing_fields": []}

    params = _clean_params(intent.scenario, intent.params)
    required = SCENARIO_INPUTS[intent.scenario].model_fields
    missing = [name for name in required if name not in params]  # computed in code
    return {"scenario": intent.scenario, "params": params, "missing_fields": missing}


# Human-readable label for a field, reusing the descriptions in schemas.py.
def _describe(field: str) -> str:
    if field == "annual_revenue":
        return "Annual revenue (in INR)"
    return ExtractedParams.model_fields[field].description or field


# NODE (LLM): ask ONE question that covers every missing or invalid field.
def clarify(state: AgentState) -> dict:
    fields = "\n".join(f"- {_describe(name)}" for name in state["missing_fields"])
    if state.get("validation_error"):
        problem = f"These values were invalid ({state['validation_error']}):\n{fields}"
    else:
        problem = f"Still missing:\n{fields}"

    prompt = CLARIFY_PROMPT.format(scenario=state["scenario"], problem=problem)
    reply = _llm().invoke([{"role": "system", "content": prompt}, *state["messages"]])
    return {"response_type": "clarifying_question", "response_text": reply.content}


# Turn a validation error into (bad field names, short readable message).
def _summarise_error(exc: ValueError) -> tuple[list[str], str]:
    if isinstance(exc, ValidationError):
        fields = [str(err["loc"][0]) for err in exc.errors() if err["loc"]]
        message = "; ".join(f"{err['loc'][0]}: {err['msg']}" for err in exc.errors() if err["loc"])
        return fields, message
    return [], str(exc)


# NODE (pure Python, NO LLM): validate inputs, run the calculator, save it.
# This is the only place numbers are produced.
def calculator_dispatch(state: AgentState, config: RunnableConfig) -> dict:
    scenario = state["scenario"]
    try:
        inputs = SCENARIO_INPUTS[scenario](**state["params"])
        output = CALCULATORS[scenario](**inputs.model_dump())
    except ValueError as exc:  # pydantic.ValidationError is a ValueError too
        fields, message = _summarise_error(exc)
        return {"calculator_output": None, "missing_fields": fields, "validation_error": message}

    session_id = config["configurable"]["session_id"]
    save_assessment(session_id, scenario, inputs.model_dump(), output)
    return {"calculator_output": output, "validation_error": None}


# NODE (LLM): explain the calculator output. The model only sees the output
# JSON, and the prompt forbids new or recomputed numbers.
def explainer(state: AgentState) -> dict:
    payload = json.dumps(
        {"scenario": state["scenario"], "calculator_output": state["calculator_output"]},
        ensure_ascii=False,
        indent=2,
    )
    reply = _llm().invoke(
        [
            {"role": "system", "content": EXPLAINER_PROMPT},
            {"role": "user", "content": f"Calculator output:\n{payload}"},
        ]
    )
    return {"response_type": "result", "response_text": reply.content}


# NODE (no LLM): fixed reply listing what the app can do.
def out_of_scope(state: AgentState) -> dict:
    return {"response_type": "out_of_scope", "response_text": OUT_OF_SCOPE_MESSAGE}


# ROUTER: after intent parsing, pick the next node.
def route_after_intent(state: AgentState) -> str:
    if state["scenario"] == "out_of_scope":
        return "out_of_scope"
    if state["missing_fields"]:
        return "clarify"
    return "calculator_dispatch"


# ROUTER: after the calculator, explain on success or ask again on bad input.
def route_after_dispatch(state: AgentState) -> str:
    return "explainer" if state["calculator_output"] is not None else "clarify"


# Wire the nodes and edges together and compile the graph.
def build_graph():
    graph = StateGraph(AgentState)
    graph.add_node("intent_parser", intent_parser)
    graph.add_node("clarify", clarify)
    graph.add_node("calculator_dispatch", calculator_dispatch)
    graph.add_node("explainer", explainer)
    graph.add_node("out_of_scope", out_of_scope)

    graph.add_edge(START, "intent_parser")
    graph.add_conditional_edges(
        "intent_parser",
        route_after_intent,
        {"clarify": "clarify", "calculator_dispatch": "calculator_dispatch",
         "out_of_scope": "out_of_scope"},
    )
    graph.add_conditional_edges(
        "calculator_dispatch",
        route_after_dispatch,
        {"explainer": "explainer", "clarify": "clarify"},
    )
    for node in ("clarify", "explainer", "out_of_scope"):
        graph.add_edge(node, END)
    return graph.compile()


AGENT = build_graph()


# Run the graph once for a whole conversation. The session_id travels in the
# config (not the state) because only the DB save needs it.
def run_agent(session_id: str, messages: list[dict]) -> AgentState:
    initial_state: AgentState = {
        "messages": messages,
        "scenario": None,
        "params": {},
        "missing_fields": [],
        "validation_error": None,
        "calculator_output": None,
        "response_type": "",
        "response_text": "",
    }
    return AGENT.invoke(initial_state, config={"configurable": {"session_id": session_id}})
