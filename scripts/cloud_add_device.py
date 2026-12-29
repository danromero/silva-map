"""Give this Mac its own device token, for scripts that read the hosted service: an Access service token, its place in the
devices policy, its row, and a copy in the Mac's Keychain. It never prints the secret.

Run from the repository root, with the cf CLI signed in and on the PATH: scripts/cloud_add_device.py person@example.com "Device name"
Unlike scripts/cloud_add_person.py, it leaves the person's phone token and the Worker secret Connect reads alone.
"""
import re
import subprocess
import sys

from cloud_add_person import DATABASE, DEPLOY, DEVICES_POLICY, add_rule, cf, parsed, policy_named

KEYCHAIN_SERVICE = DEPLOY.keychain_desktop
SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


def keep_in_keychain(client_id, client_secret):
    """Sent over stdin, so the secret never appears in a process list."""
    if not SAFE.match(client_id) or not SAFE.match(client_secret):
        raise SystemExit("Unexpected characters in the token. Nothing was saved to the Keychain.")
    command = f"add-generic-password -U -s {KEYCHAIN_SERVICE} -a {client_id} -w {client_secret}\n"
    result = subprocess.run(["/usr/bin/security", "-i"], input=command, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise SystemExit("Couldn't save the token to the Keychain.")


def main():
    email, name = sys.argv[1].strip().lower(), sys.argv[2]
    if "'" in email or "'" in name or "@" not in email:
        raise SystemExit("Unexpected address or name")
    token = parsed(cf("zero-trust", "access", "service-tokens", "create", "--name", name, "--duration", "8760h"))
    # First, because Cloudflare shows the secret only once.
    keep_in_keychain(token["client_id"], token["client_secret"])
    add_rule(policy_named(DEVICES_POLICY), {"service_token": {"token_id": token["id"]}})
    cf("d1", "query", DATABASE, "--sql", f"INSERT INTO device_tokens (client_id, email, name, added_at) VALUES ('{token['client_id']}', '{email}', '{name}', unixepoch() * 1000)")
    print(f"Added {name} for {email}. Token expires {token.get('expires_at')}. It's in the Keychain as {KEYCHAIN_SERVICE}.")


if __name__ == "__main__":
    main()
