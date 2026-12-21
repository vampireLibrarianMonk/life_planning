# Configuration & Deployment Modes

The Life Plan Tracker runs the **same codebase** in two modes, selected by a
single environment variable: **`DEPLOY_MODE`** (`local` | `aws`). You develop
locally, push to GitHub, and AWS builds and runs the image in `aws` mode. No
code edits are needed to switch.

## The switch

| Concern | `DEPLOY_MODE=local` (default) | `DEPLOY_MODE=aws` |
|---------|-------------------------------|-------------------|
| JWT signing secret | `SECRET_KEY` env var / dev default | AWS Secrets Manager (`JWT_SECRET_ARN`) |
| Admin credentials | `ADMIN_USERNAME` / `ADMIN_PASSWORD` (default `admin`/`changeme`) | AWS Secrets Manager (`ADMIN_SECRET_ARN`) — **boot refused if still default** |
| Attachment storage | local `uploads/` directory | private S3 bucket (`UPLOADS_BUCKET`), served via presigned URLs |
| boto3 / AWS calls | none (boto3 imported lazily, never in local) | Secrets Manager + S3 |
| `/api/health` reports | `mode: local` | `mode: aws` + region/bucket |

All of this lives in `app/backend/config.py` and `app/backend/storage.py`. The
rest of the app never branches on the mode, so the two paths stay identical.

## Other environment variables

These are independent of `DEPLOY_MODE`. Defaults come from the code.

| Variable | Default | Effect |
|----------|---------|--------|
| `DATABASE_URL` | `sqlite:///<backend>/life_plan.db` | SQLAlchemy URL. Point local test servers at a writable file. |
| `DB_REPLICA_BUCKET` | (unset) | S3 bucket Litestream replicates the SQLite DB to (AWS). |
| `PRESIGN_TTL_SECONDS` | `3600` | Lifetime of presigned S3 URLs, in seconds. |
| `SECRET_KEY_PREVIOUS` | (unset) | Previous JWT key, accepted during a key rotation (local mode; in AWS the JSON secret's `previous` field). Leave it out to end every session at once. |
| `NOTIFY_EMAIL_BACKEND` | `console` | `console` prints emails (dev); `ses` sends through SES. |
| `SES_SENDER` | (unset) | From address, e.g. `no-reply@life-planning.my-deployment.com`. Falls back to `NOTIFY_EMAIL_FROM`. |
| `SES_CONFIG_SET` | (unset) | SES configuration set for delivery/bounce/complaint events (prod: `life-planning`). |
| `EMAIL_DAILY_SEND_CAP` | `200` | Email Center sends allowed per day. |
| `NOTIFY_SMS_BACKEND` | `console` | `aws` once texting (A2P 10DLC) is provisioned. |
| `NOTIFY_SMS_ORIGINATION` | (unset) | Origination number for SMS. |
| `BEDROCK_DRAFT_ENABLED` | `0` | `1` turns on Email Center "Assemble Draft". |
| `BEDROCK_MODEL_ID` | `amazon.nova-lite-v1:0` | Model used for AI drafts. |
| `BEDROCK_REGION` | `AWS_REGION`, else `us-east-1` | Region for Bedrock calls. |
| `BEDROCK_MAX_TOKENS` | `1200` | Output token cap per draft. |
| `BEDROCK_DAILY_AI_CAP` | `25` | AI drafts allowed per day. |
| `HEALTH_FORCE_FAIL` | `0` | `1` makes `/api/health` return 503 (failover drills). |
| `DB_ROLE` | `primary` | `standby` makes this region a read-only follower: it never writes the database, refuses writes with 503, and follows the primary's replica. An unknown value refuses to start. |
| `DB_FOLLOW_INTERVAL` | `2s` | How often a standby polls the primary's replica. |
| `LITESTREAM_REPLICA_PATH` | `life_plan.db` | Prefix inside the replica bucket. A promoted west uses `life_plan.db-west`, so it never writes east's history. |
| `LITESTREAM_REPLICA_REGION` | `AWS_REGION` | Region of the replica bucket. A standby following east sets `us-east-1`. |
| `DB_SEED_REPLICA_URL` | (unset) | Promotion only: if the private replica is empty, seed the database from this replica URL first. Set by `failover_control.sh promote-west`. |
| `WRITE_FENCE` | `1` | `0` disables the write fence (do not, in production). |
| `WRITE_FENCE_CHECK_SECONDS` | `1.0` | How long a writer trusts its last fence check before re-reading S3. |
| `WRITE_FENCE_DRAIN_SECONDS` | `5` | Entrypoint wait between claiming the fence and restoring, so an older container's last commits reach the replica. Must exceed CHECK_SECONDS plus Litestream's 1 s sync. |
| `WRITE_FENCE_CLAIM_FILE` | `<backend>/.writer-generation` | Where the entrypoint records the claimed generation for the app. |
| `WRITE_FENCE_STALE_SECONDS` | `5` | The fence refuses commits once its background check has not succeeded for this long. |
| `WRITER_RECORD_BUCKET` | (unset) | Bucket holding the owner record (west's DB bucket). Unset: owner record off. Set by `failover_control.sh enable-owner-record`. |
| `WRITER_RECORD_REGION` | (unset) | Region of that bucket (`us-west-2`). |
| `WRITER_RECORD_KEY` | `writer-owner/owner.json` | Object key of the record. |
| `WRITER_ID` | from `AWS_REGION` | `E` or `W`. |
| `WRITER_OWNER` | `1` | `0` turns the owner record off on one service (deliberate operator escape hatch). |
| `WRITER_CHECK_SECONDS` | `1.0` | Background re-read interval. |
| `WRITER_LEASE_SECONDS` | `20` | A writer that cannot read the record refuses commits after this long. |
| `WRITER_DRAIN_SECONDS` | `25` | Wait after a takeover before the new owner commits. Must exceed the lease plus one check plus Litestream's 1 s sync. |
| `WRITER_GATE_WAIT_SECONDS` | `120` | How long the boot gate retries an unreadable record before the container exits. |
| `WRITER_DEMOTED` | (set by the gate) | `1` when a writer booted as a follower; `/api/health` then returns 503. |
| `EMAIL_EVENTS_TOPIC_ARNS` | (unset) | Comma-separated SNS topic ARNs allowed to post SES events to `/api/email/events`. Unset: any validly signed topic is accepted. Set by `failover_control.sh enable-email-events-west`. |
| `REVOCATIONS_PREFIX` | `revocations/` | Key prefix, in the owner-record bucket, for logouts recorded by a standby. Active when `WRITER_RECORD_BUCKET` is set. |
| `REVOCATIONS_CACHE_SECONDS` | `30` | How long a region trusts its last read of a user's revocation record. |
| `ADMIN_FORCE_SYNC` | (unset) | `1` re-syncs the admin password from the secret at boot. |

Production (both regions) sets: `ADMIN_SECRET_ARN`, `AWS_REGION`,
`DB_REPLICA_BUCKET`, `DEPLOY_MODE`, `JWT_SECRET_ARN`, `NOTIFY_EMAIL_BACKEND`,
`PRESIGN_TTL_SECONDS`, `SES_CONFIG_SET`, `SES_SENDER`, `UPLOADS_BUCKET`.
Bedrock drafting is not enabled in production.

## Local development

```bash
cd app/backend
cp .env.example .env          # optional; defaults work out of the box
source ../../.venv/bin/activate
uvicorn main:app --host 0.0.0.0 --port 8000
```

- Uses SQLite (`life_plan.db`), local `uploads/`, and `admin` / `changeme`.
- `GET /api/health` returns `{"status":"ok","config":{"mode":"local",...}}`.
- Nothing touches AWS.

## The local → GitHub → AWS flow

1. **Develop locally** in `local` mode; run the Playwright suite
   (`cd app/frontend && npm test`) before pushing.
2. **Push to GitHub.** The repo holds source only — no built `dist/`, no DB, no
   uploads (see `.dockerignore` / `.gitignore`).
3. **AWS builds the image** from the repo using the root `Dockerfile`
   (stage 1 builds the React frontend, stage 2 runs FastAPI serving both the
   API and the SPA on port 8000). The image defaults to `DEPLOY_MODE=aws`.
4. **AWS App Runner runs the image** with these environment variables:

   | Variable | Value |
   |----------|-------|
   | `DEPLOY_MODE` | `aws` |
   | `AWS_REGION` | `us-east-1` |
   | `ADMIN_SECRET_ARN` | `arn:aws:secretsmanager:us-east-1:<ACCOUNT_ID>:secret:life-planning/admin-credentials-XXXXXX` |
   | `JWT_SECRET_ARN` | *(created during infra bring-up)* |
   | `UPLOADS_BUCKET` | *(created during infra bring-up)* |
   | `PRESIGN_TTL_SECONDS` | `900` |

   App Runner's instance role must allow `secretsmanager:GetSecretValue` on the
   two secret ARNs, `s3:GetObject/PutObject/DeleteObject` on the uploads bucket,
   and `kms:Decrypt/Encrypt` on the multi-region key.

5. **App Runner health check** targets `/api/health`.

## Security behaviors baked in

- In `aws` mode the app **refuses to start** if the admin credential is still
  `admin`/`changeme`, so it can never be exposed with the default login.
- In `aws` mode the admin account is **seeded from Secrets Manager only if no admin
  exists**. A changed secret does not change the login by itself: rotate through the
  app's change-password route and then update the secret (`deploy/FOLLOW_UPS.md`), or
  set `ADMIN_FORCE_SYNC=1` for one deploy.
- The JWT secret is never hardcoded; it is read from Secrets Manager in `aws`
  mode, once per process, so a rotation takes effect on restart
  (`deploy/FOLLOW_UPS.md` has the runbook).
- WAF logs in both regions redact `cookie`, `authorization` and `x-archive-token`
  before writing, and keep 90 days.
- `.env`, `life_plan.db`, and `uploads/` are git-ignored and docker-ignored.

## Admin credential already provisioned

A strong (43-char, 256-bit) random admin password is already stored at:

```
arn:aws:secretsmanager:us-east-1:<ACCOUNT_ID>:secret:life-planning/admin-credentials-XXXXXX
```

Retrieve it when needed:

```bash
aws secretsmanager get-secret-value \
  --secret-id life-planning/admin-credentials \
  --region us-east-1 --query SecretString --output text
```
