from evals.judge import judge


class FakeAux:
    def __init__(self, *outputs):
        self.outputs, self.calls = list(outputs), []

    async def complete(self, system, prompt, max_tokens=2000):
        self.calls.append(max_tokens)
        return self.outputs.pop(0)


async def test_judge_retries_once_on_empty_output_with_enough_token_budget():
    llm = FakeAux("", '{"verdict": "pass", "score": 1.0, "reason": "ok"}')
    out = await judge(llm, ["q"], "a [tool:x:1]", "ref", [], ["tool:x:1"])
    assert out["verdict"] == "pass" and len(llm.calls) == 2 and min(llm.calls) >= 4000


async def test_judge_gives_up_after_two_unparseable_outputs():
    out = await judge(FakeAux("", "not json"), ["q"], "a", "ref", [], [])
    assert out["verdict"] == "fail" and "unparseable" in out["reason"]
