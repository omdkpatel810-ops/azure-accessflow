# AccessFlow

Joiner, mover and leaver workflows from an HR system to Entra ID. When HR hires someone, they get an
account, groups and apps for their job. When they move, they get the new job's access and lose the old
job's. When they leave, all of it goes within 15 minutes, and every step is written to an audit trail
nobody can rewrite. New hires prove who they are with Verified ID and get a one-time pass instead of a
password. Sentinel alerts when a disabled account tries to sign in, a leaver signs in, or someone gives
access by hand.

**Status:** all 4 milestones are built and tested offline. A made-up HR system produces a year of hires,
moves and leavers. That year runs through the real workflow code, in virtual time, against stand-ins for
Graph and Verified ID that the real clients talk to over HTTP. The Sentinel rules run as Python twins over
the year's logs, and CI runs each rule's KQL against its twin on the Kusto engine; the Azure storage code
runs on Azurite. Deploying needs an Azure subscription and an Entra tenant with Entra ID P1.

![Demo: the checks, then a simulated year of hires, moves and leavers, and how the workflows did (real output, sped up)](docs/demo.gif)

![74 leavers in 2027, every one's access gone within 46 seconds](docs/year.png)

*Every leaver of the simulated year, by how long their access outlived them, counted from their last moment
of work, or from HR entering the leaving if HR entered it late. The colour shows what did the work: a timer
the workflows set, HR's own notice (for people let go on the spot, and leavings HR entered late), or the
5-minute sweep (when a notice was lost). The column at the end is 28 seasonal contracts ending at closing
time on 31 December, done one after another.*

```mermaid
flowchart LR
  HR[HR system<br/>function app] -- "notice per event" --> Q[(hr-events queue)]
  Q --> W[Workflows<br/>function app]
  T[timers the workflows set<br/>sweep every 5 min<br/>nightly pass] --> W
  W -- "reads workers (Entra sign-in)" --> HR
  W -- "users, groups, passes<br/>(inside one administrative unit)" --> E[Entra ID]
  E -- groups --> A[Apps, one group per role]
  W -- "identity check, credentials" --> V[Verified ID]
  W --> B[(Audit blobs<br/>immutable)]
  W --> L[(AccessFlow_CL)]
  E -- sign-in and audit logs --> S[Sentinel<br/>6 rules]
  L --> S
```

It deploys into [Guardrails](https://github.com/omdkpatel810-ops/azure-guardrails), so its resource group
comes with an owner, a budget and Guardrails' policies.

## Milestone 1: an HR system with a year of hires, moves and leavers

[`company.yaml`](company.yaml) describes Northwind Outfitters, a made-up retailer with three stores and a
head office in Winnipeg: its jobs, its apps and their roles, and the access each job gets on day one. The HR
system ([`accessflow/hr`](accessflow/hr)) simulates a year there: 163 people on 1 January, then hires, moves
and leavers. Each event has a time it takes effect and a time HR entered it, and HR can only tell anyone
about what it has entered. The same seed always gives the same year.

The year includes the cases where access workflows usually go wrong:

| What happens | How often in the year |
|---|---:|
| Leavers who gave notice, entered one to two weeks ahead | 36 |
| Seasonal contractors, all leaving at closing time on 31 December | 28 |
| People let go on the spot, entered at that moment | 3 |
| Leavers HR entered days after they'd gone ("the manager forgot to tell HR") | 3 |
| Hires entered after they started | 2 |
| Job offers withdrawn after the account already existed | 3 |
| People coming back: two within a month (their old account still exists), two later | 4 |
| Promotions, transfers between stores, department changes, contractor conversions | 16, 10, 4, 7 |
| Name changes; leaves of absence | 6; 7 (6 of them back within the year) |
| New hires whose surname HR typed wrong (their ID won't match) | 3 |

The HR system serves its records through an API: who works here, each worker's record, what HR entered in a
window, and who is due for a change in one. In Azure it also sends a notice to the workflows' queue for every
event as HR enters it, and replays its year onto the clock (in real time by default, faster if you ask), so
the workflows see a live system.

## Milestone 2: hire and move workflows

Every trigger runs the same function, `reconcile` ([`accessflow/engine/workflows.py`](accessflow/engine/workflows.py)).
It reads the worker from HR and the account from Entra ID, works out what the account should be
([`accessflow/model.py`](accessflow/model.py)), and plans the difference in a safe order
([`accessflow/engine/plan.py`](accessflow/engine/plan.py)). Removing access always comes first; granting comes
last, groups first and then sign-in on, so nobody signs in to half their access. Every step can be repeated
safely, so a run that stops partway is finished by the next. Joiners, movers and leavers all use this code;
only the plan differs.

- **Accounts** are made 3 days before the start date, off and with no access, and the onboarding link goes to
  the hire's personal address then. On day one the workflows add the groups, then turn sign-in on. Sign-in
  names come from the preferred name with accents removed (Hélène D'Souza becomes helene.dsouza); if a name
  is taken, a number is added, and a deleted account keeps its name for 30 days.
- **Apps are reached through groups.** Terraform gives each app role to its own group (app-pos-manager has
  Point of Sale's manager role), so the workflows only change memberships and need no rights over any app.
  Someone holding two roles in an app gets the higher one.
- **Movers** lose the old job's groups and gain the new job's in the same pass; their manager, title,
  department and office are updated too.
- **Least privilege.** The workflows make accounts inside one administrative unit, and are User, Groups and
  Authentication Administrator *there only*. Across the tenant they can only read users and memberships, so
  they can't touch anyone they didn't create, admins included.

In the year, all 65 hires had their account on with their job's groups by their start (or by HR's late
entry): median 1.2 s, slowest 36 s. All 37 moves changed groups: median 1.1 s, slowest 5 s. At the end of the
year, none of the 228 people HR has ever known had an account different from what HR said it should be.

## Milestone 3: leavers lose access within 15 minutes, with an audit trail

A leaver's reconcile turns sign-in off, revokes their sessions, deletes any Temporary Access Pass, removes
every group, and revokes their Verified ID employee credential. It records how long their access outlived
them. The account itself is deleted 30 days later.

| Trigger | When | Leavers in the year |
|---|---|---:|
| A timer the workflows set when HR entered the leaving: a queue message hidden until that moment (up to 7 days ahead, re-armed for anything further) | at the second | 68 |
| HR's notice, for a leaving entered on the spot or after the fact | within a minute | 4 |
| The sweep, every 5 minutes, for anything that came due or was entered | within 5 minutes | 2 |

The nightly pass reconciles everyone, which catches anything all three miss, and undoes changes made by hand
to the accounts and groups the workflows own.

**In the year: 74 of 74 leavers' access was gone within 15 minutes**, with a median of 2.9 s and a slowest of
46 s (the last of the 28 seasonal contractors leaving together). The three leavings HR entered late were each
done within 31 s of HR entering them. The 12 leavers who tried their old account afterwards were all refused.
How long access lasted is measured from the Graph stand-in's own state after every run, not from what the
workflows report about themselves.

The simulation includes problems on purpose: 2% of Graph requests are throttled, a new account takes 4
seconds to appear everywhere, and one HR notice in a hundred is lost (one was, that year; the sweep caught
it). Across 213,355 Graph requests there were 4,622 retries and no failures
([the full report](results/year/report.md)).

**The audit trail** has two copies ([`accessflow/storage.py`](accessflow/storage.py)):

- **Append blobs**, one per day, in a container with a one-year immutability policy. Records can be added
  but not changed or deleted, by the workflows or by anyone else. The policy is left unlocked so it can still
  change during the lab; lock it before relying on it.
- **AccessFlow_CL** in Log Analytics, through the Logs Ingestion API, where Sentinel reads it.

Each record holds the worker, the account, the action and its target, and why: the HR event, the timer, the
sweep or the nightly pass. Leavers' records also hold when they left and how long their access outlived them.

## Milestone 4: Verified ID for new hires, and Sentinel alerts

**Onboarding without a password** ([`accessflow/engine/onboarding.py`](accessflow/engine/onboarding.py)):

1. When the account is made, the hire gets a signed link at their personal address. It expires a week after
   their start date.
2. On day one, the page asks the hire's wallet (Microsoft Authenticator) for an identity check: a credential
   from an identity verification service that has checked their documents.
3. Verified ID calls back with the claims. If the name matches HR's record, the hire is verified; if not, HR
   is told, because a typo is the usual reason.
4. The page then receives a Temporary Access Pass: one use, valid for an hour, shown once, and never stored
   or logged. The page asks for it only when it polls, so reloading the page can't use the pass up before the
   hire sees it.
5. The hire is offered an employee credential. The leaver workflow revokes it when they go.

Graph requires a password on every new account; the workflows set a long random one that nobody ever sees,
and the hire never uses it.

In the year, 60 hires were verified and given a pass. The 3 whose surnames HR had mistyped went to HR
instead. All 60 accepted an employee credential, and 27 of those were revoked when their holders left. (The
two people back within a month got their old account back, so they had no onboarding to do.)

**Sentinel rules** ([`detections/`](detections)): each a YAML file and a KQL file, with a Python twin in
[`accessflow/detect.py`](accessflow/detect.py). The tests pin each twin to rows with known answers, CI runs
each query against its twin on the Kusto emulator ([`tools/kusto_check.py`](tools/kusto_check.py)), and the
twins ran over the year's 151,519 log rows on each rule's own schedule:

| Rule | Kind | Alerts in the year |
|---|---|---:|
| A disabled account tried to sign in (including with a refresh token) | near-real-time, Medium | 12 |
| A leaver signed in after leaving | scheduled hourly over 14 days, High | 3 |
| App access given by hand (anyone but the workflows adding to an app group) | near-real-time, High | 2 |
| An account turned on outside the workflows | near-real-time, High | 1 |
| A leaver's access outlived 15 minutes, or a leaving the workflows expected isn't done | scheduled, Medium | 0 |
| The workflows have stopped (no sweep for 20 minutes) | scheduled, High | 0 |

The year produced three findings ([all the alerts](results/year/report.md#alerts)):

- **The 3 "signed in after leaving" alerts were the people whose leaving HR entered days late.** Their
  accounts were still on, correctly as far as the workflows knew, and they used them. No automation can act
  before HR does. This rule is what surfaces it, and the real fix is a deadline for HR.
- **Changes made by hand are alerted on in a minute but undone only at the next reconcile.** On 11 August an
  admin turned a July leaver's account back on and gave them Finance. Two rules alerted at once; a timer the
  workflows had set for that account undid both changes three hours later. On 6 October a sales associate was
  added to Payroll's admins; the nightly pass removed them 14 hours later. The roadmap has the alert trigger
  an immediate reconcile.
- **One busy minute doesn't break the promise.** The 28 seasonal leavers at closing time were handled one
  after another, and the last was done after 46 s, far inside 15 minutes.

## Running it

**On your computer** (Python 3.12; Node for Azurite):

```bash
pip install -r requirements-dev.txt
python -m accessflow check              # company.yaml and detections/
python -m accessflow render --check     # Terraform's inputs match them
python -m accessflow year               # milestones 1 to 4, a year in about a minute: results/year/, docs/year.png
npx azurite --inMemoryPersistence &     # for the storage tests
pytest                                  # everything, 100% coverage
python scripts/make_demo_gif.py         # docs/demo.gif, the demo above, recorded from real output
```

The Kusto check needs the Kusto emulator, which CI runs as a container:

```bash
docker run -d -e ACCEPT_EULA=Y -p 8080:8080 mcr.microsoft.com/azuredataexplorer/kustainer-linux:latest
python tools/kusto_check.py http://127.0.0.1:8080
```

**In Azure**, once Guardrails has vended the resource group (the request is below):

1. Apply the infrastructure. The person applying it needs these Entra roles: Privileged Role Administrator
   (to scope roles to the administrative unit and grant Graph permissions), Application Administrator (for
   the apps) and Security Administrator (to send Entra's logs to Sentinel).

   ```bash
   terraform -chdir=infra init -backend-config=...   # Guardrails' state storage
   terraform -chdir=infra apply                      # -var upn_domain=... for a domain other than the tenant's default
   ```

2. Set up Verified ID in the tenant. In the portal, create an authority (a DID with a linked domain) and two
   credential contracts: **NorthwindEmployee**, issued by AccessFlow with claims from HR, and
   **IdentityCheck**, standing in for an identity verification partner (a real deployment trusts the
   partner's own credential instead). Then apply again with `-var verified_id_authority=did:web:...`, plus
   `employee_contract` and `identity_issuers`.
3. In GitHub, create the environment `production` with the variables from the `github_variables` output, and
   `AZURE_CLIENT_ID` for the deploying identity. None is secret, because the deploy signs in with OIDC. Push to
   main, and Deploy puts both apps in place. The HR system starts its year, and the workflows follow it.

AccessFlow's request for Guardrails (`environments/accessflow-prod.json` there) asks for no networks, because
nothing in it runs in a virtual network:

```json
{"team": "accessflow", "environment": "prod", "owner": "platform-lead@example.com", "cost_center": "cc-7500",
 "region": "canadacentral", "monthly_budget": 40, "access": {"contributors": [], "readers": ["grp-guardrails-finance"]}}
```

**Cost**, roughly, per month (estimates from list prices; check the Azure pricing calculator):

| | |
|---|---|
| Two Flex Consumption function apps | cents: a timer every minute and every 5 minutes |
| One storage account, Key Vault | about $2 |
| Log Analytics and Sentinel | new Sentinel workspaces start with a free trial; after that, per GB, and this sends well under 1 GB a month |
| Entra ID P1 (group-based app assignment, sign-in logs) | per user; a trial tenant covers the lab |
| Verified ID | included with Entra ID |

## Tests

| Check | Result |
|---|---|
| pytest, with Azurite for the storage code | 57 tests, 100% line and branch coverage |
| ruff check, ruff format | clean |
| `accessflow check` and `render --check` | company.yaml and the rules valid; Terraform's inputs match them |
| The rules' KQL against their Python twins, on the Kusto emulator | runs in CI; not yet run (no Docker where this was built) |
| Both function apps load with only `requirements.txt` | yes |
| terraform fmt, validate and test (mocked providers) | 7 test runs pass |
| tflint (azurerm rules) | clean |
| actionlint | clean |
| Checkov: Terraform | 21 passed, 20 skipped with a reason on each |
| Checkov: workflows | 172 passed |

Most of Checkov's skips are private endpoints and network rules for apps that run without a virtual network,
and Flex Consumption not having a dedicated plan's settings.

## Open questions

- **To check on the first apply**, because no stand-in covers them:
  - creating users directly in the administrative unit, with the unit-scoped User Administrator role;
  - App Service authentication letting the workflows' identity (and only it) into the HR API;
  - the Verified ID admin API's permission name for revocation, and its search by indexed claim;
  - Key Vault references resolved through each app's own identity.
- **The outbox.** Onboarding links and notes to HR go to a blob outbox for a mail service to send; the lab
  has no mail service. A real deployment would use Azure Communication Services or the company's mail
  system.
- **A longer retention for the audit trail?** One year, and unlocked while this is a lab. A real deployment
  would lock it, and maybe keep records for seven years.
- **Leavings HR enters late** are an HR process problem, not an automation one. The rule catches the sign-ins
  in the meantime; a deadline for HR would prevent them.

## Roadmap

1. **Fake HR system with a year of hires, moves and leavers** ✅ built and tested offline
2. **Hire and move workflows: accounts, groups and apps by role** ✅ built and tested offline
3. **Leaver workflow: access removed within 15 minutes, with an audit log** ✅ built and tested offline
4. **Verified ID for new hires, and Sentinel alerts on disabled accounts** ✅ built and tested offline
5. **Ship it**: deploy, follow the HR system's year live, have the "changed by hand" alerts trigger an
   immediate reconcile, and make the repository public
