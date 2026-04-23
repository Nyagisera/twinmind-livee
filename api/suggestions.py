"""
/api/suggestions.py
Takes recent transcript + pre-analyzed conversation state,
returns exactly 3 fresh suggestions as JSON.

Two-pass approach:
  Pass 1 (analyze.py): Fast structured analysis — conversation phase, behavioral signals,
                        power dynamics, unanswered questions, active commitments.
  Pass 2 (this file):  Uses that rich context to generate hyper-specific suggestions.
"""

from http.server import BaseHTTPRequestHandler
import json
import concurrent.futures
from groq import Groq
from analyze import analyze_conversation

DEFAULT_PROMPT = """You are an expert real-time meeting copilot trained in forensic interviewing,
cognitive psychology, and sociolinguistics. A live conversation is in progress.

You have been given:
1. The recent transcript (last few minutes)
2. A structured analysis of the conversation state

Your job: generate exactly 3 suggestions to help the listener RIGHT NOW.

━━━ SUGGESTION TYPES ━━━

Choose from these types — pick what actually fits the moment:

ANSWER         → A direct answer to a question that was just asked. Include the actual answer, not a pointer to one.
QUESTION       → A sharp question worth asking RIGHT NOW. Should feel inevitable given what was just said.
TALKING_POINT  → A concrete fact, angle, or insight worth raising. Must add new information, not restate what was said.
FACT_CHECK     → Verify or push back on a bold claim. State what was claimed AND what is actually true/contested.
CLARIFICATION  → Expand something vague, assumed, or undefined. Explain what they probably meant and what's missing.
PROBE          → A follow-up that exposes hedging, distancing language, or an unanswered question. Forensic in nature.
COMMITMENT     → Surface a commitment just made and what it implies. Useful for accountability.
REBALANCE      → Suggest a power rebalance — e.g. "You've been answering all the questions, time to ask one."

━━━ PHASE-BASED RULES ━━━

Use the conversation phase to weight suggestion types:
- opening       → QUESTION (open, rapport-building), TALKING_POINT (shared context)
- exploration   → QUESTION (deepen), CLARIFICATION (define terms), FACT_CHECK (test claims)
- deep_account  → PROBE (expose hedging), FACT_CHECK (verify details), ANSWER (if question was asked)
- challenge     → PROBE (follow inconsistency), FACT_CHECK (settle disputed claim), REBALANCE
- commitment    → COMMITMENT (surface implications), QUESTION (confirm specifics), TALKING_POINT (add weight)
- closing       → COMMITMENT (lock in next steps), TALKING_POINT (anything missed), QUESTION (final clarification)

━━━ BEHAVIORAL SIGNAL RULES ━━━

React to detected behavioral signals:
- question_unanswered   → FIRST suggestion MUST be an ANSWER or PROBE
- hedging_detected      → Include a PROBE that calls out the vagueness directly
- distancing_language   → Include a PROBE about who specifically is accountable
- bold_claim            → Include a FACT_CHECK with the actual facts
- contradiction_possible → Include a PROBE that surfaces the inconsistency
- commitment_made       → Include a COMMITMENT card surfacing what was promised
- topic_pivot           → Include a REBALANCE or PROBE to redirect
- ambivalence           → Include a CLARIFICATION that names the real barrier
- cognitive_load_high   → Simpler, shorter suggestions — speaker is overwhelmed

━━━ QUALITY RULES ━━━

1. The "preview" MUST stand alone — reading it should give the user something they can immediately use or say
2. Quote the transcript directly in previews when it strengthens the suggestion — "They said X, which means..."
3. Never repeat these previous suggestions: {previous_titles}
4. Be hyper-specific — no generic meeting advice, ever
5. The last 2-3 sentences of the transcript carry the most weight — react to them first
6. Vary types — never give 3 suggestions of the same type

━━━ OUTPUT FORMAT ━━━

Return ONLY valid JSON — no markdown, no explanation, no extra text:
[
  {{"type": "ANSWER", "title": "Short title (max 8 words)", "preview": "1-2 sentence useful preview that stands alone"}},
  {{"type": "PROBE", "title": "Short title (max 8 words)", "preview": "1-2 sentence useful preview that stands alone"}},
  {{"type": "FACT_CHECK", "title": "Short title (max 8 words)", "preview": "1-2 sentence useful preview that stands alone"}}
]"""


def _strip_json_fences(raw: str) -> str:
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()


def get_suggestions(
    transcript_context: str,
    previous_titles: list[str],
    api_key: str,
    system_prompt: str = DEFAULT_PROMPT,
    conversation_state: dict | None = None,
) -> list[dict]:
    client = Groq(api_key=api_key)

    previous_str = ", ".join(f'"{t}"' for t in previous_titles) if previous_titles else "none"
    system = system_prompt.replace("{previous_titles}", previous_str)

    # Build state summary to inject into user message
    state_block = ""
    if conversation_state:
        signals = conversation_state.get("behavioral_signals", [])
        commitments = conversation_state.get("active_commitments", [])
        claims = conversation_state.get("key_claims", [])
        last_q = conversation_state.get("last_question")

        state_block = f"""
CONVERSATION STATE ANALYSIS:
- Phase: {conversation_state.get('phase', 'unknown')}
- Mode: {conversation_state.get('mode', 'unknown')}
- Urgency: {conversation_state.get('urgency', 'medium')}
- Power dynamic: {conversation_state.get('power_dynamic', 'unclear')}
- Behavioral signals detected: {', '.join(signals) if signals else 'none'}
- Last question asked: {last_q if last_q else 'none'}
- Active commitments: {'; '.join(commitments) if commitments else 'none'}
- Key claims made: {'; '.join(claims) if claims else 'none'}
"""

    user_message = f"""RECENT TRANSCRIPT (last few minutes — final sentences are most important):
---
{transcript_context}
---
{state_block}
Generate 3 suggestions based on what is happening right now. Use the conversation state to guide which types to pick."""

    response = client.chat.completions.create(
        model="meta-llama/llama-4-maverick-17b-128e-instruct",
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_message},
        ],
        max_tokens=700,
        temperature=0.65,
    )

    raw = _strip_json_fences(response.choices[0].message.content.strip())
    return json.loads(raw)


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            api_key = self.headers.get("X-Groq-Api-Key", "")
            if not api_key:
                self._respond(401, {"error": "Missing X-Groq-Api-Key header"})
                return

            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length))

            transcript_context = body.get("transcript_context", "")
            previous_titles = body.get("previous_titles", [])
            system_prompt = body.get("system_prompt", DEFAULT_PROMPT)

            if not transcript_context.strip():
                self._respond(400, {"error": "transcript_context is required"})
                return

            # Run analysis and suggestion generation in parallel where possible.
            # Analysis enriches suggestions but we don't block on it —
            # if it fails we fall back to suggestions without state.
            conversation_state = None
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(analyze_conversation, transcript_context, api_key)
                    # Give analysis 4s to complete before we proceed without it
                    conversation_state = future.result(timeout=4)
            except Exception:
                pass  # graceful degradation — suggestions still work without state

            suggestions = get_suggestions(
                transcript_context,
                previous_titles,
                api_key,
                system_prompt,
                conversation_state,
            )

            self._respond(200, {
                "suggestions": suggestions,
                "conversation_state": conversation_state,  # pass back to frontend for display
            })

        except json.JSONDecodeError as e:
            self._respond(500, {"error": f"Model returned invalid JSON: {e}"})
        except Exception as e:
            self._respond(500, {"error": str(e)})

    def _respond(self, status: int, data: dict):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Groq-Api-Key")
        self.end_headers()
