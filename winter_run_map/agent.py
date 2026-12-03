"""Block 9: the running-route agent (Claude + tool use).

The rule: the model never draws a route. It talks to you, calls the tools
below, and can only recommend loops that plan_loop actually returned.
All the geometry lives in loops.py.
"""
import json
import os

import anthropic

from .tools import SYSTEM, TOOLS, Toolbox, sun_times  # noqa: F401  (re-exported for tests)

MODEL = os.environ.get("WRM_MODEL", "claude-sonnet-5-5")
MAX_TOOL_ROUNDS = 10


# ---- the agent loop -----------------------------------------------------------
class RunCoach:
    def __init__(self, client=None, toolbox=None, verbose=True):
        self.client = client or anthropic.Anthropic()
        self.tools = toolbox or Toolbox()
        self.messages = []
        self.verbose = verbose

    def _call(self):
        return self.client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            tools=TOOLS,
            messages=self.messages,
            output_config={"effort": "medium"},
            cache_control={"type": "ephemeral"},
            # if a safety classifier declines, the API retries on a fallback model in the same call
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def ask(self, text):
        self.messages.append({"role": "user", "content": text})
        for _ in range(MAX_TOOL_ROUNDS):
            r = self._call()
            # keep the full content (thinking + tool_use blocks) so the next turn stays valid
            self.messages.append({"role": "assistant", "content": r.content})
            if r.stop_reason == "refusal":
                return "Sorry, I can't help with that one."
            if r.stop_reason == "pause_turn":
                continue
            if r.stop_reason != "tool_use":
                text_out = "".join(b.text for b in r.content if b.type == "text")
                if r.stop_reason == "max_tokens":
                    text_out += "\n[cut off: answer was too long]"
                return text_out
            results = []
            for b in r.content:
                if b.type != "tool_use":
                    continue
                if self.verbose:
                    print(f"  · {b.name}({json.dumps(b.input)})")
                try:
                    out = self.tools.run(b.name, b.input)
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out)})
                except Exception as e:  # tell the model, let it recover or explain
                    results.append({"type": "tool_result", "tool_use_id": b.id,
                                    "content": f"Error: {e}", "is_error": True})
            self.messages.append({"role": "user", "content": results})
        return "I got stuck planning that. Try asking more simply (start point + km)."


def chat_cli(first=None):
    coach = RunCoach()
    print(f"Winter run coach ({MODEL}). Ctrl+C or blank line to quit.")
    q = first
    while True:
        if not q:
            try:
                q = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if not q:
                return
        try:
            print("\ncoach> " + coach.ask(q))
        except anthropic.AuthenticationError:
            print("That Anthropic API key was rejected. Check ANTHROPIC_API_KEY.")
            return
        except TypeError as e:
            if "authentication" not in str(e):
                raise
            print('No Anthropic API key found. In PowerShell:  $env:ANTHROPIC_API_KEY="sk-ant-..."\n'
                  "Get one at https://console.anthropic.com. (python run.py loop works without a key.)")
            return
        except anthropic.RateLimitError:
            print("Rate limited by the API. Wait a minute and try again.")
        except anthropic.APIConnectionError:
            print("Can't reach the Anthropic API. Check your connection.")
        except anthropic.APIStatusError as e:
            print(f"API error {e.status_code}: {e.message}")
        q = None
