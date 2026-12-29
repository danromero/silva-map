"""Give a person access: approved address, Access policies, a device token and its row, and the Worker secret Connect reads.

Run with the cf CLI signed in: scripts/cloud_add_person.py person@example.com "Device name"
Running it again for someone adds another token. It never prints a secret.

A new person is a guest, who sees the map and their own things. To let someone assign work or be given it, see plans/tasks-plan.md:
    scripts/cloud_add_person.py --role person@example.com worker "Name"
changes only that person's role and the name the task lists call them. It adds no token and touches no Access policy.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import property_config  # noqa: E402

# property.toml's [deploy].
DEPLOY = property_config.load().deploy
DATABASE = DEPLOY.d1_id
WORKER = DEPLOY.worker
PEOPLE_POLICY = "Approved people"
DEVICES_POLICY = "Approved devices"


def cf(*args):
    result = subprocess.run(["cf", *args], capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise SystemExit(f"cf {args[0]} {args[1]} failed: {result.stderr[-300:]}")
    return result.stdout


def parsed(text):
    start = min(i for i in (text.find("{"), text.find("[")) if i >= 0)
    return json.loads(text[start:])


def policy_named(name):
    for policy in parsed(cf("zero-trust", "access", "policies", "list")):
        if policy.get("name") == name:
            return policy
    raise SystemExit(f"No reusable policy named {name}")


def add_rule(policy, rule):
    if rule in policy["include"]:
        return
    body = {"name": policy["name"], "decision": policy["decision"], "include": policy["include"] + [rule]}
    cf("zero-trust", "access", "policies", "update", policy["id"], "--body", json.dumps(body))


ROLES = ("assigner", "worker", "guest")


def set_role(email, role, name):
    if role not in ROLES or "'" in email or "'" in name or "@" not in email or not name.strip():
        raise SystemExit(f"Usage: cloud_add_person.py --role person@example.com {'|'.join(ROLES)} \"Name\"")
    found = parsed(cf("d1", "query", DATABASE, "--sql", f"UPDATE allowed_emails SET role = '{role}', name = '{name.strip()}' WHERE email = '{email}' RETURNING role"))
    if '"role"' not in json.dumps(found):
        raise SystemExit("That address isn't on the list. Add the person first.")
    print(f"{name.strip()} is now {role}.")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--role":
        return set_role(sys.argv[2].strip().lower(), *sys.argv[3:5]) if len(sys.argv) == 5 else set_role("", "", "")
    email, name = sys.argv[1].strip().lower(), sys.argv[2]
    if "'" in email or "'" in name or "@" not in email:
        raise SystemExit("Unexpected address or name")
    cf("d1", "query", DATABASE, "--sql", f"INSERT OR IGNORE INTO allowed_emails (email, added_at) VALUES ('{email}', unixepoch() * 1000)")
    add_rule(policy_named(PEOPLE_POLICY), {"email": {"email": email}})
    token = parsed(cf("zero-trust", "access", "service-tokens", "create", "--name", name, "--duration", "8760h"))
    add_rule(policy_named(DEVICES_POLICY), {"service_token": {"token_id": token["id"]}})
    cf("d1", "query", DATABASE, "--sql", f"INSERT INTO device_tokens (client_id, email, name, added_at) VALUES ('{token['client_id']}', '{email}', '{name}', unixepoch() * 1000)")
    secret = "DEVICE_TOKEN_" + hashlib.sha256(email.encode()).hexdigest()[:16]
    value = json.dumps({"client_id": token["client_id"], "client_secret": token["client_secret"]})
    cf("workers", "secrets", "update", secret, "--script-name", WORKER, "--body", json.dumps({"name": secret, "type": "secret_text", "text": value}))
    print(f"Added {email}. Token expires {token.get('expires_at')}. They can now sign in and connect.")


if __name__ == "__main__":
    main()
