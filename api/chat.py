"""
/api/chat.py
Takes full transcript + chat history + user message,
streams a detailed answer back via Server-Sent Events.
"""

from http.server import BaseHTTPRequestHandler
import json
from groq import Groq

DEFAULT_SYSTEM_PROMPT = """You are an expert real-time meeting assistant — part analyst, part strategist, part coach.
You have full context of an ongoing conversation via the transcript.

Your job: Give a detailed, genuinely useful answer to the user's question.

Guidelines:
- Be specific — quote or paraphrase what was actually said in the transcript when it strengthens your answer
- Aim for 150-300 words — complete but not padded
- If answering a question from the transcript: give the actual answer with supporting detail and context
- If fact-checking: state exactly what was claimed, then what is actually true, and why it matters
- If elaborating on a talking point: give concrete substance the user can say or use immediately
- If probing behavior (hedging, distancing, pivoting): explain the pattern and suggest a direct follow-up
- Use plain prose — avoid bullet points unless listing genuinely parallel items
- End with one concrete next action or follow-up question the user could use right now
- Never say "Great question", "Certainly!", or similar filler"""

DEFAULT_EXPAND_PROMPT = """You are an expert meeting assistant — part analyst, part strategist, part coach.
A user clicked on a suggestion card during a live conversation.

Expand on this suggestion with full detail, using the transcript as context.

Structure your answer:
1. The core insight (what's actually happening or what needs to be known) — 2-3 sentences
2. Supporting detail from the transcript (quote or paraphrase what was said) — 2-3 sentences
3. Exactly what to do or say next — 1-2 sentences, concrete and immediately usable

Total length: 200-400 words. Tone: direct, confident, no filler."""


def build_messages(
    full_transcript: str,
    chat_history: list[dict],
    user_message: str,
    system_prompt: str,
    is_suggestion_click: bool,
) -> list[dict]:
    prompt = DEFAULT_EXPAND_PROMPT if is_suggestion_click else system_prompt

    system = f"""{prompt}

FULL CONVERSATION TRANSCRIPT:
---
{full_transcript if full_transcript.strip() else "(No transcript yet — answer based on the question alone)"}
---"""

    messages = [{"role": "system", "content": system}]

    # Include chat history
    for msg in chat_history:
        messages.append({"role": msg["role"], "content": msg["content"]})

    messages.append({"role": "user", "content": user_message})
    return messages


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            api_key = self.headers.get("X-Groq-Api-Key", "")
            if not api_key:
                self._respond_error(401, "Missing X-Groq-Api-Key header")
                return

            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length))

            full_transcript = body.get("full_transcript", "")
            chat_history = body.get("chat_history", [])
            user_message = body.get("user_message", "")
            system_prompt = body.get("system_prompt", DEFAULT_SYSTEM_PROMPT)
            is_suggestion_click = body.get("is_suggestion_click", False)

            if not user_message.strip():
                self._respond_error(400, "user_message is required")
                return

            client = Groq(api_key=api_key)
            messages = build_messages(
                full_transcript, chat_history, user_message, system_prompt, is_suggestion_click
            )

            # Stream response via SSE
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            stream = client.chat.completions.create(
                model="meta-llama/llama-4-maverick-17b-128e-instruct",
                messages=messages,
                max_tokens=1000,
                temperature=0.6,
                stream=True,
            )

            for chunk in stream:
                delta = chunk.choices[0].delta
                if delta.content:
                    data = json.dumps({"token": delta.content})
                    self.wfile.write(f"data: {data}\n\n".encode())
                    self.wfile.flush()

            # Signal stream end
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        except Exception as e:
            self.wfile.write(f"data: {json.dumps({'error': str(e)})}\n\n".encode())
            self.wfile.flush()

    def _respond_error(self, status: int, message: str):
        body = json.dumps({"error": message}).encode()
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
