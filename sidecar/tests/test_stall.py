from companion.connectors.base import activity
from companion.stall import Config, Tracker, error

CFG = Config(stall_seconds=20, prompt_multiplier=3, idle_seconds=8)


def req(tokens=0, phase="generating", **k):
    return {"id": "1", "model": "m", "phase": phase, "tokens": tokens, "prompt_tokens": None, "prompt_done": None, "max_tokens": None, **k}


def act(*r, **k):
    return activity(**{"models": ["m"], "requests": list(r), "sees_requests": True, "sees_tokens": True, **k})


def play(steps, cpu=80.0, gpu=None, gpu_expected=False, t=None):
    """steps: list of (time, activity). Returns every result."""
    t = t or Tracker()
    return [t.update(now, a, cpu, gpu, gpu_expected, CFG) for now, a in steps]


def test_idle():
    assert play([(0, act())])[0]["state"] == "idle"
    assert "No model" in play([(0, activity())])[0]["evidence"][0]


def test_generating_rate_and_count():
    r = play([(i, act(req(i * 10))) for i in range(6)])[-1]
    assert (r["state"], r["tokens"], r["tps"], r["elapsed"]) == ("generating", 50, 10.0, 5)


def test_stuck_when_tokens_stop_but_processor_is_busy():
    r = play([(i, act(req(42))) for i in range(0, 21)])
    assert r[19]["state"] == "generating" and r[20]["state"] == "stuck"
    assert "stayed at 42 for 20 seconds" in r[20]["evidence"][0] and "still busy" in r[20]["evidence"][1]
    assert r[20]["actions"] == ["wait", "unload", "restart"]


def test_recovers_when_tokens_resume():
    t = Tracker()
    play([(i, act(req(42))) for i in range(25)], t=t)
    assert play([(25, act(req(43)))], t=t)[0]["state"] == "generating"


def test_idle_processor_flags_sooner():
    r = play([(i, act(req(42))) for i in range(0, 9)], cpu=0.5)
    assert r[7]["state"] == "generating" and r[8]["state"] == "stuck"
    assert "near zero for 8 seconds" in r[8]["evidence"][0]


def test_slow_tokens_with_quiet_processor_are_not_stuck():
    assert all(x["state"] == "generating" for x in play([(i, act(req(i // 4))) for i in range(40)], cpu=1))


def test_long_prompt_gets_more_patience():
    r = play([(i, act(req(0, "prompt"))) for i in range(61)])
    assert r[59]["state"] == "prompt" and r[60]["state"] == "stuck"
    moving = play([(i, act(req(0, "prompt", prompt_done=i * 100))) for i in range(200)])
    assert moving[-1]["state"] == "prompt"


def test_unreadable_gpu_is_not_proof_of_idleness():
    steps = [(i, act(req(42))) for i in range(10)]
    assert play(steps, cpu=0, gpu=None, gpu_expected=True)[-1]["state"] == "generating"
    assert play(steps, cpu=0, gpu=95, gpu_expected=True)[-1]["state"] == "generating"
    assert play(steps, cpu=0, gpu=0, gpu_expected=True)[-1]["state"] == "stuck"


def test_backlog_is_flagged_and_explained():
    r = play([(i, act(req(i), queued=2, slots_total=1, slots_busy=1)) for i in range(21)])
    assert r[19]["state"] == "generating" and r[20]["state"] == "stuck"
    text = " ".join(r[20]["evidence"])
    assert "2 requests are waiting" in text and "backlog" in text and r[20]["actions"] == ["wait"]
    free = play([(i, act(req(i), queued=2, slots_total=2, slots_busy=1)) for i in range(30)])
    assert free[-1]["state"] == "generating"


def test_loading_then_stuck():
    a = activity(loading=["big"])
    assert play([(i, a) for i in range(100)])[-1]["state"] == "loading"      # busy disk or processor
    assert play([(i, a) for i in range(61)], cpu=0)[-1]["state"] == "stuck"


def test_inferred_work_is_labelled():
    r = play([(0, activity(models=["m"])), (3, activity(models=["m"]))])[-1]
    assert (r["state"], r["inferred"], r["elapsed"], r["tokens"]) == ("generating", True, 3, None)


def test_error():
    assert "still open" in error("No answer.", True)["evidence"][1]
