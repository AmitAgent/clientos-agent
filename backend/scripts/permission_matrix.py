"""Print the role and route permission matrix (15A) as Markdown.

    uv run python -m scripts.permission_matrix

docs/SECURITY.md holds this output between the ``permission-matrix`` markers; a test checks that
the two agree, so after changing app/core/permissions.py, paste the new output there.
"""

from __future__ import annotations

from collections import defaultdict

from app.core.permissions import PUBLIC, ROLE_PERMISSIONS, ROUTES, SIGNED_IN, Permission, Role


def render() -> str:
    lines = ["### Roles", "", "| Permission | " + " | ".join(r.value for r in Role) + " |"]
    lines.append("|---|" + "---|" * len(Role))
    for permission in Permission:
        marks = ["yes" if permission in ROLE_PERMISSIONS[r] else "-" for r in Role]
        lines.append(f"| `{permission.value}` | " + " | ".join(marks) + " |")

    by_permission: dict[Permission, list[str]] = defaultdict(list)
    for key, permission in ROUTES.items():
        by_permission[permission].append(key)
    lines += ["", "### Routes by permission", ""]
    for permission in Permission:
        routes = sorted(by_permission.get(permission, []), key=lambda k: (k.split(" ")[1], k))
        if not routes:
            continue
        lines.append(f"**`{permission.value}`** ({len(routes)})")
        lines.append("")
        lines += [f"- `{key}`" for key in routes]
        lines.append("")
    lines.append("**No workspace permission** (a session only)")
    lines.append("")
    lines += [f"- `{key}`" for key in sorted(SIGNED_IN)]
    lines.append("")
    lines.append("**Public** (no session; each checks its own token or signature)")
    lines.append("")
    lines += [f"- `{key}`" for key in sorted(PUBLIC, key=lambda k: (k.split(" ")[1], k))]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(render(), end="")
