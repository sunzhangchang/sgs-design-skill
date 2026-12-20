from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from sgs_preflight.cli import main as cli_main
from sgs_preflight.index import load_config, load_index
from sgs_preflight.routing import build_context


class PreflightTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config(ROOT)
        cls.index = load_index(ROOT, cls.config)

    def context(
        self,
        query: str,
        task: str,
        stage: str = "auto",
        max_chars: int = 16000,
        max_chunks: int = 16,
    ):
        return build_context(
            config=self.config,
            index=self.index,
            query=query,
            requested_task=task,
            requested_stage=stage,
            max_chars=max_chars,
            max_chunks=max_chunks,
            search_chunks=6,
        )

    @staticmethod
    def keys(bundle) -> set[tuple[str, str]]:
        return {(item.chunk.path, item.chunk.heading) for item in bundle.selections}

    def test_idle_timing_route(self) -> None:
        bundle = self.context(
            "奇策能否在【无懈可击】响应窗口发动？出牌阶段限一次与空闲时间点",
            "review",
            "rules",
        )
        keys = self.keys(bundle)
        self.assertIn(("references/event-glossary.md", "Idle Timing Versus Frequency"), keys)
        self.assertIn("idle-frequency", bundle.matched_routes)
        self.assertFalse(any(path == "references/contest-evaluation.md" for path, _ in keys))

    def test_clan_support_route_avoids_approximate_noise(self) -> None:
        bundle = self.context(
            "设计太原王氏王济，宗族技中流，定位辅助且单挑有空间",
            "fresh-design",
            "play",
        )
        keys = self.keys(bundle)
        self.assertIn(("references/design-heuristics.md", "太原王氏: 中流"), keys)
        self.assertIn(("references/design-heuristics.md", "Support With Solo Play"), keys)
        self.assertFalse(any(path.startswith("references/mechanics/") for path, _ in keys))
        self.assertFalse(any(path == "references/naming-titles.md" for path, _ in keys))

    def test_virtual_card_route_is_specific(self) -> None:
        bundle = self.context(
            "检查视为使用一张明置手牌：虚拟牌与转化牌、牌名和花色点数",
            "review",
            "rules",
        )
        keys = self.keys(bundle)
        self.assertIn(("references/gamecard-operations.md", "视为"), keys)
        self.assertIn(("references/gamecard-operations.md", "将牌当A牌操作"), keys)
        self.assertIn(("references/value-glossary.md", "Card Points"), keys)
        self.assertNotIn(("references/value-glossary.md", "Distance"), keys)

    def test_cached_card_operation_terms_route_to_foundational_rules(self) -> None:
        bundle = self.context(
            "把失去过的牌扣置于武将牌上并移出游戏，之后操作所有这些牌",
            "review",
            "rules",
        )
        keys = self.keys(bundle)
        self.assertIn(
            ("references/gamecard-operations.md", "Movement And Core Operations"),
            keys,
        )
        self.assertIn(
            ("references/gamecard-operations.md", "Discard, Give, Gain, And Lose"),
            keys,
        )
        self.assertIn(("references/gamecard-operations.md", "Other Operations"), keys)
        self.assertIn(("references/zone-glossary.md", "Ownership And “A Character's Cards”"), keys)

    def test_extra_phase_boundaries_route_to_flow_rules(self) -> None:
        bundle = self.context(
            "额外阶段是否有阶段开始前和阶段结束后，阶段内效果如何结算",
            "review",
            "rules",
        )
        self.assertIn("flow", bundle.matched_routes)
        self.assertIn(
            ("references/flow-glossary.md", "Phases And Skipping"),
            self.keys(bundle),
        )

    def test_description_routes_do_not_load_unrelated_attribution(self) -> None:
        bundle = self.context(
            "前项无法执行时，并与然后分别如何继续",
            "review",
            "rules",
        )
        keys = self.keys(bundle)
        self.assertIn("description-sequence", bundle.matched_routes)
        self.assertIn(
            ("references/description-glossary.md", "Workspace Rule For “并/然后”"),
            keys,
        )
        self.assertNotIn(
            ("references/description-glossary.md", "User, Source, And Channel"),
            keys,
        )

    def test_identity_lord_hp_route_keeps_mode_scope(self) -> None:
        bundle = self.context(
            "身份局五人主公的体力上限如何计算",
            "review",
            "rules",
        )
        self.assertIn("identity-mode", bundle.matched_routes)
        self.assertIn(
            ("references/identity-card-environment.md", "Baseline Deck"),
            self.keys(bundle),
        )

    def test_intake_does_not_execute_design_routes(self) -> None:
        bundle = self.context(
            "吸收一篇新的机制评价文章，保留原文并处理冲突",
            "intake",
        )
        keys = self.keys(bundle)
        self.assertIn(("references/knowledge-intake.md", "Intake Contract"), keys)
        self.assertEqual([], bundle.matched_routes)
        self.assertFalse(any(path == "references/description-glossary.md" for path, _ in keys))

    def test_review_loads_relative_anchors_without_score_method(self) -> None:
        bundle = self.context("评审这组武将技能的人物契合与实际玩法", "review")
        keys = self.keys(bundle)
        self.assertIn(
            ("references/design-rating-calibration.md", "Relative Design Anchors"),
            keys,
        )
        self.assertFalse(any(path == "references/score-calibration-method.md" for path, _ in keys))

    def test_scored_contest_result_loads_score_method(self) -> None:
        bundle = self.context("吸收赛事结果表格并比较评分分布", "contest")
        self.assertIn("score-calibration", bundle.matched_routes)
        self.assertIn(
            ("references/score-calibration-method.md", "Scored Result Calibration"),
            self.keys(bundle),
        )
        self.assertIn(("references/contest-evaluation.md", "Read The Whole Sample"), self.keys(bundle))

    def test_explicit_blind_review_loads_independent_pass(self) -> None:
        bundle = self.context("先盲评再对照评委意见", "review")
        self.assertIn("blind-review-comparison", bundle.matched_routes)
        self.assertIn(
            ("references/score-calibration-method.md", "Blind First Pass"),
            self.keys(bundle),
        )

    def test_auto_classification(self) -> None:
        intake = self.context("吸收新的规则资料并保留原文", "auto", "auto")
        review = self.context("检查这个技能的时机是否合法", "auto", "auto")
        scored_review = self.context("给这套武将技能评分并说明依据", "auto", "auto")
        contest = self.context("评委意见和比赛评分", "auto", "auto")
        rules = self.context("每回合限一次是否等于发动时机", "auto", "auto")
        self.assertEqual("intake", intake.task)
        self.assertEqual("review", review.task)
        self.assertEqual("rules", review.stage)
        self.assertEqual("review", scored_review.task)
        self.assertEqual("evaluation", scored_review.stage)
        self.assertIn("score-calibration", scored_review.matched_routes)
        self.assertEqual("contest", contest.task)
        self.assertEqual("rules", rules.task)

    def test_rule_answer_routes_only_foundation_and_touched_rules(self) -> None:
        bundle = self.context(
            "每回合限一次期间，是否能在无懈可击响应窗口发动",
            "rules",
        )
        keys = self.keys(bundle)
        self.assertIn(("references/rules-priority.md", "Authority Order"), keys)
        self.assertIn(("references/event-glossary.md", "Idle Timing Versus Frequency"), keys)
        self.assertFalse(any("design-evaluation-framework.md" in path for path, _ in keys))
        self.assertFalse(any("design-heuristics.md" in path for path, _ in keys))

    def test_rule_answer_ignores_design_quality_routes(self) -> None:
        bundle = self.context("技能联动是否平衡，规则上能否这样结算", "rules")
        keys = self.keys(bundle)
        self.assertFalse(any("design-evaluation-framework.md" in path for path, _ in keys))
        self.assertFalse(any("design-heuristics.md" in path for path, _ in keys))

    def test_explicit_design_intent_beats_ambiguous_topic_terms(self) -> None:
        bundle = self.context(
            "为王济设计武将技能，兼顾联动和平衡，并给技能命名",
            "auto",
        )
        self.assertEqual("fresh-design", bundle.task)

    def test_required_core_and_routes_never_dropped_by_budget(self) -> None:
        bundle = self.context(
            "检查虚拟牌和时机响应窗口",
            "review",
            "rules",
            max_chars=500,
            max_chunks=2,
        )
        keys = self.keys(bundle)
        self.assertIn(("references/rules-priority.md", "Authority Order"), keys)
        self.assertIn(("references/gamecard-operations.md", "视为"), keys)
        self.assertIn(("references/event-glossary.md", "Core Terms"), keys)
        self.assertTrue(bundle.omitted)
        self.assertTrue(all(item["source"] not in {"core", "route"} for item in bundle.omitted))
        self.assertTrue(all(not chunk["truncated"] for chunk in bundle.as_dict(include_content=False)["chunks"]))
        self.assertFalse(bundle.as_dict(include_content=False)["coverage"]["complete"])
        self.assertIn("## Omitted Sections", bundle.as_markdown(plan_only=True))

    def test_rules_stage_includes_rule_premise_consistency(self) -> None:
        bundle = self.context(
            "设计一个使用武将牌旁牌的技能，检查区域、所有权和授权",
            "fresh-design",
            "rules",
            max_chars=20000,
            max_chunks=20,
        )
        self.assertIn(
            ("references/rules-priority.md", "Rule-Premise Consistency"),
            self.keys(bundle),
        )

    def test_cli_json_protocol(self) -> None:
        output = StringIO()
        with redirect_stdout(output):
            result = cli_main(
                [
                    "--root",
                    str(ROOT),
                    "context",
                    "--task",
                    "review",
                    "--stage",
                    "rules",
                    "--query",
                    "空闲时间点",
                    "--plan-only",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(0, result)
        payload = json.loads(output.getvalue())
        self.assertEqual(1, payload["protocol_version"])
        self.assertEqual("review", payload["task"])
        self.assertEqual("memory", payload["index"]["mode"])
        self.assertGreater(payload["index"]["chunks"], 0)
        self.assertTrue(payload["chunks"])
        self.assertIn("coverage", payload)

    def test_concurrent_in_memory_index_loads(self) -> None:
        def open_index(_: int):
            return load_index(ROOT, self.config)

        with ThreadPoolExecutor(max_workers=4) as executor:
            indices = list(executor.map(open_index, range(8)))
        self.assertTrue(all(index.chunk_count == indices[0].chunk_count for index in indices))
        self.assertGreater(indices[0].chunk_count, 0)

    def test_meta_conjunction_bing_does_not_false_trigger_sequence_route(self) -> None:
        design_bundle = self.context(
            "为王济设计武将技能，兼顾联动和平衡，并给技能命名",
            "fresh-design",
        )
        review_bundle = self.context(
            "评审这套技能的强度与人物契合，给出修改建议并说明理由，并给出修改方案",
            "review",
            "evaluation",
        )
        skill_clauses = [
            "出牌阶段限一次，你可以弃置一张牌并摸两张牌。",
            "弃置其余牌并保留一张",
            "摸两张牌并给出一张",
            "观看手牌并处理",
            "展示手牌并检查点数",
            "弃置一张牌并比较点数",
        ]
        self.assertNotIn("description-sequence", design_bundle.matched_routes)
        self.assertNotIn("description-sequence", review_bundle.matched_routes)
        for clause in skill_clauses:
            skill_bundle = self.context(clause, "review", "rules")
            self.assertIn("description-sequence", skill_bundle.matched_routes, clause)

    def test_quantifier_patterns_match_virtual_transform_and_hp_recovery(self) -> None:
        bundle = self.context(
            "出牌阶段限一次，你可以将一张红色手牌当【杀】使用，并回复1点体力。",
            "review",
            "rules",
        )
        keys = self.keys(bundle)
        self.assertIn("virtual-transform", bundle.matched_routes)
        self.assertIn("value-hp", bundle.matched_routes)
        self.assertIn("description-sequence", bundle.matched_routes)
        self.assertIn(("references/gamecard-operations.md", "将牌当A牌操作"), keys)
        self.assertIn(("references/value-glossary.md", "HP, HP Value, And Maximum HP"), keys)
        self.assertIn(("references/description-glossary.md", "HP Loss, Damage, And Recovery"), keys)

    def test_review_of_ordinary_skill_keeps_evaluation_stage_and_anti_bias_guard(self) -> None:
        bundle = self.context(
            "评审这套技能：出牌阶段限一次，你可以弃置一张牌并令一名其他角色摸两张牌。",
            "review",
        )
        keys = self.keys(bundle)
        self.assertEqual([], bundle.omitted)
        self.assertIn(("references/design-evaluation-framework.md", "Evaluation Order"), keys)
        self.assertIn(("references/design-rating-calibration.md", "Relative Design Anchors"), keys)
        self.assertIn(("references/design-rating-calibration.md", "防止把个人偏好当成缺点"), keys)
        self.assertNotIn(("references/flow-glossary.md", "Dying, Death, And Kills"), keys)

    def test_naming_task_excludes_foundational_noise(self) -> None:
        bundle = self.context("给这个守城武将取几个技能名和称号", "auto", "auto")
        self.assertEqual("naming", bundle.task)
        self.assertTrue(bundle.selections)
        self.assertTrue(
            all(item.chunk.path == "references/naming-titles.md" for item in bundle.selections)
        )

    def test_named_special_mechanics_route_to_focused_slices(self) -> None:
        bundle = self.context("设计一个带护甲和拼点的使命技武将", "fresh-design", "play")
        keys = self.keys(bundle)
        self.assertIn("special-mechanism-hp", bundle.matched_routes)
        self.assertIn("special-mechanism-pindian", bundle.matched_routes)
        self.assertIn("special-mechanism-mission", bundle.matched_routes)
        self.assertIn(
            ("references/mechanics/damage-hp-and-tags.md", "残血开局 / 护甲 / 护盾 / 虚血"),
            keys,
        )
        self.assertNotIn(
            ("references/mechanics/damage-hp-and-tags.md", "额外牌面信息 / 应变标签"),
            keys,
        )
        self.assertIn(
            ("references/mechanics/social-choice-and-identity.md", "拼点"),
            keys,
        )
        self.assertIn(
            ("references/mechanics/concept-basics.md", "使命技 / 命运线"),
            keys,
        )
        by_key = {(item.chunk.path, item.chunk.heading): item.chunk.content for item in bundle.selections}
        self.assertIn("护甲", by_key[("references/mechanics/damage-hp-and-tags.md", "残血开局 / 护甲 / 护盾 / 虚血")])
        self.assertIn("拼点", by_key[("references/mechanics/social-choice-and-identity.md", "拼点")])
        self.assertIn("使命技", by_key[("references/mechanics/concept-basics.md", "使命技 / 命运线")])

    def test_fenced_code_headings_ignored_by_indexer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            (root / "references").mkdir()
            (root / "config" / "preflight.json").write_text(
                json.dumps({"documents": {}, "tasks": {}, "stages": {}, "routes": []}),
                encoding="utf-8",
            )
            (root / "references" / "sample.md").write_text(
                "# Sample Doc\n\n"
                "## Real Section\n\n"
                "```bash\n"
                "# Not A Heading\n"
                "## Also Not A Heading\n"
                "```\n\n"
                "Body text.\n",
                encoding="utf-8",
            )
            cfg = load_config(root)
            idx = load_index(root, cfg)
            headings = idx.all_headings("references/sample.md")
            self.assertEqual(["Sample Doc", "Real Section"], headings)

    def test_doctor_rejects_bad_regex_and_unknown_exclude_kind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            (root / "references").mkdir()
            (root / "references" / "doc.md").write_text(
                "# Doc\n\n## Sec\n\nText.\n", encoding="utf-8"
            )
            (root / "config" / "preflight.json").write_text(
                json.dumps(
                    {
                        "documents": {
                            "references/doc.md": {"kind": "foundational", "authority": 90, "tags": []}
                        },
                        "tasks": {
                            "rules": {"required": [], "exclude_kinds": ["nonexistent-kind"]}
                        },
                        "stages": {},
                        "routes": [
                            {
                                "id": "bad-regex",
                                "patterns": ["[unclosed"],
                                "targets": [{"path": "references/doc.md", "sections": ["Sec"]}],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            output = StringIO()
            with redirect_stdout(output):
                rc = cli_main(["--root", str(root), "doctor", "--format", "json"])
            self.assertEqual(1, rc)
            payload = json.loads(output.getvalue())
            messages = "\n".join(item["message"] for item in payload["findings"])
            self.assertIn("unknown kind", messages)
            self.assertIn("invalid regex", messages)

    def test_judgment_area_and_short_glossary_terms_preserve_recall(self) -> None:
        judgment_bundle = self.context("判定区里的牌算角色的牌吗？", "rules")
        judgment_keys = self.keys(judgment_bundle)
        self.assertIn("judgment-area", judgment_bundle.matched_routes)
        self.assertIn(("references/zone-glossary.md", "Judgment-Area Rules"), judgment_keys)
        self.assertIn(("references/zone-glossary.md", "Ownership And “A Character's Cards”"), judgment_keys)

        herocard_bundle = self.context("武将牌", "rules")
        self.assertTrue(
            any(item.chunk.path == "references/herocard-operations.md" for item in herocard_bundle.selections)
        )

        trick_bundle = self.context("锦囊", "rules")
        self.assertTrue(
            any(item.chunk.path == "references/card-glossary.md" for item in trick_bundle.selections)
        )

        ordinary_design = self.context("这个武将适合三血还是四血？", "fresh-design")
        self.assertFalse(
            any(item.chunk.path == "references/herocard-operations.md" for item in ordinary_design.selections)
        )


if __name__ == "__main__":
    unittest.main()
