"""Existing products that a campaign can introduce (product acquisition mode).

A campaign with no ``product_key`` sells custom software, as before. A campaign with one
introduces the finished product instead. Facts here must match
``knowledge/company/institute_os_capabilities.md``: change both together.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import AppError


@dataclass(frozen=True)
class Product:
    key: str
    name: str
    # What a first message may offer: built and tested, needing no real-provider account.
    offer: tuple[str, ...]
    # Topics to ask the institute about. Never stated as facts about them.
    ask_about: tuple[str, ...]
    # Fixed text added to every first message, per language. The model cannot change it.
    status_line: dict[str, str]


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
    status_line={
        "en": "Institute OS is newly developed and not yet in use at any institute. We will "
        "confirm what is available for you in a demonstration.",
        "hi": "Institute OS नया बना है और अभी किसी संस्थान में उपयोग में नहीं है। आपके लिए क्या "
        "उपलब्ध है, यह हम डेमो में बताएँगे।",
    },
)

PRODUCTS: dict[str, Product] = {INSTITUTE_OS.key: INSTITUTE_OS}


def get_product(key: str) -> Product:
    product = PRODUCTS.get(key)
    if product is None:
        raise AppError("unknown_product", f"Unknown product '{key}'.", 422)
    return product
