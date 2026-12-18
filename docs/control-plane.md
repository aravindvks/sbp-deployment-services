# SBP-DS control plane and CLI (steps 3 and 4)

Internal. The control plane is where releases are asked for, approved and merged. The CLI (`sbp-ds`) and the web
console (step 5) are its clients. Nothing here deploys: the control plane runs the bank's release workflow, which
opens a release pull request, and merges that pull request when the gates allow. Argo CD deploys from main.

## The gates

| Environment | To merge a release pull request |
| --- | --- |
| dev | one approval; the requester may approve their own |
| demo | one approval by someone other than the requester |
| prod, dr | one approval by a named approver in env.yaml `approvers`, not the requester (four eyes), inside a change window |
| any with `changeWindows` | only inside a window; an approved release waits and is merged when the window opens (checked every 5 minutes) |
| planned | never |

- **Who requested it** comes from the control plane's own record (the request ID it passes to the workflow), never
  from the pull request's text. A release pull request opened another way cannot be approved here: request it again.
- **Approvals are for a commit**: a new commit on the release branch needs new approvals, and the merge names the
  approved commit, so GitHub refuses it if the branch moved.
- **Production releases set DR** to the same release in the same pull request (generator rule).
- Every request, approval, refusal, rejection, merge and failed merge is in the **audit trail**, which is only appended to.

## Roles

From the bank's identity provider (Keycloak or Entra ID), in the token's roles claim:

| Role | Can |
| --- | --- |
| `sbp-ds-viewer` | status, history, pending releases, audit |
| `sbp-ds-releaser` | the above, and ask for a release, promotion or rollback |
| `sbp-ds-approver` | the above reads, and approve, reject or merge; the gates still decide per environment |

Names in env.yaml `approvers` are sign-in names (the `preferred_username` claim by default).

## The CLI

```bash
./gradlew :cli:installDist          # cli/build/install/sbp-ds/bin/sbp-ds (needs Java 21)
sbp-ds login --url https://sbp-ds.internal --issuer https://id.bank.example/realms/sbp --client-id sbp-ds-cli
sbp-ds status sample-bank-uk
sbp-ds release sample-bank-uk dev --release 2026.12.2 --commit 1a2b3c4d5e6f
sbp-ds pending sample-bank-uk
sbp-ds approve sample-bank-uk 12 --comment "smoke test passed"
sbp-ds promote sample-bank-uk dev demo
sbp-ds history sample-bank-uk dev
sbp-ds rollback sample-bank-uk dev --to 2026.12.1
sbp-ds audit sample-bank-uk
sbp-ds clusters sample-bank-uk
sbp-ds plan-infra sample-bank-uk nonprod      # the Terraform runner (docs/terraform-runner.md)
```

Sign-in uses the device flow: the CLI shows a link and code, and the person signs in in a browser. The identity
provider needs a public client (`sbp-ds-cli`) with the device grant on. The token is kept in `~/.config/sbp-ds/token`
(readable by the user only). `--json` prints the control plane's answers as they come.

## The web console (step 5)

The control plane serves it at its own address (`/`). Three views:

- **Environments**: what Git says each environment runs (release, hub commit), Argo CD's sync and health when the
  bank's Argo CD is connected, and each environment's gates. A releaser can release, promote or roll back from here.
- **Releases**: the release pull requests waiting, who asked, who approved, and what each still needs (an approval,
  a change window). An approver can approve, reject, or merge once the window is open.
- **Audit trail**: every request, approval, refusal, rejection and merge.

It holds no rules: every check is the control plane's, and its refusals are shown as they come. Sign-in is the
bank's identity provider with authorization code and PKCE, as a public client (`sbp-ds-console`, redirect URI the
console's address). The page may connect only to the control plane and the identity provider (Content-Security-Policy).

Local development: `cd console && npm install && npm run dev` (port 3100, calls the control plane on :8080).

## API

| Method and path | Role |
| --- | --- |
| `GET /api/me`, `/api/banks`, `/api/banks/{bank}/environments`, `.../environments/{env}/history`, `.../pulls`, `.../audit` | viewer |
| `POST /api/banks/{bank}/environments/{env}/releases` with `{release, commit}`, `{fromEnvironment}` or `{rollbackTo}` | releaser |
| `GET /api/banks/{bank}/clusters`; `POST /api/banks/{bank}/clusters/{cluster}/infra-plans` (step 6) | viewer; releaser |
| `POST /api/banks/{bank}/pulls/{n}/approve` `{comment}`, `.../reject` `{reason}`, `.../merge` | approver |

Errors are problem+json with a `detail` a person can act on.

## Running it

One control plane per bank (it can serve several). Java 21, PostgreSQL 16. One image holds the control plane and
the console (`control-plane/Dockerfile`); the chart `deploy/helm/sbp-ds-control-plane` deploys it, so Argo CD can
keep it in step with Git like everything else. The chart's ExternalSecret takes its two credentials from the
cluster's vault (`sbp-ds-db-password`, `sbp-ds-github-token`); nothing secret is in its values.

| Setting | Value |
| --- | --- |
| `SBP_DS_DB_URL`, `SBP_DS_DB_USER`, `SBP_DS_DB_PASSWORD` | its PostgreSQL database (Flyway creates the tables) |
| `SBP_DS_ISSUER_URI` | the identity provider's issuer (required: it does not start without it) |
| `SBP_DS_GITHUB_TOKEN` | its GitHub credential, from the vault: on each environments repository, Actions write (run the workflow), Contents write and Pull requests write (merge, comment, close). A GitHub App is better than a personal token |
| `SPRING_CONFIG_ADDITIONAL_LOCATION=file:/config/` | `banks.yaml` (see `control-plane/banks.example.yaml`) |
| `SBP_DS_ROLES_CLAIM` | `roles` (Entra ID) or `realm_access.roles` (Keycloak) |

It never handles a bank's secrets: it reads and writes the environments repository, and reads Argo CD's status.

To make the gates binding, protect `main` on each environments repository: require a pull request, and allow
only the control plane's identity to merge. Otherwise someone with write access can still merge by hand.

## Not run yet

The CLI and the gates are tested locally and in CI (unit tests; the CLI against a fake control plane). The console
is tested locally and in CI (8 tests with the API faked) and was checked in a browser with sample data. The chart
renders in CI only. The control
plane's API is tested in CI against PostgreSQL with GitHub and sign-in faked. Never run against real GitHub, a real
identity provider or Argo CD. The CLI is a Java program; a native binary (GraalVM) is a later step.
