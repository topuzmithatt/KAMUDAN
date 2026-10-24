"""Unit tests for condition tree evaluation in education_conditions.py."""

from __future__ import annotations

import pytest
from kamudan.education_conditions import (
    ConditionNode,
    ConditionTree,
    EvaluationResult,
    NodeType,
)


def test_empty_all_of_and_any_of_never_produces_positive_result():
    """Empty ALL_OF or ANY_OF nodes must produce UNCERTAIN, never positive."""
    tree_all = ConditionTree(
        root=ConditionNode(
            node_id="root_all",
            node_type=NodeType.ALL_OF,
            children=[],
        )
    )
    res_all = tree_all.evaluate(user_codes={"3249"}, user_level="onlisans")
    assert res_all.status == EvaluationResult.UNCERTAIN
    assert "Boş koşul ağacı" in res_all.reason

    tree_any = ConditionTree(
        root=ConditionNode(
            node_id="root_any",
            node_type=NodeType.ANY_OF,
            children=[],
        )
    )
    res_any = tree_any.evaluate(user_codes={"3249"}, user_level="onlisans")
    assert res_any.status == EvaluationResult.UNCERTAIN


def test_unresolved_node_never_turns_positive():
    """UNRESOLVED nodes must evaluate to UNCERTAIN and propagate up."""
    tree = ConditionTree(
        root=ConditionNode(
            node_id="unres_node",
            node_type=NodeType.UNRESOLVED,
            raw_text="Özel şartlar tam olarak çözümlenemedi.",
        )
    )
    assert tree.has_unresolved_nodes() is True
    res = tree.evaluate(user_codes={"4531"}, user_level="lisans")
    assert res.status == EvaluationResult.UNCERTAIN
    assert "UNRESOLVED" in res.unresolved_reasons[0]


def test_unresolved_sibling_in_any_of_preserves_evidence_and_prevents_eslesiyor():
    """
    In ANY_OF, having a resolved matching child does NOT erase the unresolved evidence
    of a sibling, keeping the overall result UNCERTAIN (never ESLESIYOR).
    """
    child_leaf = ConditionNode(
        node_id="leaf_3249",
        node_type=NodeType.LEAF_CODE,
        code="3249",
    )
    child_unres = ConditionNode(
        node_id="leaf_unres",
        node_type=NodeType.UNRESOLVED,
        raw_text="Veya diğer ilgili bilişim programları...",
    )
    root = ConditionNode(
        node_id="root_any",
        node_type=NodeType.ANY_OF,
        children=[child_leaf, child_unres],
    )
    tree = ConditionTree(root=root)
    assert tree.has_unresolved_nodes() is True

    # User has code 3249, but sibling is UNRESOLVED -> result must be UNCERTAIN!
    res = tree.evaluate(user_codes={"3249"}, user_level="onlisans")
    assert res.status == EvaluationResult.UNCERTAIN
    assert "3249" in res.matched_codes
    assert len(res.unresolved_reasons) > 0


def test_duplicate_node_id_is_strictly_rejected():
    """Trees with duplicate node IDs must be rejected with ValueError."""
    node1 = ConditionNode(node_id="dup_id", node_type=NodeType.LEAF_CODE, code="2001")
    node2 = ConditionNode(node_id="dup_id", node_type=NodeType.LEAF_CODE, code="3001")
    root = ConditionNode(
        node_id="root",
        node_type=NodeType.ALL_OF,
        children=[node1, node2],
    )
    with pytest.raises(ValueError, match="Yinelenen düğüm kimliği"):
        ConditionTree(root=root)


def test_general_codes_match_same_level():
    """General codes 2001, 3001, 4001 match users of the same education level."""
    # 2001 -> ortaogretim
    tree_2001 = ConditionTree.leaf_code("2001", "ortaogretim")
    res_orta = tree_2001.evaluate(user_codes=set(), user_level="ortaogretim")
    assert res_orta.status == EvaluationResult.SATISFIED
    assert "2001" in res_orta.matched_codes

    # 3001 -> onlisans
    tree_3001 = ConditionTree.leaf_code("3001", "onlisans")
    res_onlis = tree_3001.evaluate(user_codes=set(), user_level="onlisans")
    assert res_onlis.status == EvaluationResult.SATISFIED
    assert "3001" in res_onlis.matched_codes

    # 4001 -> lisans
    tree_4001 = ConditionTree.leaf_code("4001", "lisans")
    res_lis = tree_4001.evaluate(user_codes=set(), user_level="lisans")
    assert res_lis.status == EvaluationResult.SATISFIED
    assert "4001" in res_lis.matched_codes
