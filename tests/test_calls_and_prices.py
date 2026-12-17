"""What is sent to the model providers, and what it is recorded as costing."""
import pricing
import notes


class FakeClient:
    """Records what call() sends; replies with a small valid page."""
    def __init__(self):
        self.sent = []
        outer = self

        class Completions:
            def create(self, **kw):
                outer.sent.append(kw)
                msg = type("M", (), {"content": '{"ok": true}'})()
                choice = type("C", (), {"message": msg, "finish_reason": "stop"})()
                usage = type("U", (), {"prompt_tokens": 10, "completion_tokens": 5})()
                return type("R", (), {"choices": [choice], "usage": usage})()

        self.chat = type("Chat", (), {"completions": Completions()})()


def test_anthropic_requests_carry_no_temperature():
    # Claude Opus 5 and Sonnet 5 answer a request that sets one with a 400
    assert notes.PROVIDERS["anthropic"]["sampling"] is False
    client = FakeClient()
    notes.call(client, "claude-sonnet-5", "p", json_mode=False, sampling=False)
    assert "temperature" not in client.sent[-1]
    notes.call(client, "deepseek-v4-pro", "p", sampling=True)
    assert client.sent[-1]["temperature"] == 0.2


def test_only_a_real_401_counts_as_a_rejected_key():
    class AuthenticationError(Exception):
        status_code = 401
    assert notes.key_rejected(AuthenticationError("Error code: 401"))
    assert not notes.key_rejected(RuntimeError("the reply was cut off after 40123 in / 8401 out"))


def test_model_ids_and_prices():
    assert pricing.price_known("claude-haiku-4-5")
    assert not pricing.price_known("claude-haiku-4.5")        # never a real id
    assert pricing.cost_of("claude-code-opus", 10**6, 10**6, False) == 0.0
    # an unknown model is priced like the dearest of its provider, never cheaper
    assert pricing.cost_of("claude-new-model", 10**6, 0, True) == 10.0     # Fable 5.1's price
    assert pricing.cost_of("deepseek-v5", 10**6, 0, False) >= pricing.cost_of("deepseek-v4-pro", 10**6, 0, False)


def test_offpeak_windows():
    from datetime import datetime, timezone
    assert not pricing.is_offpeak(datetime(2026, 9, 24, 2, 30, tzinfo=timezone.utc))    # Thursday, peak
    assert pricing.is_offpeak(datetime(2026, 9, 24, 5, 0, tzinfo=timezone.utc))
    assert pricing.is_offpeak(datetime(2026, 9, 26, 2, 30, tzinfo=timezone.utc))        # Saturday
    assert pricing.next_offpeak(datetime(2026, 9, 24, 2, 30, tzinfo=timezone.utc)).hour == 4


def test_the_newest_claude_models_go_to_anthropic_at_their_own_price():
    for model in ("claude-opus-5-5", "claude-fable-5-1"):
        assert notes.provider_of(model) == "anthropic" == pricing.provider_of(model)
        assert pricing.price_known(model)
    assert pricing.rate("claude-opus-5-5", False) == (4.0, 20.0)
    assert pricing.rate("claude-fable-5-1", True) == (10.0, 50.0)


def test_gemini_is_no_longer_a_provider():
    assert "gemini" not in notes.PROVIDERS
    assert not any(m.startswith("gemini") for m in pricing.RATES)


def test_thinking_counts_as_output_when_left_out_of_completion_tokens(capsys):
    class Thinking(FakeClient):
        def __init__(self):
            super().__init__()
            make = self.chat.completions.create

            def create(**kw):
                r = make(**kw)
                r.usage = type("U", (), {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 1015})()
                return r
            self.chat.completions.create = create
    notes.call(Thinking(), "claude-opus-5-5", "p", json_mode=False, sampling=False, label="page")
    assert "10 in / 1005 out" in capsys.readouterr().out


def test_google_turning_down_a_key_counts_as_a_rejected_key():
    class BadRequestError(Exception):
        status_code = 400
    assert notes.key_rejected(BadRequestError("Error code: 400 - [{'error': {'code': 400, 'message': "
                                              "'Please pass a valid API key', 'status': 'INVALID_ARGUMENT'}}]"))
    assert not notes.key_rejected(BadRequestError("Error code: 400 - the request is too large"))
