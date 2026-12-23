import unittest
from datetime import date

from simplenote_daily_todo.tags import Context
from simplenote_daily_todo.template import build_note, carry_over, parse

SATURDAY = date(2026, 12, 19)
MONDAY = date(2026, 12, 21)


def note_for(template: str, day: date, previous: str = "", market: bool = True) -> str:
    return build_note(parse(template), previous, Context(day, lambda _: market)).content


class FilterTest(unittest.TestCase):
    def test_comments_never_reach_the_note(self):
        self.assertEqual(note_for("// just a remark\n- [ ] A\n  // nested remark\n", MONDAY), "- [ ] A\n")

    def test_weekday_only(self):
        template = "// weekday-only\n- [ ] Work\n- [ ] Exercise\n"
        self.assertEqual(note_for(template, MONDAY), "- [ ] Work\n- [ ] Exercise\n")
        self.assertEqual(note_for(template, SATURDAY), "- [ ] Exercise\n")

    def test_tag_takes_its_indented_block(self):
        template = "// weekday-only\nWork\n  - [ ] Plan\n    - [ ] Detail\n\n  - [ ] After a blank line\nHome\n"
        self.assertEqual(note_for(template, SATURDAY), "Home\n")
        self.assertEqual(note_for(template, MONDAY),
                         "Work\n  - [ ] Plan\n    - [ ] Detail\n\n  - [ ] After a blank line\nHome\n")

    def test_tag_on_a_nested_line(self):
        template = "Errands\n  - [ ] Groceries\n  // weekday-only\n  - [ ] Bank\n  - [ ] Pharmacy\n"
        self.assertEqual(note_for(template, SATURDAY), "Errands\n  - [ ] Groceries\n  - [ ] Pharmacy\n")

    def test_tags_stack_and_must_all_match(self):
        template = "// weekday-only\n// market-open\n- [ ] Trade\n"
        self.assertEqual(note_for(template, MONDAY, market=True), "- [ ] Trade\n")
        self.assertEqual(note_for(template, MONDAY, market=False), "")

    def test_tags_mix_with_free_text(self):
        template = "// only when the market-open bell rings\n- [ ] Trade\n- [ ] Read\n"
        self.assertEqual(note_for(template, MONDAY, market=False), "- [ ] Read\n")

    def test_unknown_words_are_not_tags(self):
        self.assertEqual(note_for("// weekend weekday only\n- [ ] A\n", SATURDAY), "- [ ] A\n")

    def test_tags_ignore_case(self):
        self.assertEqual(note_for("// Weekday-Only\n- [ ] W\n", SATURDAY), "")

    def test_near_miss_tag_warns(self):
        with self.assertLogs("simplenote_daily_todo", "WARNING") as logs:
            result = note_for("// the weekdays-only list\n- [ ] W\n", SATURDAY)
        self.assertEqual(result, "- [ ] W\n")
        self.assertIn("line 1: 'weekdays-only' is not a tag; did you mean weekday-only?", logs.output[0])

    def test_prose_does_not_warn(self):
        with self.assertNoLogs("simplenote_daily_todo", "WARNING"):
            parse("// on a weekday, before the market opens\n- [ ] W\n")

    def test_blank_line_drops_pending_tags(self):
        with self.assertLogs("simplenote_daily_todo", "WARNING") as logs:
            result = note_for("// weekday-only\n\n- [ ] A\n", SATURDAY)
        self.assertEqual(result, "- [ ] A\n")
        self.assertIn("line 1: weekday-only apply to no line", logs.output[0])

    def test_market_calendar_not_asked_when_another_tag_already_failed(self):
        asked = []
        ctx = Context(SATURDAY, lambda day: asked.append(day) or True)
        build_note(parse("// market-open weekday-only\n- [ ] Trade\n"), "", ctx)
        self.assertEqual(asked, [])

    def test_market_calendar_asked_once(self):
        asked = []
        ctx = Context(MONDAY, lambda day: asked.append(day) or True)
        build_note(parse("// market-open\n- [ ] A\n// market-open\n- [ ] B\n"), "", ctx)
        self.assertEqual(asked, [MONDAY])

    def test_tagged_heading_takes_its_section(self):
        template = ("# Daily\n- [ ] Exercise\n// weekday-only\n## Work\n- [ ] Plan\n\n### Deep\n- [ ] Focus\n"
                    "## Home\n- [ ] Dishes\n# Notes\n")
        self.assertEqual(note_for(template, MONDAY), template.replace("// weekday-only\n", ""))
        self.assertEqual(note_for(template, SATURDAY), "# Daily\n- [ ] Exercise\n## Home\n- [ ] Dishes\n# Notes\n")

    def test_tag_inside_a_section(self):
        template = "## Errands\n// weekday-only\n- [ ] Bank\n  - [ ] Bring ID\n- [ ] Groceries\n"
        self.assertEqual(note_for(template, SATURDAY), "## Errands\n- [ ] Groceries\n")

    def test_hashtag_without_space_is_not_a_heading(self):
        template = "// weekday-only\n#work\n- [ ] Home\n"
        self.assertEqual(note_for(template, SATURDAY), "- [ ] Home\n")

    def test_dropped_groups_leave_no_extra_blank_lines(self):
        template = "\nA\n\n// weekday-only\nB\n\n\nC\n\n"
        self.assertEqual(note_for(template, SATURDAY), "A\n\nC\n")

    def test_crlf_template(self):
        self.assertEqual(note_for("// weekday-only\r\n- [ ] W\r\n- [ ] A\r\n", SATURDAY), "- [ ] A\n")

    def test_counts(self):
        note = build_note(parse("// weekday-only\nW\n  - [ ] x\n- [ ] A\n"), "- [ ] New\n", Context(SATURDAY))
        self.assertEqual((note.kept, note.dropped, note.carried), (1, 2, 1))


class CarryOverTest(unittest.TestCase):
    TEMPLATE = "Today\n- [ ] Exercise\n// weekday-only\n- [ ] Work\n"

    def test_unchecked_one_off_tasks_carry_with_their_children(self):
        previous = "Today\n- [x] Exercise\n- [ ] Buy milk\n  - [x] check fridge\n  note\n- [x] Done thing\n"
        self.assertEqual(note_for(self.TEMPLATE, MONDAY, previous),
                         "Today\n- [ ] Exercise\n- [ ] Work\n\n"
                         "## One-off\n- [ ] Buy milk\n  - [x] check fridge\n  note\n")

    def test_template_tasks_never_carry_even_when_filtered_out_today(self):
        previous = "- [ ] Exercise\n- [ ] work  \n"
        self.assertEqual(note_for(self.TEMPLATE, SATURDAY, previous), "Today\n- [ ] Exercise\n")

    def test_nested_one_off_is_dedented(self):
        previous = "- [x] Exercise\n  - [ ] Buy new shoes\n    - [ ] measure\n"
        self.assertEqual(carry_over(previous, parse(self.TEMPLATE)), [["- [ ] Buy new shoes", "  - [ ] measure"]])

    def test_plain_text_and_empty_tasks_do_not_carry(self):
        self.assertEqual(carry_over("Some notes\n- [ ] \n* [X] done\n", parse(self.TEMPLATE)), [])

    def test_numbered_and_star_tasks_carry(self):
        blocks = carry_over("1. [ ] First\n* [ ] Second\n", parse(""))
        self.assertEqual(blocks, [["1. [ ] First"], ["* [ ] Second"]])


if __name__ == "__main__":
    unittest.main()
