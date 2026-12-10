# frontend

Next.js (App Router) + TypeScript + Tailwind + shadcn/ui dashboard. Scaffolded in subphase **1E**.

Source lives under `frontend/src/`; dashboard sections under `frontend/src/app/(dashboard)/<section>/`.

```
src/config/navigation.ts      the 13 sidebar sections (single source of truth)
src/components/layout/        AppShell, Sidebar, PagePlaceholder
src/components/ui/            shadcn/ui components (add more with the shadcn CLI)
src/app/(dashboard)/          one route per section, all placeholders until their subphase
```

Run from the repo root: `make frontend-install`, `make frontend-dev`, `make frontend-check`.

To add a section: add an entry to `navigation.ts` and a `page.tsx` under `(dashboard)/<slug>/`.
