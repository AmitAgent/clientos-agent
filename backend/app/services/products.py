"""Existing products that a campaign can introduce (product acquisition mode).

A campaign with no ``product_key`` sells custom software, as before. A campaign with one
introduces the finished product instead. Facts here must match
``knowledge/company/institute_os_capabilities.md``: change both together.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.campaign import Campaign, CampaignStatus, CampaignTarget
from app.models.organization import Organization


@dataclass(frozen=True)
class Product:
    key: str
    name: str
    # What a first message may offer: built and tested, needing no real-provider account.
    offer: tuple[str, ...]
    # Topics to ask the institute about. Never stated as facts about them.
    ask_about: tuple[str, ...]
    # Not built, or built only against test services: never promise these.
    do_not_offer: tuple[str, ...]
    # What to ask during a visit.
    visit_questions: tuple[str, ...]
    # What to show in a demonstration, in order. Only things in ``offer``.
    demo_steps: tuple[str, ...]
    # Handing a client over to the product, in order: (key, label). Keys are stored; keep them.
    onboarding_steps: tuple[tuple[str, str], ...]
    # Fixed text added to every first message, per language: what the product is, in the owner's
    # exact words, and how far it is. The model cannot change either.
    positioning: dict[str, str]
    pilot_status: dict[str, str]

    @property
    def status_line(self) -> dict[str, str]:
        return {k: f"{text} {self.pilot_status[k]}" for k, text in self.positioning.items()}


INSTITUTE_OS = Product(
    key="institute_os",
    name="Institute OS",
    offer=(
        "Institute OS records for students, guardians and admissions",
        "Institute OS fee structures, invoices, payment records and receipts",
        "Institute OS attendance marking, exams and marks",
        "Institute OS classes and sections for schools, courses and batches for coaching",
        "Institute OS read-only parent view of their child's receipts, attendance and notices",
    ),
    ask_about=(
        "student admissions",
        "fee collection",
        "attendance",
        "exam marks",
        "parent communication",
    ),
    do_not_offer=(
        "WhatsApp receipts, email notifications, AI content tools or YouTube (test services only)",
        "Online payment gateway, SMS, accounting integrations or a student portal (not confirmed)",
        "Savings, percentages, release dates or custom development",
    ),
    visit_questions=(
        "How are admissions and student records kept today?",
        "How do you track fees that are still pending?",
        "How are attendance and exam marks recorded?",
        "How do parents get receipts, attendance and notices?",
        "Which task takes the office the most time?",
        "How many students do you have this year, and may we note that you told us?",
        "Who decides on office software, and when would a demonstration suit them?",
        "May we send you messages on WhatsApp? Record the answer on the contact.",
    ),
    demo_steps=(
        "Use sample data only, never another institute's or this institute's real records",
        "Start with the task they said takes the most time",
        "Take an admission application through to an enrolled student with a guardian",
        "Show classes and sections for a school, or courses and batches for coaching",
        "Create an invoice, record a payment and open the receipt",
        "Mark attendance for one class or batch, then enter marks for one exam",
        "Open the read-only parent view of one child",
        "Agree the next step. The owner answers questions about price and availability",
    ),
    onboarding_steps=(
        ("owner_confirmed", "Account owner confirmed, with a working phone or email"),
        ("package_agreed", "Package and fees agreed in writing"),
        ("availability_confirmed", "What is available today confirmed with the institute"),
        ("structure_listed", "Classes and sections, or courses and batches, listed"),
        ("staff_access_decided", "Decided which staff roles need access"),
        ("institute_created", "Institute created in Institute OS"),
        ("owner_signed_in", "Owner signed in and set their own password"),
        ("records_entered", "Student records entered in Institute OS, never here"),
        ("training_done", "Office staff trained"),
        ("go_live_confirmed", "Institute confirmed it is using Institute OS"),
    ),
    positioning={
        "en": "Institute OS is an integrated digital management system for schools and coaching "
        "institutes.",
        "hi": "Institute OS स्कूलों और कोचिंग संस्थानों के लिए एक एकीकृत डिजिटल प्रबंधन प्रणाली है।",
    },
    pilot_status={
        "en": "It has been tested with demo data and is now preparing for its first real-institute "
        "pilot.",
        "hi": "इसका परीक्षण डेमो डेटा के साथ किया जा चुका है और अब हम किसी वास्तविक संस्थान में इसके "
        "पहले पायलट की तैयारी कर रहे हैं।",
    },
)

PRODUCTS: dict[str, Product] = {INSTITUTE_OS.key: INSTITUTE_OS}


def get_product(key: str) -> Product:
    product = PRODUCTS.get(key)
    if product is None:
        raise AppError("unknown_product", f"Unknown product '{key}'.", 422)
    return product


async def product_for(session: AsyncSession, org: Organization) -> Product | None:
    """The product this organization is a prospect for: it is in a product campaign that is not
    archived (also when skipped there, for example for lack of an email address)."""
    key = await session.scalar(
        select(Campaign.product_key)
        .join(CampaignTarget, CampaignTarget.campaign_id == Campaign.id)
        .where(
            Campaign.workspace_id == org.workspace_id,
            CampaignTarget.organization_id == org.id,
            Campaign.product_key.is_not(None),
            Campaign.status != CampaignStatus.ARCHIVED.value,
        )
        .limit(1)
    )
    return get_product(key) if key else None


def no_custom_software(product: Product) -> str:
    return (
        f"This is a prospect for {product.name}, an existing product: no custom software is "
        f"designed for it. Use its {product.name} campaign and the visit brief instead."
    )
