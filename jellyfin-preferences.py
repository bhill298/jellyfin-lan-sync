"""Manage EnableUserPreferenceAccess on this Jellyfin site. No changes without an action and a target."""
import argparse
import getpass
import http.client
import json
import re
import secrets
import sys

# defaults
SITE = "jellyfin.lan"
FIELD = "EnableUserPreferenceAccess"
ADMIN_USER = "admin"


def call(args, path, authorization, body=None):
    conn = http.client.HTTPSConnection(args.site, timeout=15)
    try:
        conn.request("GET" if body is None else "POST", path,
                     None if body is None else json.dumps(body).encode(),
                     {"Authorization": authorization, "Content-Type": "application/json",
                      "Accept": "application/json"})
        response = conn.getresponse()
        data = response.read()
        if response.status not in (200, 204):
            raise RuntimeError(f"Jellyfin returned HTTP {response.status} for {path.split('/')[1]}.")
        return json.loads(data) if data else None
    finally:
        conn.close()


def run(args, auth):
    users = call(args, "/Users", auth)
    viewers = [u for u in users if u["Policy"]["IsAdministrator"] is False]
    if args.user:
        viewers = [u for u in viewers if u["Name"].casefold() == args.user.casefold()]
        if len(viewers) != 1:
            raise RuntimeError("Select one existing non-admin account by name.")
    if not viewers:
        print("No non-admin accounts found.")
    for u in viewers:
        name, uid = u["Name"], u["Id"]
        if not re.fullmatch(r"[0-9a-fA-F]{32}", uid):
            raise RuntimeError("Unexpected Jellyfin user ID.")
        path = "/Users/" + uid
        current = call(args, path, auth)
        policy = current["Policy"]
        if (current["Id"] != uid or current["Name"] != name or
                policy["IsAdministrator"] is not False or policy != u["Policy"] or
                type(policy[args.field]) is not bool):
            raise RuntimeError("Account details changed. Check the account and run again.")
        state = "enabled" if policy[args.field] else "disabled"
        if args.value is None or args.value == policy[args.field]:
            print(f"{name} has preference access {state}.")
            continue
        new_policy = {**policy, args.field: args.value}
        call(args, path + "/Policy", auth, new_policy)
        after = call(args, path, auth)["Policy"]
        if after != new_policy:
            raise RuntimeError(f"Review {name} in the dashboard. The saved policy differs from the request.")
        print(f"{name} now has preference access {'enabled' if args.value else 'disabled'}.")


def main():
    parser = argparse.ArgumentParser(description="List current viewer policies or change preference access. "
        "Disabling it also blocks password and profile picture changes. Admins are skipped.")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--user", metavar="NAME", help="Select one non-admin account.")
    target.add_argument("--all-viewers", action="store_true", help="Select all current non-admin accounts.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--disable", dest="value", action="store_const", const=False)
    action.add_argument("--enable", dest="value", action="store_const", const=True)
    parser.add_argument("--admin", default=ADMIN_USER, help=f"Jellyfin administrator username. Default {ADMIN_USER}.")
    parser.add_argument("--site", default=SITE, help=f"Jellyfin url. Default {SITE}.")
    parser.add_argument("--field", default=FIELD, help=f"Field to set. Default {FIELD}.")
    args = parser.parse_args()
    if args.value is not None and not (args.user or args.all_viewers):
        parser.error("Choose --user NAME or --all-viewers for a change.")
    client = ('MediaBrowser Client="Preference settings", Device="Local console", '
              f'DeviceId="prefs-{secrets.token_hex(10)}", Version="1"')
    session = call(args, "/Users/AuthenticateByName", client, {
        "Username": args.admin, "Pw": getpass.getpass(f"Jellyfin password for {args.admin} on {args.site}: ")})
    auth = client + ', Token="' + session["AccessToken"] + '"'
    try:
        if session["User"]["Policy"]["IsAdministrator"] is not True:
            raise RuntimeError("Sign in as a Jellyfin administrator.")
        if args.value is None:
            print("Preview only. No policies will change.")
        run(args, auth)
    finally:
        call(args, "/Sessions/Logout", auth, {})


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, KeyError, ValueError, http.client.HTTPException) as err:
        sys.exit(str(err))
