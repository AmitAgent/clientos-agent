# frontend

Next.js (App Router) + TypeScript + Tailwind + shadcn/ui dashboard with TanStack Query. All 13 sections are built. Needs Node 20 or newer.

## Sections

| Section                                                                                          | Route                                                | Source                                                                     |
| ------------------------------------------------------------------------------------------------ | ---------------------------------------------------- | -------------------------------------------------------------------------- |
| Overview                                                                                         | `/`                                                  | `features/overview`                                                        |
| Organizations (list, new, profile with Research, Solutions, Lead, Communications, Contacts tabs) | `/organizations`                                     | `features/organizations`, `research`, `builder`, `leads`, `communications` |
| AI Software Builder                                                                              | `/builder?org=<id>`                                  | `features/builder`, `features/proposals`                                   |
| Campaigns (list, 3-step wizard, detail with draft approval)                                      | `/campaigns`                                         | `features/campaigns`                                                       |
| Communications (inbox, calls, channels)                                                          | `/communications`                                    | `features/communications`, `calls`, `channels`                             |
| Leads and CRM (board and table)                                                                  | `/leads`                                             | `features/leads`                                                           |
| Human Intervention                                                                               | `/intervention`                                      | `features/intervention`                                                    |
| Clients and Reputation                                                                           | `/clients`                                           | `features/clients`                                                         |
| Projects and Delivery                                                                            | `/projects`                                          | `features/clients`                                                         |
| Support and Maintenance                                                                          | `/support`                                           | `features/clients`                                                         |
| Analytics                                                                                        | `/analytics`                                         | `features/analytics`                                                       |
| Agent Management (agents, knowledge, runs)                                                       | `/agents`, `/agents/knowledge`, `/agents/executions` | `features/agents`, `features/knowledge`                                    |
| Settings (integrations, policy, members, audit log, notifications)                               | `/settings`                                          | `features/settings`, `features/access`                                     |

`src/config/navigation.ts` is the single source of truth for the sidebar. `components/layout/PagePlaceholder.tsx` is no longer used by any page and can be deleted.

## How it talks to the backend

- The browser only calls same-origin Next route handlers under `src/app/api/**`. Each one forwards the request to FastAPI through `src/lib/proxy.ts`, turning the httpOnly session cookie into a bearer token. The token never reaches browser JavaScript.
- `src/lib/api.ts` is the typed client; do not call `fetch` against the backend anywhere else. Feature folders keep their own `*-client.ts`.
- Login, logout and session expiry are route handlers (`api/auth/*`); `src/middleware.ts` redirects signed-out visitors and the dashboard layout validates the session on the server.
- Realtime (`src/lib/realtime.tsx`) opens a WebSocket with a short-lived ticket from `POST /api/realtime/ticket` and updates job, run, message, notification and pipeline views.
- `src/lib/permissions.tsx` hides actions the signed-in role cannot use; the API enforces the same rules.

## Configuration

Copy `.env.example` to `.env.local`.

| Variable              | Used by                                   | Default                             |
| --------------------- | ----------------------------------------- | ----------------------------------- |
| `NEXT_PUBLIC_API_URL` | Build-time backend URL                    | `http://127.0.0.1:8000`             |
| `API_URL`             | Server-side runtime override (containers) | falls back to `NEXT_PUBLIC_API_URL` |

If the site is served from another origin, add it to `CORS_ORIGINS` in `backend/.env`.

## Commands (from the repo root)

```bash
make frontend-install
make frontend-dev        # http://localhost:3000
make frontend-check      # Prettier, ESLint, tsc, next build
make e2e-ui              # Playwright happy path; set E2E_BASE_URL, E2E_EMAIL, E2E_PASSWORD
```

The Playwright journey (`e2e/mvp.spec.ts`) covers sign-in redirect, overview, a new organization, starting its pipeline run, and settings. Draft approval, replying and intervention still need a browser check against a stack with real providers or a scripted fake model (tracker 14E).

## Adding a section

Add an entry to `navigation.ts`, a `page.tsx` under `src/app/(dashboard)/<slug>/`, a feature folder with its client, and a route handler under `src/app/api/<slug>/` that uses `lib/proxy.ts`.
