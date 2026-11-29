# AI-Ready Workforce Frontend App

## Local Setup
Default demo stack from the repo root:
- `make demo-stack` for presenter rehearsal without frontend hot reload
- `FRONTEND_MODE=dev make demo-stack` for frontend editing with hot reload

Frontend-only workflow:
1. Install dependencies:
   - `npm install`
2. Copy env template:
   - `cp .env.example .env.local`
3. Ensure backend is already running on `AIW_API_BASE_URL`.
4. Start frontend:
   - `npm run dev`

## Portal routes

- Platform operators use `http://localhost:3000/operator`.
- Organization staff use `/sign-in`, `/dashboard`, and `/team` on their organization host.
- Candidate QA sessions use `apps/api/scripts/seed_qa_session.py`.
- The legacy employer console and `/dev` impersonation login are retired.

## Required Env Vars
- `AIW_API_BASE_URL`
- `AIW_BOOTSTRAP_TOKEN`
- `AIW_DEV_SESSION_TOKEN_MINT=1` for controlled local/demo candidate sessions only
- `AIW_DEV_ORGANIZATION_ID`
- `AIW_DEV_ADMIN_USER_ID`
- `AIW_DEV_CANDIDATE_USER_ID`
- `AIW_SESSION_BINDING_SECRET`
