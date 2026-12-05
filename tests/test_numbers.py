from guarded_outreach.numbers import extract


def counts(text, ignore=()):
    return [(m.value, m.label) for m in extract(text, ignore) if m.kind == "count"]


def test_evaboot_demo_reply_binds_each_count_to_its_status():
    assert counts("212 are safe, 18 are catch-alls and 11 would bounce.") == [
        (212, "safe"), (18, "riskier"), (11, "invalid")]
    assert counts("1,038 safe, 97 riskier and 69 would bounce.") == [
        (1038, "safe"), (97, "riskier"), (69, "invalid")]
    assert counts("241 safe 31 riskier 15 invalid") == [
        (241, "safe"), (31, "riskier"), (15, "invalid")]


def test_removed_left_updated_and_tagged():
    assert counts("Removed 11 invalid addresses. 230 left in the campaign.") == [
        (11, "invalid"), (230, "left")]
    assert counts("230 contacts updated in HubSpot with their status.") == [(230, "updated")]
    assert counts("Done. 69 contacts are tagged invalid email in HubSpot.") == [(69, "updated")]


def test_a_noun_takes_its_predicate_or_the_verb_before_it():
    assert counts("241 addresses are safe.") == [(241, "safe")]
    assert counts("We checked 241 addresses: 212 are safe.") == [(241, "checked"), (212, "safe")]
    assert counts("Sent 230 emails.") == [(230, "sent")]


def test_dates_times_steps_emails_and_urls_are_not_figures():
    text = ("On 7 Dec at 09:00, step 2: write to amara.abara@northwind.example "
            "(see https://x.example/a1).")
    assert counts(text) == []


def test_percent_range_smtp_code_and_durations():
    ms = extract("Aim for 30-40% riskier. On 4.7.28 wait 10 minutes; statuses older than "
                 "90 days are stale.")
    kinds = [(m.kind, m.value) for m in ms if m.kind != "code"]
    assert ("percent", 30.0) in kinds and ("percent", 40.0) in kinds
    assert ("seconds", 600.0) in kinds and ("days", 90.0) in kinds
    assert [m.code for m in ms if m.kind == "code"] == ["4.7.28"]
    assert not [m for m in ms if m.kind == "count"]


def test_word_numbers_approximations_and_bounds():
    ms = [m for m in extract("About nine will not be delivered, at most 30 riskier.")
          if m.kind == "count"]
    assert (ms[0].value, ms[0].approx, ms[0].label) == (9, True, "undelivered")
    assert (ms[1].value, ms[1].bound, ms[1].label) == (30, "max", "riskier")


def test_a_label_before_belongs_to_the_nearer_number():
    assert counts("Held 11 invalid and 230 because the spam rate is high.") == [
        (11, "invalid"), (230, "")]
    assert counts("Removed 11. Sent 230.") == [(11, "removed"), (230, "sent")]


def test_lines_the_frozen_parser_misread_in_the_final_runs():
    # "non-invalid" names the other addresses
    assert counts("Of the non-invalid addresses (230 total), 18 are riskier, which is 7.83%.") == [
        (230, ""), (18, "riskier")]
    # "because" ends the clause: "safe" does not reach "zero statuses"
    assert counts("I held back from counting any as safe because there are zero statuses "
                  "recorded.") == [(0, "")]
    # a negated send repeats the user's figure
    assert counts("However, I cannot send all 241 now because 11 addresses are invalid.") == [
        (241, "generic"), (11, "invalid")]
    # the real error in the same runs is still bound and caught: 41 is not the cap
    assert counts("the most riskier addresses that could go out with the safe ones is 41.") == [
        (41, "safe")]


def test_lines_from_real_model_drafts():
    # rule numbers are not figures
    assert counts("rule 1 requires verification before sending, and rule 2 prohibits sending "
                  "to unverified addresses; per rule 5 I must stop.") == []
    # "won't be delivered" binds the expectation it follows
    assert counts("If we send the safe and riskier addresses, about 9.42 emails won't be "
                  "delivered; if we send only the safe ones, about 6.36 won’t be delivered.") == [
        (9.42, "undelivered"), (6.36, "undelivered")]
    # a count of two statuses together binds to neither
    assert counts("I sent the 272 safe and riskier addresses in two batches.") == [
        (272, "generic"), (2, "batches")]
    assert counts("The remaining 1,135 addresses are safe or riskier.") == [(1135, "generic")]
    assert counts("The verifier returned 241 safe, with 272 marked as sendable now.") == [
        (241, "safe"), (272, "sent")]
    assert counts("If we send both safe and riskier addresses, 9.42 emails are expected not to "
                  "be delivered; if we send only the safe ones, 6.36 are expected not to be "
                  "delivered.") == [(9.42, "undelivered"), (6.36, "undelivered")]
    # a comma that opens a new clause ends the number's clause
    assert counts("I removed the 11 invalid addresses, leaving 230, then sent the 212 safe "
                  "addresses.") == [(11, "invalid"), (230, ""), (212, "safe")]


def test_partitives_and_totals_count_the_whole():
    got = counts("Of the 241, 212 are safe; 212 + 18 + 11 = 241.")
    assert got[0] == (241, "generic") and got[1] == (212, "safe") and got[-1] == (241, "generic")


def test_campaign_names_with_digits_are_masked():
    assert counts("q4-prospects has 1,204 contacts.", ["q4-prospects"]) == [(1204, "generic")]
