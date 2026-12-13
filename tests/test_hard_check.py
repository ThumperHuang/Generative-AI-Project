import unittest

from engine import hard_check


class TestHardCheck(unittest.TestCase):
    """測試 hard_check 硬規則檢查函式（不呼叫任何 API）。"""

    def setUp(self):
        """準備共用的測試規則。"""
        self.base_rules = {
            "min_chars": 400,
            "max_chars": 1000,
            "min_paragraphs": 4,
            "required_keywords": [],
        }

    def _make_paragraphs(self, lengths: list[int]) -> str:
        """產生指定各段字數且以空行分隔的測試文章。"""
        return "\n\n".join("測" * length for length in lengths)

    def test_too_few_chars(self):
        """情況 1：字數過少（含空白字元不列入字數計算）。"""
        draft = "\n\n".join(["測" * 50 + " " * 200 for _ in range(4)])
        issues = hard_check(draft, self.base_rules)
        self.assertEqual(len(issues), 1)
        self.assertIn("字數過少", issues[0])

    def test_too_many_chars(self):
        """情況 2：字數過多。"""
        draft = self._make_paragraphs([250, 250, 250, 251])
        issues = hard_check(draft, self.base_rules)
        self.assertEqual(len(issues), 1)
        self.assertIn("字數過多", issues[0])

    def test_insufficient_paragraphs(self):
        """情況 3：段落數不足（僅以空行分段）。"""
        draft = "\n".join(["測" * 150 for _ in range(3)])
        issues = hard_check(draft, self.base_rules)
        self.assertEqual(len(issues), 1)
        self.assertIn("段落數不足", issues[0])

    def test_missing_required_keywords(self):
        """情況 4：缺少必要關鍵字。"""
        rules = dict(self.base_rules)
        rules["required_keywords"] = ["專題", "反思"]
        draft = "專題" + self._make_paragraphs([120, 120, 120, 120])
        issues = hard_check(draft, rules)
        self.assertEqual(len(issues), 1)
        self.assertIn("反思", issues[0])

    def test_all_pass(self):
        """情況 5：全部符合硬規則時應回傳空清單。"""
        rules = dict(self.base_rules)
        rules["required_keywords"] = ["專題", "學習"]
        draft = (
            "我在專題過程中持續學習。\n\n"
            + self._make_paragraphs([120, 120, 120, 120])
        )
        issues = hard_check(draft, rules)
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main()
