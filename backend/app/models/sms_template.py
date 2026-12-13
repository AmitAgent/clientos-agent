"""SMS content templates registered on DLT (17A).

The owner registers each template on their operator's DLT portal and records it here with the
id the portal gave (``dlt_template_id``). The body uses DLT's variable marker ``{#var#}``; a
message may go only when its text matches a ``registered`` template (``send_policy``,
``sms_template`` rule), with each variable at most ``VARIABLE_MAX`` characters.
"""

import re
import uuid
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin

VARIABLE = "{#var#}"
VARIABLE_MAX = 30


class SmsTemplateStatus(StrEnum):
    PENDING = "pending"  # submitted on the DLT portal, not approved yet
    REGISTERED = "registered"
    REJECTED = "rejected"


class SmsTemplate(TenantScopedMixin, Model):
    __tablename__ = "sms_templates"
    __table_args__ = (Index("ix_sms_templates_status", "workspace_id", "status"),)

    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_channels.id", ondelete="SET NULL"), default=None
    )
    name: Mapped[str] = mapped_column(String(100))
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(20), default="promotional")  # or service
    dlt_template_id: Mapped[str | None] = mapped_column(String(50), default=None)
    status: Mapped[str] = mapped_column(String(20), default=SmsTemplateStatus.PENDING.value)

    def pattern(self) -> re.Pattern[str]:
        parts = [re.escape(p) for p in self.body.strip().split(VARIABLE)]
        joined = f"(.{{1,{VARIABLE_MAX}}}?)".join(parts)
        return re.compile(rf"^{joined}$", re.DOTALL)

    def matches(self, text: str) -> bool:
        return bool(self.pattern().match(text.strip()))
