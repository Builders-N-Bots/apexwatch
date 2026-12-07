# Security policy

apexwatch watches people's homes, so security reports are taken seriously.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead:
[Report a vulnerability](https://github.com/Builders-N-Bots/apexwatch/security/advisories/new).

Include what an attacker could do, how to reproduce it, and the apexwatch version. You should get a reply
within a week. Fixes are released as soon as practical and credited to you unless you prefer otherwise.

## Supported versions

Only the latest release receives security fixes.

## Safe-use notes

* The dashboard and live stream have **no login unless you set** `server.username` / `server.password`.
  Do not expose port 8080 to the internet; use Tailscale (docs/TAILSCALE.md) or a VPN.
* Keep `config.yaml` and `secrets.env` private. They are listed in `.gitignore`; never commit them.
* The camera's own Wi-Fi uses the factory password `12345678` on most units. Anyone in range who knows it
  can view the camera. Place the camera and computer so that range is small, and change the password if
  your firmware allows it.
