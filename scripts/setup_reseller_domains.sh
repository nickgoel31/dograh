#!/bin/bash
# Make every reseller's address work: <name>.swarvoai.com, served by the new app with a wildcard certificate. Safe to run again.
#
#   bash ~/dograh/scripts/setup_reseller_domains.sh                  # base domain = PUBLIC_HOST without "app."
#   bash ~/dograh/scripts/setup_reseller_domains.sh swarvoai.com
#
# Before you run it:
#   1. In Cloudflare DNS add  Type A, Name "*", Value = this server's IP, Proxy status = DNS only (grey cloud).
#   2. In Cloudflare create an API token (My Profile > API Tokens > Edit zone DNS template, only for your domain) and put it in
#      ~/.secrets/cloudflare.ini  as one line:   dns_cloudflare_api_token = YOUR_TOKEN        then:  chmod 600 ~/.secrets/cloudflare.ini
#      (the token stays on the server; this script never prints it)
# What it does: backs up .env and the certificate, gets ONE certificate for the base domain and *.base domain (which covers app, old, chat, bot, meet and every reseller)
# (checked by Let's Encrypt through DNS, so the website stays up), installs it, adds a renewal hook, re-renders nginx and checks the result.
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/dograh}"
CF_INI="${CF_INI:-$HOME/.secrets/cloudflare.ini}"
BACKUPS="$HOME/backups"
STAMP="$(date +%Y%m%d-%H%M%S)"
cd "$APP_DIR"
[ -f .env ] || { echo "Can't find $APP_DIR/.env"; exit 1; }

set_env() { if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >> .env; fi; }
APP_HOST="$(grep '^PUBLIC_HOST=' .env | cut -d= -f2-)"
OLD_HOST="$(grep '^OLD_UI_HOST=' .env | cut -d= -f2- || true)"
BASE="${1:-${APP_HOST#app.}}"
[ -n "$APP_HOST" ] && [ -n "$BASE" ] || { echo "Give the base domain, e.g.  bash $0 swarvoai.com"; exit 1; }

[ -f "$CF_INI" ] || { echo "Missing $CF_INI. See the top of this script for how to create it."; exit 1; }
[ "$(stat -c %a "$CF_INI")" = "600" ] || { echo "Run:  chmod 600 $CF_INI   (it holds a secret)"; exit 1; }
grep -q '^dns_cloudflare_api_token *=' "$CF_INI" || { echo "$CF_INI must contain a line:  dns_cloudflare_api_token = YOUR_TOKEN"; exit 1; }

SERVER_IP="$(curl -s https://ifconfig.me || true)"
PROBE="reseller-check-$RANDOM.$BASE"
FOUND_IP="$(getent hosts "$PROBE" | awk '{print $1}' | head -1 || true)"
echo "Base domain:  $BASE      App: $APP_HOST      Classic: ${OLD_HOST:-none}"
echo "This server:  ${SERVER_IP:-unknown}      A random name under *.$BASE points to: ${FOUND_IP:-nothing yet}"
if [ -z "$FOUND_IP" ] || { [ -n "$SERVER_IP" ] && [ "$FOUND_IP" != "$SERVER_IP" ]; }; then
  echo
  echo "The wildcard DNS record isn't there yet. In Cloudflare add:  Type A, Name *, Value ${SERVER_IP:-the server address}, DNS only (grey cloud)."
  echo "Wait a few minutes, then run this again. Nothing was changed."
  exit 1
fi
read -r -p "Email for Let's Encrypt notices: " EMAIL
[ -n "$EMAIL" ] || { echo "An email is required."; exit 1; }
read -r -p "This replaces the website's certificate with one that also covers *.$BASE. Type YES to continue: " ok
[ "$ok" = "YES" ] || { echo "Stopped. Nothing was changed."; exit 0; }

echo; echo "== 1/5 Backups (in $BACKUPS)"
mkdir -p "$BACKUPS" && chmod 700 "$BACKUPS"
cp .env "$BACKUPS/env-before-resellers-$STAMP" && chmod 600 "$BACKUPS/env-before-resellers-$STAMP"
sudo cp -r certs "$BACKUPS/certs-before-resellers-$STAMP" 2>/dev/null || true
[ -f /etc/letsencrypt/renewal-hooks/deploy/dograh-reload.sh ] && sudo cp /etc/letsencrypt/renewal-hooks/deploy/dograh-reload.sh "$BACKUPS/renewal-hook-before-resellers-$STAMP" || true

echo; echo "== 2/5 One certificate for $BASE and *.$BASE (covers app, old, chat, bot, meet and every reseller)"
sudo apt-get install -y -qq certbot python3-certbot-dns-cloudflare
# Let's Encrypt refuses a name that the wildcard already covers, so app, old, chat, bot, meet... are all covered by *.$BASE and are not listed.
sudo certbot certonly --dns-cloudflare --dns-cloudflare-credentials "$CF_INI" --dns-cloudflare-propagation-seconds 40 \
  --non-interactive --agree-tos --email "$EMAIL" --cert-name "$APP_HOST" --renew-by-default -d "$BASE" -d "*.$BASE"
sudo cp "/etc/letsencrypt/live/$APP_HOST/fullchain.pem" certs/local.crt
sudo cp "/etc/letsencrypt/live/$APP_HOST/privkey.pem" certs/local.key
sudo chmod 644 certs/local.crt certs/local.key

echo; echo "== 3/5 Renewal hook (copies the new certificate in and restarts nginx)"
sudo tee /etc/letsencrypt/renewal-hooks/deploy/dograh-reload.sh >/dev/null <<HOOK
#!/bin/bash
cp /etc/letsencrypt/live/$APP_HOST/fullchain.pem $APP_DIR/certs/local.crt
cp /etc/letsencrypt/live/$APP_HOST/privkey.pem $APP_DIR/certs/local.key
chmod 644 $APP_DIR/certs/local.crt $APP_DIR/certs/local.key
cd $APP_DIR
docker compose --profile remote restart nginx 2>/dev/null || true
HOOK
sudo chmod +x /etc/letsencrypt/renewal-hooks/deploy/dograh-reload.sh
sudo certbot renew --dry-run --quiet && echo "Renewal check passed." || echo "Renewal check FAILED: look at 'sudo certbot renew --dry-run' before the certificate expires in about 90 days."

echo; echo "== 4/5 Settings in .env, then nginx"
set_env RESELLER_BASE_DOMAIN "$BASE"
sudo docker compose --profile remote up -d dograh-init nginx
sudo docker exec nginx_https nginx -t
sudo docker exec nginx_https nginx -s reload
sudo docker compose --profile remote up -d api   # picks up the base domain (a brief pause for calls in progress)

echo; echo "== 5/5 Checking"
echo "Certificate covers:"; openssl x509 -in certs/local.crt -noout -ext subjectAltName | tr ',' '\n' | sed 's/^ */  /'
for h in "$APP_HOST" "${OLD_HOST:-}" "check-$RANDOM.$BASE"; do
  [ -n "$h" ] && { printf '  %-40s ' "https://$h/"; curl -s -o /dev/null -w "HTTP %{http_code}\n" "https://$h/" || echo "no answer"; }
done
echo
echo "Done. A reseller who is switched on is now live at https://<their name>.$BASE/"
echo "If something is wrong, restore:  cp $BACKUPS/env-before-resellers-$STAMP .env  and  sudo cp -r $BACKUPS/certs-before-resellers-$STAMP/* certs/  then  sudo docker compose --profile remote up -d dograh-init nginx"
