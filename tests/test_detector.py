from apdetecter.config import BehaviorConfig, Rule
from apdetecter.detector import Action, Detector, State

RULES = [
    Rule("全黑", ["black"], 3),
    Rule("凍結且靜音", ["frozen", "silent"], 8),
]


def make(**kw):
    return Detector(RULES, BehaviorConfig(**kw), ap_name="AP", fallback_name="備援")


def run(d, seq, start=0.0):
    """seq: [(active_set, program)]，每秒一筆。回傳所有事件。"""
    out = []
    for i, (active, program) in enumerate(seq):
        out += [(start + i, e) for e in d.step(start + i, active, program)]
    return out


def test_switch_after_rule_seconds():
    d = make()
    ev = run(d, [({"black"}, "AP")] * 3)
    assert ev == []  # 0,1,2 秒還不到 3 秒
    ev = d.step(3, {"black"}, "AP")
    assert ev[0].action == Action.TO_FALLBACK
    assert d.state == State.FALLBACK


def test_flicker_does_not_switch():
    d = make()
    seq = [({"black"}, "AP"), ({"black"}, "AP"), (set(), "AP")] * 5
    assert run(d, seq) == []


def test_combined_rule_needs_all():
    d = make()
    assert run(d, [({"frozen"}, "AP")] * 20) == []
    d = make()
    ev = run(d, [({"frozen", "silent"}, "AP")] * 9)
    assert [e.action for _, e in ev] == [Action.TO_FALLBACK]


def test_recover_and_return():
    d = make(recover_seconds=10)
    run(d, [({"black"}, "AP")] * 4)
    assert d.state == State.FALLBACK
    # 恢復 9 秒內不切回；中途又黑一下要重新計時
    ev = run(d, [(set(), "備援")] * 5 + [({"black"}, "備援")] + [(set(), "備援")] * 11, start=10)
    actions = [(t, e.action) for t, e in ev]
    assert actions == [(26, Action.TO_AP)]
    assert d.state == State.NORMAL


def test_no_auto_return_only_notifies_once():
    d = make(auto_return=False, recover_seconds=2)
    run(d, [({"black"}, "AP")] * 4)
    ev = run(d, [(set(), "備援")] * 11, start=10)
    assert [e.kind for _, e in ev] == ["recovered_waiting"]
    assert d.state == State.FALLBACK


def test_not_on_ap_does_not_switch():
    d = make()
    ev = run(d, [({"black"}, "片頭")] * 10)
    assert [e.kind for _, e in ev] == ["fault_off_air"]  # 只通知一次
    assert d.state == State.NORMAL


def test_manual_override_hands_back_control():
    d = make()
    run(d, [({"black"}, "AP")] * 4)
    ev = d.step(10, {"black"}, "其他畫面")
    assert ev[0].kind == "manual_override"
    assert d.state == State.NORMAL
    # 導播切回 AP，但 AP 仍是黑的：要重新累積 3 秒才會再切
    assert d.step(11, {"black"}, "AP") == []
    assert d.step(13, {"black"}, "AP") == []
    assert d.step(14, {"black"}, "AP")[0].action == Action.TO_FALLBACK


def test_unknown_program_waits_before_returning():
    d = make(recover_seconds=1)
    run(d, [({"black"}, "AP")] * 4)
    assert run(d, [(set(), None)] * 5, start=10) == []
    assert d.step(20, set(), "備援")[0].action == Action.TO_AP
