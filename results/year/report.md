# The simulated year

## What HR's year held

| Case | Count |
|---|---:|
| notice | 36 |
| let go | 3 |
| backdated | 3 |
| late hire | 2 |
| withdrawn | 3 |
| typo | 3 |
| promotion | 16 |
| transfer | 10 |
| department | 4 |
| conversion | 7 |
| rename | 6 |
| leave of absence | 7 |
| returner within a month | 2 |
| returner later | 2 |
| seasonal | 28 |

## How the workflows did

Measured from the Graph stand-in's own state after every run, from each worker's last moment of work (or HR's entry, if later).

| | Count | Done | Median | Slowest | Within 15 minutes | Done by |
|---|---:|---:|---:|---:|---:|---|
| Hires: account on, with the job's groups | 65 | 65 | 1.2 s | 36.2 s | 65 | HR's notice 1, the 5-minute sweep 1, a timer the workflows set 63 |
| Moves: the new job's groups | 37 | 37 | 1.1 s | 5.4 s | 37 | a timer the workflows set 37 |
| Leavers: all access gone | 74 | 74 | 2.9 s | 46.2 s | 74 | HR's notice 4, the 5-minute sweep 2, a timer the workflows set 68 |

- Leavings HR entered late, each done this long after HR entered it: 25.0 s, 28.0 s, 31.0 s.
- Graph: 213,355 requests, 4,622 retries (2% throttled on purpose, new accounts 4 s to appear), 0 failures.
- HR notices lost on purpose (1 in 100): 1.
- Onboarding: 60 hires verified and given a pass; 3 sent to HR because their ID didn't match; 60 employee credentials issued, 27 revoked when their holders left.
- Leavers who tried their old account: 12, all refused: True.
- Log rows: SigninLogs 42,276, AADNonInteractiveUserSignInLogs 5, AuditLogs 1,869, AccessFlow_CL 107,369.

## Alerts

| When | Rule | Severity | About |
|---|---|---|---|
| 07 Feb 04:00 | A disabled account tried to sign in | Medium | helene.belanger@northwind.example.com |
| 20 Apr 07:25 | A disabled account tried to sign in | Medium | siobhan.patel@northwind.example.com |
| 30 Apr 09:00 | A disabled account tried to sign in | Medium | tomas.tremblay@northwind.example.com |
| 30 May 19:00 | A leaver signed in after leaving | High | grace.tremblay@northwind.example.com |
| 12 Jun 05:00 | A disabled account tried to sign in | Medium | hana.patel@northwind.example.com |
| 25 Jun 05:00 | A disabled account tried to sign in | Medium | mei.mensah@northwind.example.com |
| 08 Jul 12:00 | A disabled account tried to sign in | Medium | oskar.nguyen@northwind.example.com |
| 18 Jul 19:00 | A leaver signed in after leaving | High | olivia.wong@northwind.example.com |
| 24 Jul 04:00 | A disabled account tried to sign in | Medium | nadia.singh@northwind.example.com |
| 11 Aug 14:05 | App access given by hand | High | nadia.singh@northwind.example.com (app-finance-analyst, by it-admin@northwind.example.com) |
| 11 Aug 14:05 | An account turned on outside the workflows | High | nadia.singh@northwind.example.com (by it-admin@northwind.example.com) |
| 14 Aug 07:00 | A disabled account tried to sign in | Medium | tomas.bouchard@northwind.example.com |
| 31 Aug 10:00 | A disabled account tried to sign in | Medium | jeanluc.levesque@northwind.example.com |
| 25 Sep 19:00 | A leaver signed in after leaving | High | ethan.bouchard@northwind.example.com |
| 06 Oct 11:40 | App access given by hand | High | mateo.gagnon@northwind.example.com (app-payroll-admin, by it-admin@northwind.example.com) |
| 13 Oct 10:00 | A disabled account tried to sign in | Medium | olivia.belanger@northwind.example.com |
| 29 Oct 11:00 | A disabled account tried to sign in | Medium | kwame.roy@northwind.example.com |
| 04 Nov 08:00 | A disabled account tried to sign in | Medium | sofia.wong@northwind.example.com |
