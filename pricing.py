"""What the models cost and when DeepSeek's cheap hours are. Shared by app.py and notes.py,
so the queue, the ledger and the per-call waits all agree."""
from datetime import date, datetime, timedelta, timezone

PEAK_WINDOWS = [(1, 4), (6, 10)]  # UTC hours, Mon-Fri (DeepSeek peak pricing)
RATES = {  # $ per 1M tokens: (input, output)
    "deepseek-v4-pro": {"peak": (1.32, 3.96), "offpeak": (0.66, 1.98)},
    "deepseek-flash": {"peak": (0.30, 1.20), "offpeak": (0.15, 0.60)},
    # Anthropic's list prices, the same at any hour. The older ones stay so past costs still add up.
    "claude-fable-5-2": {"peak": (8.0, 40.0), "offpeak": (8.0, 40.0)},
    "claude-opus-5-5": {"peak": (4.0, 20.0), "offpeak": (4.0, 20.0)},
    "claude-sonnet-5-5": {"peak": (2.0, 10.0), "offpeak": (2.0, 10.0)},
    "claude-haiku-5-5": {"peak": (0.10, 0.50), "offpeak": (0.10, 0.50)},
    "claude-fable-5-1": {"peak": (10.0, 50.0), "offpeak": (10.0, 50.0)},
    "claude-opus-5": {"peak": (5.0, 25.0), "offpeak": (5.0, 25.0)},
    "claude-sonnet-5": {"peak": (2.0, 10.0), "offpeak": (2.0, 10.0)},
    "claude-haiku-4-5": {"peak": (1.0, 5.0), "offpeak": (1.0, 5.0)},
}
# Haiku 5.5 costs more once a prompt passes 100k tokens, and a lecture with its slides often does.
LONG_PROMPT = {"claude-haiku-5-5": (100_000, (0.50, 2.50))}
# Price changes already announced: model -> (from this day on, (input, output) at every hour).
LATER = {}


def provider_of(model):
    model = str(model or "")
    if model.startswith("claude-code"):
        return "claude-code"          # the CLI, paid for by the subscription
    return "anthropic" if model.startswith("claude") else "deepseek"


def price_known(model):
    """Whether the cost of this model is exact rather than an estimate."""
    return provider_of(model) == "claude-code" or model in RATES


def rate(model, offpeak, today=None):
    """(input, output) $ per 1M tokens. A model missing from the table is priced like the dearest
    one of its provider: an estimate that errs high never hides what was really spent."""
    if model in LATER and (today or datetime.now(timezone.utc).date()) >= LATER[model][0]:
        return LATER[model][1]
    if model in RATES:
        return RATES[model]["offpeak" if offpeak else "peak"]
    same = [r["peak"] for m, r in RATES.items() if provider_of(m) == provider_of(model)] or \
           [r["peak"] for r in RATES.values()]
    return max(same, key=lambda r: r[0] + r[1])


def cost_of(model, tin, tout, offpeak):
    if provider_of(model) == "claude-code":
        return 0.0
    r = rate(model, offpeak)
    if model in LONG_PROMPT and tin > LONG_PROMPT[model][0]:
        r = LONG_PROMPT[model][1]
    return round(tin / 1e6 * r[0] + tout / 1e6 * r[1], 4)


def is_offpeak(dt=None):
    dt = dt or datetime.now(timezone.utc)
    if dt.weekday() >= 5:
        return True
    h = dt.hour + dt.minute / 60
    return not any(a <= h < b for a, b in PEAK_WINDOWS)


def next_offpeak(dt=None):
    dt = dt or datetime.now(timezone.utc)
    probe = dt.replace(minute=0, second=0, microsecond=0)
    for _ in range(72):
        probe += timedelta(hours=1)
        if is_offpeak(probe):
            return probe
    return dt
