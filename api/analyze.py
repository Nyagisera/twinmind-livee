"""
/api/analyze.py
Pre-analysis pass: runs a fast structured analysis of the conversation
using detective/psychology frameworks before suggestion generation.

Returns a ConversationState JSON object that gets fed into suggestions.py
for much richer, context-aware suggestion generation.
"""

from http.server import BaseHTTPRequestHandler
import json
from groq import Groq

ANALYSIS_PROMPT = """You are an expert conversation analyst trained in forensic interviewing,
cognitive psychology, and sociolinguistics. Analyze this transcript and return a structured
JSON object describing the current state of the conversation.

Analyze for these signals:

1. CONVERSATION PHASE (what stage is this conversation in?)
   - opening: introductions, agenda-setting, rapport-building
   - exploration: broad questions, discovering information, mapping the territory
   - deep_account: detailed explanations, specifics being drawn out
   - challenge: pushback, disagreement, probing inconsistencies
   - commitment: decisions being made, next steps, agreements
   - closing: wrapping up, summarizing, farewells

2. CONVERSATION MODE (what kind of conversation is this?)
   - interview: one person extracting info from another
   - sales_pitch: someone pitching a product/service/idea
   - technical_discussion: problem-solving, debugging, specs
   - brainstorm: generative, ideation, open-ended
   - negotiation: competing interests, finding middle ground
   - status_update: reporting progress, metrics, blockers
   - casual: informal, relationship-building
   - unknown: cannot determine yet

3. BEHAVIORAL SIGNALS (what patterns are present in the last few sentences?)
   - question_unanswered: a direct question was asked but not directly answered
   - hedging_detected: vague qualifiers, "it depends", "generally speaking"
   - distancing_language: passive voice, vague subjects ("mistakes were made", "one could argue")
   - over_explanation: unusually long answer to a simple question (possible concealment)
   - topic_pivot: speaker changed subject without completing their answer
   - commitment_made: speaker made a specific promise or commitment
   - bold_claim: speaker stated something as definitive fact that may be contestable
   - contradiction_possible: current statement may conflict with earlier statements
   - ambivalence: "yes but" pattern, wanting something but resisting it
   - cognitive_load_high: short sentences, filler words, fragmented speech
   - none: no strong behavioral signals detected

4. POWER DYNAMIC
   - balanced: both participants contributing equally
   - listener_passive: listener is mostly answering, speaker is driving
   - listener_dominant: listener is asking most questions, in control
   - unclear

5. LAST QUESTION (extract the most recent question asked, if any)
   - The exact question text, or null if no recent question

6. ACTIVE COMMITMENTS (list any specific commitments/promises made in this conversation)
   - Array of short strings, or empty array

7. KEY CLAIMS (list any bold factual claims made that could be verified or challenged)
   - Array of short strings, or empty array

8. URGENCY LEVEL
   - high: something was just asked directly that needs an immediate response
   - medium: conversation is flowing, suggestions will add value
   - low: filler/transition moment, conversation is pausing

Return ONLY valid JSON with this exact structure — no markdown, no explanation:
{
  "phase": "exploration",
  "mode": "interview",
  "behavioral_signals": ["question_unanswered", "hedging_detected"],
  "power_dynamic": "listener_passive",
  "last_question": "What exactly happened with the Q3 numbers?",
  "active_commitments": ["deliver report by Friday", "loop in the design team"],
  "key_claims": ["revenue grew 40% YoY", "no layoffs planned"],
  "urgency": "high"
}"""


def analyze_conversation(transcript: str, api_key: str) -> dict:
    client = Groq(api_key=api_key)

    response = client.chat.completions.create(
        model="meta-llama/llama-4-maverick-17b-128e-instruct",
        messages=[
            {"role": "system", "content": ANALYSIS_PROMPT},
            {
                "role": "user",
                "content": f"TRANSCRIPT TO ANALYZE:\n---\n{transcript}\n---\n\nReturn the conversation state JSON.",
            },
        ],
        max_tokens=400,
        temperature=0.2,  # Low temp — we want consistent structured output
    )

    raw = response.choices[0].message.content.strip()

    # Strip markdown fences
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()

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

            transcript = body.get("transcript_context", "")
            if not transcript.strip():
                self._respond(400, {"error": "transcript_context is required"})
                return

            state = analyze_conversation(transcript, api_key)
            self._respond(200, {"state": state})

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
