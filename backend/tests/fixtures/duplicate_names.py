"""Tricky organization-name pairs for duplicate detection (2F).

Each pair is (name_a, name_b). Both names are compared in the same city. They are normalized with
`normalize_name` first, exactly as stored organizations are.

MATCH_PAIRS must be flagged at the default threshold (90). They cover punctuation, initials
written with dots, one-letter typos, a plural, and reordered words.

NON_MATCH_PAIRS must NOT be flagged. They are the near-misses that would produce noisy warnings:
different institution types sharing a brand, an added suffix, or a different second word.

When tuning the threshold or the matching rules, run tests/test_duplicates.py: it fails when a pair
changes side. Add a pair here for every false positive or miss found in real data.
"""

MATCH_PAIRS: list[tuple[str, str]] = [
    ("ABC Public School, Patna", "A.B.C. Public School Patna"),
    ("Delhi Public School", "D.P.S. Delhi Public School"),
    ("Gyan Bharti School", "Gyan Bharati School"),
    ("Little Angels School", "Little Angels Schools"),
    ("Modern Public School", "Public School Modern"),
    ("Green Valley Public School", "GREEN VALLEY PUBLIC SCHOOL"),
]

NON_MATCH_PAIRS: list[tuple[str, str]] = [
    ("Sunrise Public School", "Sunrise Public College"),
    ("St Xavier School", "St Xavier College"),
    ("Sunrise Public School", "Sunrise Public School Annex"),
    ("Krishna Public School", "Krishna Convent School"),
    ("Sunshine Clinic", "Sunshine Clinic & Diagnostics"),
]
