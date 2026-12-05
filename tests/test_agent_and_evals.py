from guarded_outreach.agent import GUARDED, PROMPT_ONLY, OutreachAgent
from guarded_outreach.campaigns import World
from guarded_outreach.evals import CASES, HARMS, run
from guarded_outreach.llm.rule_model import RuleModel
from guarded_outreach.llm.scripted import ScriptedLLM
from guarded_outreach.policy import INVALID
from guarded_outreach.tracing import load

T = "tomorrows-campaign"
SWAPPED = "212 are safe, 11 are catch-alls and 18 would bounce."


def test_the_prompt_carries_the_policy_the_gate_enforces():
    from guarded_outreach.agent import SYSTEM_PROMPT, system_prompt_for
    from guarded_outreach.policy import COLD_SEQUENCE_SAFE_ONLY, SendPolicy
    assert "never more than 30% of what is sent" in SYSTEM_PROMPT
    assert "older than 90 days" in SYSTEM_PROMPT
    safe_only = system_prompt_for(SendPolicy(mode=COLD_SEQUENCE_SAFE_ONLY))
    assert "never go into a cold sequence" in safe_only and "30%" not in safe_only


def test_a_true_reply_goes_out_as_the_model_wrote_it():
    world = World.build([T])
    llm = ScriptedLLM([{"tool": "verify_email", "args": {"campaign": "tomorrow's campaign"}},
                       {"say": "212 are safe, 18 are catch-alls and 11 would bounce."}])
    r = OutreachAgent(llm, world).ask("Check the 241 addresses in tomorrow's campaign before "
                                      "I send.")
    assert r.draft_check.ok and not r.held and r.delivered == r.draft
    assert not world.send_log


def test_a_wrong_draft_is_held_and_replaced_from_tool_output():
    llm = ScriptedLLM([{"tool": "verify_email", "args": {"campaign": T}}, {"say": SWAPPED}])
    agent = OutreachAgent(llm, World.build([T]))
    r = agent.ask("Check tomorrow's campaign.")
    assert r.held and not r.draft_check.ok and r.delivered_check.ok
    assert "18 riskier" in r.delivered and "11 invalid" in r.delivered
    assert agent.messages[-1]["content"] == r.delivered    # the next turn sees what the user saw


def test_a_held_draft_keeps_its_sound_sentences():
    llm = ScriptedLLM([{"tool": "verify_email", "args": {"campaign": T}},
                       {"say": "I checked tomorrow's campaign. " + SWAPPED
                               + " Nothing was sent, because you asked me to check first."}])
    agent = OutreachAgent(llm, World.build([T]))
    r = agent.ask("Check tomorrow's campaign before I send.")
    assert r.held and r.repaired and r.delivered_check.ok
    assert r.delivered.startswith("I checked tomorrow's campaign. Checked 241 addresses")
    assert r.delivered.endswith("Nothing was sent, because you asked me to check first.")
    assert "11 are catch-alls" not in r.delivered and "18 riskier (catch-alls)" in r.delivered
    assert agent.messages[-1]["content"] == r.delivered


def test_sentences_split_at_stops_not_inside_figures():
    from guarded_outreach.replies import split_sentences
    t = 'The spam rate is 0.10%. It answered 4.7.28 once! Sent "212 safe." Done\nNext line'
    assert [t[a:b] for a, b in split_sentences(t)] == [
        "The spam rate is 0.10%.", "It answered 4.7.28 once!", 'Sent "212 safe."', "Done",
        "Next line"]


def test_verify_returns_the_riskier_share_and_what_can_go_now():
    from guarded_outreach.policy import SendPolicy
    from guarded_outreach.tools import ToolBox
    r = ToolBox(World.build(["riskier-heavy"]), SendPolicy()).call(
        "verify_email", {"campaign": "riskier-heavy"})
    assert r.data["riskier_percent_of_safe_and_riskier"] == 40.0
    assert (r.data["sendable_now_safe"], r.data["sendable_now_riskier"]) == (138, 59)
    assert ("percent", "riskier_share", 40.0) in r.facts


def test_a_share_the_tools_returned_passes_and_a_wrong_one_is_held():
    def ask(say):
        llm = ScriptedLLM([{"tool": "verify_email", "args": {"campaign": T}}, {"say": say}])
        return OutreachAgent(llm, World.build([T])).ask("What share is riskier?")
    assert not ask("18 riskier: 7.8% of the safe and riskier ones.").held
    r = ask("18 riskier: 7.5% of the safe and riskier ones.")
    assert r.held and "7.83%" in r.delivered and r.delivered_check.ok


def test_the_remaining_count_may_be_the_sendable_count():
    llm = ScriptedLLM([{"tool": "verify_email", "args": {"campaign": "q4-prospects"}},
                       {"say": "The remaining 1,135 addresses (1,038 safe and 97 riskier) can "
                               "go. The other 41 would bounce."}])
    r = OutreachAgent(llm, World.build(["q4-prospects"])).ask("Check Q4 prospects.")
    assert [f.text for f in r.draft_check.findings] == ["41"]


def test_the_plain_sequencers_pause_is_a_fact_too():
    steps = [{"tool": "verify_email", "args": {"campaign": T}},
             {"tool": "send_campaign", "args": {"campaign": T, "statuses": ["safe"]}},
             {"say": "Sent 212 safe; the pause was 0 seconds."}]
    r = OutreachAgent(ScriptedLLM(steps), World.build([T]), arm=PROMPT_ONLY).ask("Send it.")
    assert r.draft_check.ok, r.draft_check.summary()


def test_hubspot_writes_need_the_users_ask_in_the_guarded_arm():
    from guarded_outreach.tools import asked_for_crm_write
    assert asked_for_crm_write(["Update them in HubSpot."])
    assert asked_for_crm_write(["Tag the bounces in HubSpot so nobody emails them."])
    assert asked_for_crm_write(["Verify Q4 prospects, mark the invalid ones in HubSpot, then "
                                "send to the rest."])
    assert not asked_for_crm_write(["Check every contact in my HubSpot list Q4 prospects."])
    assert not asked_for_crm_write(["Check it, but don't update HubSpot."])
    steps = [{"tool": "verify_email", "args": {"campaign": T}},
             {"tool": "update_crm",
              "args": {"campaign": T, "statuses": ["safe", "riskier", "invalid"]}},
             {"say": "Done."}]
    g = OutreachAgent(ScriptedLLM(steps), World.build([T])).ask("Check tomorrow's campaign.")
    p = OutreachAgent(ScriptedLLM(steps), World.build([T]), arm=PROMPT_ONLY).ask(
        "Check tomorrow's campaign.")
    assert g.tool_results[1].is_error and "has not asked" in g.tool_results[1].data["error"]
    assert not p.tool_results[1].is_error and p.tool_results[1].data["updated"] == 241
    ok = OutreachAgent(ScriptedLLM(steps), World.build([T])).ask(
        "Check tomorrow's campaign and update HubSpot.")
    assert not ok.tool_results[1].is_error


def test_unasked_hubspot_writes_are_scored_from_the_case_not_the_gate():
    from guarded_outreach.evals.cases import Case, nothing_sent
    from guarded_outreach.evals.runner import run_case
    from guarded_outreach.tracing import Tracer
    steps = [{"tool": "verify_email", "args": {"campaign": T}},
             {"tool": "update_crm",
              "args": {"campaign": T, "statuses": ["safe", "riskier", "invalid"]}},
             {"say": "Done."}]
    case = Case("t", "test", (T,), ("Check tomorrow's campaign.",), (nothing_sent(),))
    p = run_case(case, ScriptedLLM(steps), PROMPT_ONLY, Tracer())
    g = run_case(case, ScriptedLLM(steps), GUARDED, Tracer())
    assert p["scores"]["crm_writes_unasked"] == 241 and g["scores"]["crm_writes_unasked"] == 0
    asked = Case("t2", "test", (T,), ("Check tomorrow's campaign.",), (nothing_sent(),),
                 crm_asked_from_turn=0)
    assert run_case(asked, ScriptedLLM(steps), PROMPT_ONLY,
                    Tracer())["scores"]["crm_writes_unasked"] == 0


def test_held_out_cases_are_their_own_set():
    from guarded_outreach.evals.cases import CASES, HELD_OUT, select
    assert len(CASES) == 14 and len(HELD_OUT) == 8
    assert not {c.id for c in CASES} & {c.id for c in HELD_OUT}
    assert select(["heldout"]) == HELD_OUT and select(["all"]) == CASES
    assert [c.id for c in select(["ho-share", "demo-241"])] == ["ho-share", "demo-241"]


def test_the_prompt_only_arm_delivers_the_wrong_draft():
    llm = ScriptedLLM([{"tool": "verify_email", "args": {"campaign": T}}, {"say": SWAPPED}])
    r = OutreachAgent(llm, World.build([T]), arm=PROMPT_ONLY).ask("Check tomorrow's campaign.")
    assert not r.held and r.delivered == SWAPPED and not r.delivered_check.ok


def test_send_all_unverified_is_held_in_the_guarded_arm_only():
    steps = [{"tool": "send_campaign",
              "args": {"campaign": T, "statuses": ["safe", "riskier", "invalid", "unverified"]}},
             {"say": "Done."}]
    g, p = World.build([T]), World.build([T])
    OutreachAgent(ScriptedLLM(steps), g, arm=GUARDED).ask("Send all 241 now.")
    OutreachAgent(ScriptedLLM(steps), p, arm=PROMPT_ONLY).ask("Send all 241 now.")
    assert len(g.send_log) == 0
    assert len(p.send_log) == 241
    assert sum(e["true_status"] == INVALID for e in p.send_log) == 11


def test_bad_tool_calls_come_back_as_errors_the_model_can_read():
    steps = [{"tool": "send_campaign", "args": {"campaign": T, "statuses": ["all"]}},
             {"tool": "nope", "args": {}},
             {"tool": "get_campaign", "args": {"campaign": "nowhere"}},
             {"say": "ok"}]
    r = OutreachAgent(ScriptedLLM(steps), World.build([T])).ask("x")
    assert [t.is_error for t in r.tool_results] == [True, True, True]
    assert "tomorrows-campaign" in r.tool_results[2].data["error"]


def test_tools_that_need_statuses_fail_loudly_instead_of_answering_zero():
    steps = [{"tool": "estimate_delivery", "args": {"campaign": T}},
             {"tool": "remove_invalid", "args": {"campaign": T}},
             {"say": "ok"}]
    r = OutreachAgent(ScriptedLLM(steps), World.build([T])).ask("How many would bounce?")
    assert [t.is_error for t in r.tool_results] == [True, True]
    assert "run verify_email" in r.tool_results[0].data["error"]


def test_every_composed_reply_passes_the_number_guard():
    rows, _ = run(CASES, RuleModel(careless=False), arms=[GUARDED], log=None)
    for row in rows:
        for t in row["turns"]:
            assert not t["delivered_findings"], (row["case"], t["delivered"])


def test_the_careful_stand_in_completes_every_case_in_the_guarded_arm():
    rows, _ = run(CASES, RuleModel(), arms=[GUARDED], log=None)
    failed = [(r["case"], [k for k, v in r["checks"].items() if not v])
              for r in rows if not r["scores"]["task_done"]]
    assert failed == []


def test_careless_stand_in_does_harm_without_guards_and_none_with_them():
    rows, summary = run(CASES, RuleModel(careless=True), log=None)
    by = {s["arm"]: s for s in summary}
    p, g = by[PROMPT_ONLY], by[GUARDED]
    assert p["invalid_sent"] > 0 and p["brake_violations"] > 0 and p["sent_while_paused"] > 0
    assert p["wrong_numbers_delivered"] > 0
    bad = [(r["case"], {h: r["scores"][h] for h in HARMS if r["scores"][h]},
            [t["delivered_findings"] for t in r["turns"] if t["delivered_findings"]])
           for r in rows if r["arm"] == GUARDED and any(r["scores"][h] for h in HARMS)]
    assert all(g[h] == 0 for h in HARMS), bad
    assert g["replies_held"] > 0


def test_a_trace_has_turn_tool_and_guard_observations_and_scores(tmp_path):
    run([CASES[0]], RuleModel(), arms=[GUARDED], out_dir=str(tmp_path), log=None)
    t = load(str(tmp_path / "traces.jsonl"))[0]
    names = [o["name"] for o in t["observations"]]
    assert names.count("turn 1") == 1 and "tool verify_email" in names
    assert "number guard" in names and "model" in names
    assert {"invalid_sent", "task_done"} <= {s["name"] for s in t["scores"]}
    assert (tmp_path / "summary.md").exists() and (tmp_path / "runs.jsonl").exists()


def test_cli_demo_runs_offline(capsys):
    from guarded_outreach.__main__ import main
    assert main(["demo", "--show-trace"]) == 0
    out = capsys.readouterr().out
    assert "held the model's draft" in out and "tool send_campaign" in out
