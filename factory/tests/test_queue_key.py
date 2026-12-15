"""queue_key: the one order for tracker items, with ids of both shapes (GitHub numbers and Jira-style keys), so a future
composite tracker can sort its merged lists by it."""
from __future__ import annotations

import unittest

from factory.ports import Item, ItemId, Priority, queue_key


def item(item_id: str, created_at: str, priority: Priority = Priority.NORMAL) -> Item:
	return Item(ItemId(item_id), "t", "", frozenset({"ready"}), frozenset(), True, True, "", created_at, priority)


class QueueKeyTest(unittest.TestCase):
	def order(self, *items: Item) -> list[str]:
		return [i.id for i in sorted(items, key=queue_key)]

	def test_priority_beats_age_across_trackers(self):
		jira_old, github_new_high = item("ABC-1", "2026-01-01T00:00:00Z"), item("40", "2026-06-01T00:00:00Z", Priority.HIGH)
		github_low = item("3", "2026-02-01T00:00:00Z", Priority.LOW)
		self.assertEqual(["40", "ABC-1", "3"], self.order(github_low, jira_old, github_new_high))

	def test_within_a_priority_the_oldest_comes_first_whichever_tracker_it_is_in(self):
		self.assertEqual(["ABC-9", "12", "ABC-2"], self.order(
			item("12", "2026-02-01T00:00:00Z"), item("ABC-2", "2026-03-01T00:00:00Z"), item("ABC-9", "2026-01-01T00:00:00Z")))

	def test_the_id_breaks_ties_and_numbers_count_by_value(self):
		same = "2026-01-01T00:00:00Z"
		self.assertEqual(["9", "10", "ABC-3"], self.order(item("ABC-3", same), item("10", same), item("9", same)))


if __name__ == "__main__":
	unittest.main()
