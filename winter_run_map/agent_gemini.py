"""Block 9 (Gemini version): the same route agent, on Google's Gemini API.

Free tier: get a key at https://aistudio.google.com/apikey, then
    $env:GEMINI_API_KEY="..."
    python run.py gemini "10k from MUN, flat, it's dark"

Same rule as the Claude agent: Gemini never draws a route. It only gets the
three tools in tools.py, never sees coordinates, and must describe loops that
plan_loop returned.
"""
import json
import os
import re

from google import genai
from google.genai import errors, types

from . import config
from .tools import SYSTEM, TOOLS, Toolbox

MAX_TOOL_ROUNDS = 10
_SKIP = re.compile(r"image|tts|audio|live|embedding|thinking|exp|learnlm|robotics|computer|omni")
MODEL_CACHE = config.DATA / "gemini_model.txt"


def rank_models(client):
    """Models to try, best first: WRM_GEMINI_MODEL if set, then plain 'flash' models
    this key can use - stable before preview (previews get pulled), newest first."""
    if os.environ.get("WRM_GEMINI_MODEL"):
        return [os.environ["WRM_GEMINI_MODEL"]]
    found = []
    for m in client.models.list():
        name = m.name.removeprefix("models/")
        actions = getattr(m, "supported_actions", None) or []
        if "flash" not in name or _SKIP.search(name) or (actions and "generateContent" not in actions):
            continue
        ver = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        if ver:
            found.append(("preview" not in name, float(ver.group(1)), "lite" not in name, name))
    return [n for *_, n in sorted(found, reverse=True)] or ["gemini-3.5-flash-lite"]


def pick_model(client):
    return rank_models(client)[0]


def working_models(client, probe_timeout_s=12, verbose=True):  # Gemini rejects deadlines < 10 s
    """Ranked models with a known-good one first. Free-tier keys can list models that are
    overloaded or closed to them, so ping candidates with a tiny request (once; the winner
    is remembered in data/gemini_model.txt)."""
    ranked = rank_models(client)
    cached = MODEL_CACHE.read_text().strip() if MODEL_CACHE.exists() else None
    if cached in ranked:
        return [cached] + [m for m in ranked if m != cached]
    if len(ranked) == 1:
        return ranked
    # separate client for the ping: short timeout, no retries, so a dead model fails fast
    # (keep the client itself referenced: if only .models survives, the client is garbage-collected
    # and its connection closed under us)
    probe_client = (genai.Client(http_options=types.HttpOptions(timeout=probe_timeout_s * 1000))
                    if isinstance(client, genai.Client) else client)
    quick = probe_client.models
    for m in ranked[:6]:
        try:
            quick.generate_content(model=m, contents="Reply OK")
            try:
                MODEL_CACHE.parent.mkdir(parents=True, exist_ok=True)
                MODEL_CACHE.write_text(m)
            except OSError:  # read-only host: just re-probe next cold start
                pass
            if verbose:
                print(f"  (Gemini: using {m})")
            return [m] + [x for x in ranked if x != m]
        except Exception as e:
            if verbose:
                print(f"  (Gemini: {m} not answering: {getattr(e, 'code', '') or type(e).__name__})")
    return ranked


TOOL = types.Tool(function_declarations=[
    types.FunctionDeclaration(name=t["name"], description=t["description"],
                              parameters_json_schema=t["input_schema"])
    for t in TOOLS
])


class GeminiCoach:
    def __init__(self, client=None, toolbox=None, model=None, verbose=True):
        self.client = client or genai.Client(http_options=types.HttpOptions(  # reads GEMINI_API_KEY
            timeout=90_000,  # ms
            retry_options=types.HttpRetryOptions(attempts=3, initial_delay=2, max_delay=15,
                                                 http_status_codes=[500, 502, 503, 504])))
        self.tools = toolbox or Toolbox()
        self.models = [model] if model else working_models(self.client, verbose=verbose)[:4]
        self.model = self.models[0]
        self.contents = []
        self.verbose = verbose
        self.config = types.GenerateContentConfig(
            system_instruction=SYSTEM,
            tools=[TOOL],
            # we run the loop ourselves, so every call goes through Toolbox.run's checks
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    def _generate(self):
        """Call the current model; if it stays overloaded or out of free quota, move to the next one."""
        while True:
            try:
                return self.client.models.generate_content(model=self.model, contents=self.contents, config=self.config)
            except (errors.ServerError, errors.ClientError) as e:
                busy = isinstance(e, errors.ServerError) or e.code in (404, 429)  # 404: closed to this key
                i = self.models.index(self.model)
                if not busy or i + 1 >= len(self.models):
                    raise
                if self.verbose:
                    print(f"  ({self.model} unavailable: {e.code}, switching to {self.models[i + 1]})")
                self.model = self.models[i + 1]
                try:
                    MODEL_CACHE.unlink(missing_ok=True)  # re-probe next time
                except OSError:
                    pass

    def ask(self, text):
        self.contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
        for _ in range(MAX_TOOL_ROUNDS):
            r = self._generate()
            cand = (r.candidates or [None])[0]
            if cand is None or cand.content is None:
                reason = getattr(getattr(r, "prompt_feedback", None), "block_reason", None)
                return f"Gemini returned nothing{f' (blocked: {reason})' if reason else ''}. Try rephrasing."
            self.contents.append(cand.content)  # keep the model's turn, function calls included
            calls = r.function_calls or []
            if not calls:
                return r.text or "(no answer)"
            parts = []
            for c in calls:
                if self.verbose:
                    print(f"  · {c.name}({json.dumps(c.args or {})})")
                try:
                    out = {"result": self.tools.run(c.name, dict(c.args or {}))}
                except Exception as e:  # tell the model, let it recover or explain
                    out = {"error": str(e)}
                parts.append(types.Part.from_function_response(name=c.name, response=out, id=c.id))
            # all results go back together, in one turn
            self.contents.append(types.Content(role="user", parts=parts))
        return "I got stuck planning that. Try asking more simply (start point + km)."


def chat_cli(first=None):
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        print("No Gemini key found. Get a free one at https://aistudio.google.com/apikey, then in PowerShell:\n"
              '  $env:GEMINI_API_KEY="your-key"\n'
              "(python run.py coach works with no key at all.)")
        return
    try:
        coach = GeminiCoach()
    except errors.APIError as e:
        print(f"Couldn't connect to Gemini: {e}")
        return
    print(f"Winter run coach on Gemini ({coach.model}). Blank line to quit.")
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
        except errors.ClientError as e:
            if e.code == 429:
                print("Free-tier rate limit hit. Wait a minute and try again.")
            elif e.code in (401, 403):
                print("Gemini rejected the key. Check GEMINI_API_KEY.")
                return
            elif e.code == 404:
                print(f"Model {coach.model} isn't available to this key. Set $env:WRM_GEMINI_MODEL to another one.")
                return
            else:
                print(f"Gemini error {e.code}: {e.message}")
        except errors.ServerError as e:
            print(f"Gemini is having trouble ({e.code}). Try again shortly.")
        q = None
