"""Theme tokens, content heights, and list order. No network."""

import unittest

from deskwidgets import theme
from deskwidgets.model import TaskList, order_lists


class ThemeTests(unittest.TestCase):
    def tearDown(self):
        theme.apply("light")

    def test_dark_tokens_and_the_ones_that_stay(self):
        theme.apply("dark")
        self.assertEqual(theme.current(), "dark")
        self.assertEqual(theme.CARD, "#1C1C1E")
        self.assertEqual(theme.TEXT, "#F5F5F7")
        self.assertEqual(theme.SECONDARY, "#98989D")
        self.assertEqual(theme.MUTED, "#6E6E73")
        self.assertEqual(theme.FAINT, "#48484A")
        self.assertEqual(theme.HAIRLINE, "#38383A")
        self.assertEqual(theme.HOVER, "#2C2C2E")
        self.assertEqual(theme.RED, "#FF453A")
        self.assertEqual(theme.BLUE, "#0A84FF")
        self.assertEqual(theme.TOAST, "#3A3A3C")
        self.assertEqual(theme.UNDO, "#64A9F5")
        self.assertEqual(theme.WHITE, "#FFFFFF")
        theme.apply("light")
        self.assertEqual(theme.CARD, "#FFFFFF")
        self.assertEqual(theme.TEXT, "#1D1D1F")
        self.assertEqual(theme.RED, "#E24B4A")
        self.assertEqual(theme.BLUE, "#378ADD")

    def test_more_glyph_is_the_fluent_icon(self):
        self.assertEqual(theme.MORE, "\uE712")

    def test_month_card_stays_between_288_and_560(self):
        self.assertEqual(theme.month_card_height(0), 288)
        self.assertEqual(theme.month_card_height(8), 288)
        self.assertEqual(theme.month_card_height(40), 320)
        self.assertEqual(theme.month_card_height(400), 560)
        self.assertEqual(theme.MONTH_MAX, 560)

    def test_todo_height_keeps_three_to_six_rows_plus_scroll_hint(self):
        self.assertEqual(theme.todo_rows(0), 3)
        self.assertEqual(theme.todo_rows(1), 3)
        self.assertEqual(theme.todo_rows(6), 6)
        self.assertEqual(theme.todo_rows(20), 6)
        self.assertEqual(theme.todo_card_height(0), 260)
        self.assertEqual(theme.todo_card_height(6), 410)
        self.assertEqual(theme.todo_card_height(12), 410 + theme.TODO_SCROLL_HINT)


class ListOrderTests(unittest.TestCase):
    def test_the_tasks_list_leads_and_the_rest_are_alphabetical(self):
        lists = [
            TaskList("b", "Shopping", False),
            TaskList("a", "Tasks", True),
            TaskList("c", "errands", False),
            TaskList("d", "Home", False),
        ]
        ordered = order_lists(lists)
        self.assertEqual([item.name for item in ordered], ["Tasks", "errands", "Home", "Shopping"])
