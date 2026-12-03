"""Offline tests for the Gemini agent: a scripted fake client, no network, no key."""
import unittest
from types import SimpleNamespace as NS

from google.genai import types

from winter_run_map import agent_gemini


def _resp(calls=(), text=None):
    parts = [types.Part(function_call=c) for c in calls] or [types.Part.from_text(text=text or "")]
    return NS(candidates=[NS(content=types.Content(role="model", parts=parts))],
              function_calls=list(calls) or None, text=text, prompt_feedback=None)


class FakeClient:
    def __init__(self, script, models=()):
        self.script, self.calls = list(script), []
        self.models = NS(generate_content=self._gen, list=lambda: [NS(name=n, supported_actions=["generateContent"]) for n in models])

    def _gen(self, model, contents, config):
        self.calls.append([c.model_copy(deep=True) for c in contents])
        return self.script.pop(0)


class FakeTools:
    def __init__(self):
        self.seen = []

    def run(self, name, args):
        self.seen.append((name, args))
        if args.get("km", 0) > 42:
            raise ValueError("km must be between 2 and 42")
        return {"loops": [{"id": "A", "km": 10.1}]}


class GeminiAgent(unittest.TestCase):
    def test_tool_round_trip(self):
        client = FakeClient([
            _resp([types.FunctionCall(id="c1", name="get_conditions", args={}),
                   types.FunctionCall(id="c2", name="plan_loop", args={"start": "MUN", "km": 10})]),
            _resp(text="Take loop A: 10.1 km."),
        ])
        tools = FakeTools()
        coach = agent_gemini.GeminiCoach(client=client, toolbox=tools, model="m", verbose=False)
        self.assertEqual(coach.ask("10k from MUN"), "Take loop A: 10.1 km.")
        self.assertEqual([n for n, _ in tools.seen], ["get_conditions", "plan_loop"])
        last = client.calls[1][-1]  # both results in ONE user turn, ids matched
        self.assertEqual(last.role, "user")
        self.assertEqual([(p.function_response.id, p.function_response.name) for p in last.parts],
                         [("c1", "get_conditions"), ("c2", "plan_loop")])
        self.assertEqual(last.parts[1].function_response.response, {"result": {"loops": [{"id": "A", "km": 10.1}]}})

    def test_tool_error_goes_back_to_model(self):
        client = FakeClient([
            _resp([types.FunctionCall(id="c1", name="plan_loop", args={"start": "MUN", "km": 100})]),
            _resp(text="100 km is too far."),
        ])
        coach = agent_gemini.GeminiCoach(client=client, toolbox=FakeTools(), model="m", verbose=False)
        self.assertEqual(coach.ask("100k"), "100 km is too far.")
        self.assertIn("error", client.calls[1][-1].parts[0].function_response.response)

    def test_blocked_or_empty_response(self):
        client = FakeClient([NS(candidates=[], function_calls=None, text=None, prompt_feedback=NS(block_reason="SAFETY"))])
        coach = agent_gemini.GeminiCoach(client=client, toolbox=FakeTools(), model="m", verbose=False)
        self.assertIn("SAFETY", coach.ask("x"))

    def test_pick_model_prefers_newest_stable_flash(self):
        names = ["models/gemini-2.5-flash", "models/gemini-3.5-flash", "models/gemini-3.8-flash-preview-05",
                 "models/gemini-3.8-flash-image", "models/gemini-3.5-pro", "models/gemini-3.5-flash-lite"]
        client = FakeClient([], models=names)
        self.assertEqual(agent_gemini.pick_model(client), "gemini-3.5-flash")

    def test_tool_schemas_are_valid_declarations(self):
        self.assertEqual([f.name for f in agent_gemini.TOOL.function_declarations],
                         ["get_conditions", "find_place", "plan_loop"])


if __name__ == "__main__":
    unittest.main()


class GeminiFallback(unittest.TestCase):
    def test_overloaded_model_falls_back_to_next(self):
        from google.genai import errors

        class Busy(FakeClient):
            def _gen(self, model, contents, config):
                self.calls.append(model)
                if model == "a":
                    raise errors.ServerError(503, {"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}})
                return _resp(text="ok from " + model)

        client = Busy([])
        coach = agent_gemini.GeminiCoach(client=client, toolbox=FakeTools(), model="a", verbose=False)
        coach.models = ["a", "b"]
        self.assertEqual(coach.ask("hi"), "ok from b")
        self.assertEqual(client.calls, ["a", "b"])
