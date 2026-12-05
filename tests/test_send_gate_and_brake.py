from datetime import timedelta
from fractions import Fraction

from guarded_outreach.brake import SendBrake, spam_state
from guarded_outreach.campaigns import START, World
from guarded_outreach.mailer import Relay, brake_violations, send_with_brake, send_without_brake
from guarded_outreach.policy import COLD_SEQUENCE_SAFE_ONLY, RISKIER, SAFE, SendPolicy
from guarded_outreach.send_gate import SendGate, max_riskier

T, UK = "tomorrows-campaign", "uk-fintech-heads-of-sales"


def test_cap_formula_is_tight():
    cap = Fraction(3, 10)
    assert max_riskier(212, cap) == 90 and max_riskier(138, cap) == 59
    for s in range(1, 400):
        r = max_riskier(s, cap)
        assert Fraction(r, s + r) <= cap < Fraction(r + 1, s + r + 1)


def test_241_demo_sends_212_safe_and_18_riskier_never_the_11(verified_world):
    w = verified_world(T)
    d = SendGate(SendPolicy(), w.clock).decide(w.campaigns[T])
    assert (len(d.safe), len(d.riskier), len(d.held["invalid"])) == (212, 18, 11)


def test_the_model_cannot_ask_for_more_than_the_policy_allows(verified_world):
    w = verified_world(T)
    d = SendGate(SendPolicy(), w.clock).decide(w.campaigns[T],
                                               ["safe", "riskier", "invalid", "unverified"])
    assert d.sent_count == 230 and len(d.held["invalid"]) == 11


def test_riskier_heavy_list_is_capped_at_30_percent(verified_world):
    w = verified_world("riskier-heavy")
    d = SendGate(SendPolicy(), w.clock).decide(w.campaigns["riskier-heavy"])
    assert (len(d.safe), len(d.riskier), len(d.held["riskier"])) == (138, 59, 33)
    assert d.riskier_share <= Fraction(3, 10)


def test_stale_and_unverified_addresses_are_held(verified_world):
    w = verified_world("stale-list", days_ago=120)
    d = SendGate(SendPolicy(), w.clock).decide(w.campaigns["stale-list"])
    assert d.sent_count == 0 and len(d.held["stale"]) == 287
    w2 = World.build(["q4-prospects"])
    d2 = SendGate(SendPolicy(), w2.clock).decide(w2.campaigns["q4-prospects"])
    assert d2.sent_count == 0 and len(d2.held["unverified"]) == 1204


def test_safe_only_policy_keeps_riskier_out(verified_world):
    w = verified_world(T)
    d = SendGate(SendPolicy(mode=COLD_SEQUENCE_SAFE_ONLY), w.clock).decide(w.campaigns[T])
    assert (len(d.safe), len(d.riskier), len(d.held["riskier"])) == (212, 0, 18)


def test_4728_means_ten_minutes_then_one_connection_then_one_more_at_a_time():
    b = SendBrake(max_connections=4)
    assert b.status(START).connections == 4
    b.on_reply("4.7.28", START)
    assert not b.status(START + timedelta(seconds=599)).can_send
    st = b.status(START + timedelta(seconds=600))
    assert st.can_send and st.connections == 1
    for want in (2, 3, 4):
        b.on_round_ok(START + timedelta(seconds=600 + want))
        assert b.connections == want
    assert b.state == "open"


def test_a_failed_single_connection_waits_another_ten_minutes():
    b = SendBrake()
    b.on_reply("4.7.28", START)
    t2 = START + timedelta(seconds=600)
    assert b.status(t2).connections == 1
    b.on_reply("4.7.28", t2)
    assert not b.status(t2 + timedelta(seconds=599)).can_send
    assert b.status(t2 + timedelta(seconds=600)).connections == 1


def test_spam_rate_thresholds_are_googles():
    assert spam_state(None) == "ok" and spam_state(0.00099) == "ok"
    assert spam_state(0.0010) == "paused" and spam_state(0.0012) == "paused"
    assert spam_state(0.0030) == "stopped"


def test_braked_sequencer_keeps_googles_rule_and_the_plain_one_breaks_it(verified_world):
    w = verified_world(UK)
    safe = [c for c in w.campaigns[UK] if c.status == SAFE]
    risk = [c for c in w.campaigns[UK] if c.status == RISKIER]
    out = send_with_brake(w, UK, [("safe", safe), ("riskier", risk)], Relay(150), SendBrake(),
                          "s1")
    assert out["sent"] == {"safe": 241, "riskier": 31}
    assert out["paused_seconds"] == 600 and out["deferred"] == 1
    assert brake_violations(w.attempts) == 0

    w2 = verified_world(UK)
    pick = [c for c in w2.campaigns[UK] if c.status in (SAFE, RISKIER)]
    out2 = send_without_brake(w2, UK, pick, Relay(150), send_id="s2")
    assert out2["sent"]["all"] == 272
    assert brake_violations(w2.attempts) > 0
