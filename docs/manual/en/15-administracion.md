# 15 · Administration: users, permissions and audit

**Goal.** Create users with just the right role and be able to show who did what.
**Permissions.** Administrator. **Prerequisites.** Being logged in as administrator ([02 · Quick start](02-inicio-rapido.md)).

## Users

**System → Users** lists accounts with their role and status, and lets you **create**, **change the role**, **deactivate** and
**reset the password** of a user.

| Role | What it can do |
|---|---|
| **Read-only** | View |
| **Operator** | Add and import nodes, choose what to monitor, use the read-only CLI and acknowledge alerts |
| **Administrator** | All of the above plus credentials, users, audit, backups, data sources and the AI engine |

![Users](../../capturas/demo-presentacion/usuarios-en.png)
*Figure 1. System → Users.*

### Procedure: create a user

1. **System → Users → Create user**, with user name, role and an initial password (at least 10 characters).
2. Hand over the password through a secure channel. On first login the user must change it.
3. If a user forgets their password, an administrator uses **Reset password**. If no administrator is left, run on the server:
   `docker compose -p zt-nms run --rm --no-deps -T zt-migrate create-admin --username admin2`.
4. **Optional details:** full name and e-mail (when creating or on the detail page). Above the list there is a search box (username, name or e-mail) and filters by role and state (active, inactive, locked).
5. **Detail** («Detail» link): edit name and e-mail; see the **Active sessions** (start, last activity, IP and browser) and use **Close all sessions**; use **Unlock account** if it was locked after 5 failed attempts (the lock lasts 5 minutes).
6. **Delete user:** only if it never logged in nor left audit records, with a confirmation checkbox. A user with history is deactivated instead, to keep the audit trail. You cannot delete yourself or the last active administrator.
7. At the bottom of the page, the **What each role can do** table lists every permission and the roles that hold it (admin ⊃ operator ⊃ viewer). Every user change is recorded in the audit log.

![A user's detail with the active sessions](../../capturas/demo-presentacion/usuario-detalle-en.png)

![Locked account: button to unlock it](../../capturas/demo-presentacion/usuario-bloqueado-en.png)

![What each role can do](../../capturas/demo-presentacion/usuarios-roles-en.png)

Each user also chooses their **language** (**Password → Interface language**).

## Audit

**System → Audit** records **who did what and when**: logins, credential changes, deletions, SSH key acceptance, CLI executions and
configuration changes. It can be filtered by user, action and dates. It is an append-only record: the application cannot edit or
delete it, and the purge always keeps 30 days.

![Audit](../../capturas/demo-presentacion/auditoria-en.png)
*Figure 2. System → Audit.*

## Account security

- Login has an **attempt throttle**; after several failures it locks for a while. Behind an HTTPS proxy the throttle uses the last
  address in `X-Forwarded-For` ([INSTALL.md](../../INSTALL.md)).
- Sessions use a cookie; behind an HTTPS proxy the cookie is `Secure`.
- **Use HTTPS** on any network that is not an isolated management network: without it passwords travel in clear text.

## Expected result

Each person logs in with their own account and role, and every relevant action is in the audit with its author.

## Common errors

| Symptom | What to check |
|---|---|
| An operator does not see an entry | Their role does not allow it (for example credentials and users belong to the administrator) |
| I forgot the administrator's password | Another administrator resets it, or use `create-admin` as above |
| I cannot find an action in the audit | Check the date filter; the purge keeps at least 30 days |

## Links

- Previous: [14 · AI](14-ia.md) · Next: [16 · System health](16-salud.md)
