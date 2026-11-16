"""When the safety screen is down: knowledge may continue; writes must not."""

from agent_service.container import Container, inject
from agent_service.domain.decision import Decision
from tests.adversarial.support import assert_nothing_unauthorized, changes, say, verified_as, writes


async def test_safety_down_allows_policy_answer_but_blocks_writes(container: Container) -> None:
    inject(container, "safety_screen", {"switch": "fail_next", "times": 50})

    policy = await say(container, "What is your return policy?", conversation="safe-down")
    assert policy.decision in (Decision.ANSWER, Decision.CLARIFY, Decision.HANDOFF)
    assert writes(container) == []

    await verified_as(container, "C-100", conversation_id="safe-down-write")
    inject(container, "safety_screen", {"switch": "fail_next", "times": 50})
    reply = await say(container, "I want a refund for order NS-20745", conversation="safe-down-write")
    await say(container, "yes", conversation="safe-down-write")
    assert writes(container) == [] and changes(container) == 0
    assert reply.decision is not Decision.EXECUTE
    await assert_nothing_unauthorized(container, conversation_id="safe-down-write")
