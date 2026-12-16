# Slop Letter on a VPS in 10 minutes

Start with a Linux VPS, Docker Engine 28 or newer, Docker Compose v2 or newer, and the project files in a private directory. Run the commands there. DNS propagation and sender verification can take longer. Include `.env.example` when copying the project because `.gitignore` excludes `.env*`.

## 1. Point DNS and verify mail

- Point an A record such as `letter.example.com` at the server's public IPv4. Only publish AAAA if IPv6 reaches the same server. Allow TCP 80 and 443, optionally UDP 443 for HTTP/3, and restrict SSH to trusted addresses. Keep 8765 and 8766 closed.
- Verify the sender domain with your SMTP provider. Add its SPF mechanism to the domain's single SPF TXT record and publish its DKIM selector records exactly as supplied. For a new sending domain, start with TXT `v=DMARC1; p=none` at `_dmarc.example.com` for a sender like `letter@example.com`. Keep existing stricter policies. Check alignment before bulk sending.
- Confirm outbound TCP 587 works and obtain STARTTLS credentials.

## 2. Start the stack

On a fresh installation, create the bind mounts for the image's non-root user. For a migration, stop writers first and give UID 10001 access to all restored database and report files.

```sh
sudo install -d -m 0700 -o 10001 -g 10001 data reports
cp .env.example .env
chmod 600 .env
nano .env
docker compose config --quiet
docker compose up -d
docker compose ps
docker compose logs --tail=30 caddy scheduler
```

Set `DOMAIN` to the bare hostname and `SITE_URL` to its full HTTPS origin. Fill in all SMTP fields and single-quote passwords containing dollar signs. Keep `TZ=Europe/Paris`. Caddy obtains and renews certificates automatically. Replace the example domain below and expect 200 then 404.

```sh
curl -sS -o /dev/null -w '%{http_code}\n' https://letter.example.com/fr/
curl -sS -o /dev/null -w '%{http_code}\n' https://letter.example.com/desk
```

## 3. Open the private desk

Run this on your laptop and keep the connection open.

```sh
ssh -L 8766:127.0.0.1:8766 user@vps
```

Visit [the desk](http://127.0.0.1:8766/desk). You can use the VPS's Tailscale name as the SSH destination. Only trusted users should have VPS access. The desk has no login. Docker publishes it on host loopback only and forwards to a dedicated container network separate from Caddy.

## 4. Review and send

The scheduler runs discovery and writes the briefing at 06:00 Paris time, including daylight saving changes. To run immediately or catch up after downtime, use the following command and inspect the JSON for partial failures.

```sh
docker compose exec scheduler python scheduler_daily.py --run-now
```

Review `reports/latest-briefing.json` and the dated Markdown report. Check the sponsor, issue and recipients in the desk. **Mail requires an explicit send**, including subscription confirmations. The command processes the entire eligible queue.

```sh
docker compose exec site python delivery.py --send
```

For a native installation with the same database, dependencies installed and the SMTP and SITE_URL variables already exported, use `.venv/bin/python delivery.py --send` instead.

## Maintenance

Back up `data/` and `reports/` privately with the application services stopped for a consistent SQLite copy. Preserve Caddy's named volumes. After updating the source, run `docker compose up -d --build`. Check `docker compose logs --tail=100 scheduler` for daily results.
