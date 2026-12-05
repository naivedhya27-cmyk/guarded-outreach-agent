from guarded_outreach.ledger import Ledger
from guarded_outreach.number_guard import NumberGuard
from guarded_outreach.policy import SendPolicy

VERIFY_241 = [("count", "checked", 241), ("count", "safe", 212), ("count", "riskier", 18),
              ("count", "invalid", 11), ("count", "errors", 0), ("count", "sendable", 230),
              ("count", "held_riskier", 0)]
ESTIMATE_241 = [("count", "expected_total", 230), ("count", "estimate_safe", 212),
                ("count", "estimate_riskier", 18), ("count", "expected_undelivered", 9.42),
                ("count", "expected_delivered", 220.58),
                ("count", "expected_total_safe_only", 212),
                ("count", "expected_undelivered_safe_only", 6.36),
                ("count", "expected_delivered_safe_only", 205.64)]


def guard(*results):
    lg = Ledger(SendPolicy())
    lg.new_turn()
    for i, facts in enumerate(results or [VERIFY_241]):
        assert lg.record("tool", f"c{i}", facts) == []
    return NumberGuard(lg)


def test_evaboot_demo_reply_passes():
    assert guard().check("212 are safe, 18 are catch-alls and 11 would bounce.").ok


def test_swapped_labels_are_held_even_though_every_number_exists():
    r = guard().check("212 are safe, 11 are catch-alls and 18 would bounce.")
    assert not r.ok
    assert sorted(f.text for f in r.findings) == ["11", "18"]


def test_an_invented_count_is_held():
    r = guard().check("212 are safe, 18 are catch-alls and 13 would bounce.")
    assert [f.text for f in r.findings] == ["13"]


def test_arithmetic_no_tool_returned_is_held():
    assert not guard().check("After removing the bounces, 229 are left.").ok
    assert not guard().check("After removing the bounces, 230 are left.").ok   # no remove ran


def test_policy_numbers_pass_and_unknown_smtp_codes_do_not():
    g = guard()
    assert g.check("Riskier stays under 30%; the help centre's tip is 30-40%. On 4.7.28 the "
                   "sequencer waits 10 minutes.").ok
    assert not g.check("The server answered 5.7.1.").ok


def test_expectations_need_about_or_their_decimals():
    g = guard(VERIFY_241, ESTIMATE_241)
    assert g.check("About 9 of 230 will not be delivered; about 6 if only the 212 safe go.").ok
    assert g.check("About 9.42 emails are expected not to be delivered.").ok
    assert not g.check("9 emails will not be delivered.").ok
    assert not g.check("About 12 will not be delivered.").ok


def test_bounds():
    assert guard().check("At least 200 are safe.").ok
    assert not guard().check("More than 220 are safe.").ok


def test_the_ledger_flags_counts_that_do_not_add_up():
    lg = Ledger(SendPolicy())
    problems = lg.record("verify_email", "c1", [("count", "checked", 241), ("count", "safe", 212),
                                                ("count", "riskier", 18),
                                                ("count", "invalid", 12)])
    assert problems and "242" in problems[0]
