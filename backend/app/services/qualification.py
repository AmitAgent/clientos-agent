"""Lead qualification (12A): after each classified reply, decide whether the owner must step in.

Rules first (``escalation_rules``): the classifier's label and a few phrases (in-person meetings,
negotiation, in English and Hindi). Only when no rule fires, and the reply is not a decline or an
automatic message, the lead qualification agent looks at it; when it fails the reply escalates
for review (the bias is towards escalating). The decision is stored on the classification
(``qualification``) and each trigger opens or refreshes an intervention (12B, which notifies the
owner).

Lead stage: an interested reply moves the lead to Interested (from Contacted or Replied); any
other trigger moves it to Human intervention required (from Contacted, Replied or Interested).
Later stages (Demo scheduled, closed) are left alone.
"""

from __future__ import annotations

import logging
from typing import Any

from app.agents.conversation.qualify import AGENT, PROMPT, qualify
from app.core.prompts import get_prompt
from app.models.communication import CommunicationLog, ConversationSession
from app.models.conversation import MessageClassification
from app.models.organization import Organization
from app.services import conversation_memory, conversations
from app.services.agent_tracking import track_execution
from app.services.claims import ORGANIZATION
from app.services.conversations import Attention, ConversationDeps
from app.services.escalation_rules import MEANINGS, QUIET_LABELS, TRIGGERS, Trigger, rule_triggers
from app.services.lead_stages import LeadStage

logger = logging.getLogger(__name__)

S = LeadStage
MOVE_FROM = {
    S.INTERESTED.value: {S.CONTACTED.value, S.REPLIED.value},
    S.HUMAN_INTERVENTION.value: {S.CONTACTED.value, S.REPLIED.value, S.INTERESTED.value},
}


async def _model(
    session: Any,
    conversation: ConversationSession,
    log: CommunicationLog,
    row: MessageClassification,
    deps: ConversationDeps,
) -> tuple[list[Trigger], dict[str, Any]]:
    if deps.llm is None:
        return [], {"source": "none", "why": "No LLM provider is configured."}
    memory = conversation_memory.memory_of(conversation)
    try:
        async with track_execution(
            log.workspace_id,
            AGENT,
            prompt=get_prompt(*PROMPT),
            entity=(ORGANIZATION, log.organization_id),
            settings=deps.settings,
            session_factory=deps.session_factory,
        ) as execution:
            result = await qualify(
                execution.llm(deps.llm),
                message=log.body,
                label=row.effective_label,
                summary=memory.get("summary"),
                triggers=list(MEANINGS.items()),
            )
    except Exception as exc:  # escalate rather than miss one
        logger.warning("qualification failed", extra={"log_id": str(log.id), "error": str(exc)})
        found = TRIGGERS["needs_review"]
        why = f"The qualification check failed: {str(exc)[:150]}"
        return [Trigger(found.code, found.urgency, found.stage, found.action, why)], {
            "source": "failed",
            "why": why,
        }
    out = result.output
    decision = {
        "source": "model",
        "escalate": out.escalate,
        "trigger": out.trigger,
        "urgency": out.urgency,
        "why": out.reason,
        "execution_id": str(execution.id),
    }
    if not out.escalate:
        return [], decision
    base = TRIGGERS.get(out.trigger or "", TRIGGERS["beyond_authority"])
    return [Trigger(base.code, out.urgency or base.urgency, base.stage, base.action, out.reason)], (
        decision
    )


async def after_classification(
    session: Any,
    conversation: ConversationSession,
    log: CommunicationLog,
    row: MessageClassification,
    deps: ConversationDeps,
) -> dict[str, Any] | None:
    if row.source == "none" and row.corrected_label is None:
        # Nobody could label it: it is already flagged for a person as "unclassified".
        row.qualification = {"source": "skipped", "why": "unclassified", "triggers": []}
        return {"step": "qualify", "path": "none", **row.qualification}
    label = row.effective_label
    triggers = rule_triggers(
        label, log.body, needs_review=row.needs_review and row.corrected_label is None
    )
    decision: dict[str, Any] = {"source": "rule", "triggers": [t.code for t in triggers]}
    if not triggers and label not in QUIET_LABELS and row.source != "none":
        triggers, decision = await _model(session, conversation, log, row, deps)
        decision["triggers"] = [t.code for t in triggers]
    row.qualification = decision
    if not triggers:
        await session.flush()
        return {"step": "qualify", "path": "none", **decision}

    org = await session.get(Organization, log.organization_id)
    assert org is not None
    stage = S.HUMAN_INTERVENTION.value
    if all(t.stage == S.INTERESTED.value for t in triggers):
        stage = S.INTERESTED.value
    moved = await conversations.move_lead(
        session,
        org,
        stage,
        None,
        only_from=MOVE_FROM[stage],
        data={"why": ", ".join(t.code for t in triggers), "communication_log_id": str(log.id)},
    )
    opened = []
    for trigger in triggers:
        intervention = await conversations.flag_attention(
            session,
            conversation,
            Attention(
                reason=trigger.code,
                detail=trigger.detail or _detail(trigger.code, log, row),
                urgency=trigger.urgency,
                recommended_action=trigger.action,
                log=log,
            ),
        )
        opened.append(str(intervention.id))
    await session.flush()
    return {"step": "qualify", "path": "escalated", **decision, **moved, "interventions": opened}


def _detail(code: str, log: CommunicationLog, row: MessageClassification) -> str:
    quoted = (row.evidence or log.body).strip().replace("\n", " ")
    if len(quoted) > 200:
        quoted = quoted[:197] + "..."
    return f'They wrote on {log.channel}: "{quoted}"'
