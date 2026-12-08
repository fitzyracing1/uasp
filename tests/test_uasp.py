import pytest

from uasp import (
    Evaluation, Seed, SeedEvaluator, SeedRegistry, SeedRouter,
    SeedRuntime, PermissionError,
)


def make_seed(seed_id="reasoning", permissions=()):
    return Seed(
        seed_id=seed_id,
        version="1.0.0",
        description="Structured reasoning and analysis",
        instructions=["Break the task into steps.", "Check assumptions."],
        tags=["reasoning", "analysis"],
        required_permissions=list(permissions),
    )


def test_register_and_get():
    registry = SeedRegistry()
    seed = make_seed()
    registry.register(seed)
    assert registry.get("reasoning") == seed


def test_duplicate_registration_rejected():
    registry = SeedRegistry()
    registry.register(make_seed())
    with pytest.raises(ValueError):
        registry.register(make_seed())


def test_router_recommends_matching_seed():
    registry = SeedRegistry()
    registry.register(make_seed())
    selected = SeedRouter(registry).recommend("reasoning analysis", limit=1)
    assert selected[0].seed_id == "reasoning"


def test_runtime_prepares_agent_instructions():
    registry = SeedRegistry()
    registry.register(make_seed())
    invocation = SeedRuntime(registry).prepare(
        agent_id="test-agent",
        task="Review a design",
        seed_ids=["reasoning"],
    )
    assert "SEED reasoning v1.0.0" in invocation.system_instructions
    assert invocation.agent_id == "test-agent"


def test_runtime_enforces_permissions():
    registry = SeedRegistry()
    registry.register(make_seed(permissions=["web_search"]))
    with pytest.raises(PermissionError):
        SeedRuntime(registry).prepare(
            agent_id="test-agent",
            task="Research",
            seed_ids=["reasoning"],
        )


def test_evaluator_average():
    evaluator = SeedEvaluator()
    evaluator.record(Evaluation("reasoning", "task-1", 0.8))
    evaluator.record(Evaluation("reasoning", "task-2", 1.0))
    assert evaluator.average_score("reasoning") == pytest.approx(0.9)
