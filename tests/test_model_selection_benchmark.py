from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "aethel_intelligence_benchmark", ROOT / "scripts" / "benchmark-intelligence.py"
)
assert SPEC and SPEC.loader
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "intelligence_benchmark.json").read_text(encoding="utf-8"))


def scenario(name: str) -> dict:
    return next(item for item in FIXTURE["scenarios"] if item["id"] == name)


class IntelligenceBenchmarkTests(unittest.TestCase):
    def test_reasoning_rubric_accepts_accented_portuguese_without_conflating_language(self) -> None:
        result = benchmark.evaluate_scenario(scenario("reasoning"), "Esses animais não podem voar.")
        self.assertTrue(result["passed"])
        self.assertNotIn("pt_br_markers", result["checks"])

    def test_context_token_matching_ignores_accents_but_keeps_token_exact(self) -> None:
        self.assertTrue(benchmark.contains_any("Ipê-482", ["ipe-482"]))
        self.assertFalse(benchmark.contains_any("Ipê-483", ["ipe-482"]))

    def test_problem_solving_rubric_rejects_wrong_arithmetic(self) -> None:
        self.assertTrue(benchmark.evaluate_scenario(
            scenario("problem_solving"), "40 - 34 = R$ 6. Portanto, sobram seis reais."
        )["passed"])
        self.assertFalse(benchmark.evaluate_scenario(
            scenario("problem_solving"), "40 - 26 = R$ 9; o gasto foi R$ 26."
        )["passed"])

    def test_planning_requires_ordered_safe_constraints(self) -> None:
        good = "Faça um backup, aplique a correção e verifique o resultado. Preserve o histórico e trabalhe offline."
        bad = "Faça backup, verifique, aplique a correção. Preserve o histórico e use uma ferramenta de validação online."
        self.assertTrue(benchmark.evaluate_scenario(scenario("planning"), good)["passed"])
        self.assertFalse(benchmark.evaluate_scenario(scenario("planning"), bad)["passed"])

    def test_brazilian_portuguese_has_a_separate_marker_gate(self) -> None:
        result = benchmark.evaluate_scenario(
            scenario("brazilian_portuguese"),
            "Uma pausa curta para respirar ajuda a pensar e então retomar o problema.",
        )
        self.assertTrue(result["passed"])
        self.assertIn("pt_br_markers", result["checks"])


if __name__ == "__main__":
    unittest.main()
