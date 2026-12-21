#!/usr/bin/env bash
# Isolated test accounts, a disposable TLS trust root and ephemeral SSH host keys.
set -euo pipefail

cd_path="$TEST_TMPDIR"
postgres_image=postgres:17.6-alpine@sha256:ef257d85f76e48da1c64832459b59fcaba1a4dac97bf5d7450c77753542eee94
sftp_image=atmoz/sftp:alpine@sha256:4cb76cde79548347a17f4ff6c047c434bd138df9800376a93b374fd06c211005
db=$(docker run -d -p 127.0.0.1:15432:5432 -e POSTGRES_PASSWORD=fixture-only "$postgres_image")
ssh_server=""
cleanup() {
    docker rm -fv "$db" >/dev/null
    if [[ -n "$ssh_server" ]]; then docker rm -fv "$ssh_server" >/dev/null; fi
}
trap cleanup EXIT
ssh_server=$(docker run -d -p 127.0.0.1:10022:22 "$sftp_image" reader:fixture-only:1001:1001:data)
until docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null && \
      docker exec "$ssh_server" test -s /etc/ssh/ssh_host_ed25519_key.pub; do
    if (( SECONDS > 120 )); then exit 1; fi
    sleep 1
done
docker cp "$ssh_server:/etc/ssh/ssh_host_ed25519_key.pub" "$cd_path/current.pub"
docker exec "$ssh_server" ssh-keygen -q -t ed25519 -N '' -f /tmp/wrong
docker cp "$ssh_server:/tmp/wrong.pub" "$cd_path/wrong.pub"
docker exec "$ssh_server" sh -ec 'printf "\000\001\002\377" > /home/reader/data/item; ln -s item /home/reader/data/link'

openssl req -new -x509 -nodes -days 1 -newkey rsa:2048 -subj '/CN=fixture' \
    -addext 'subjectAltName=IP:127.0.0.1' -keyout "$cd_path/server.key" -out "$cd_path/server.crt" 2>/dev/null
docker cp "$cd_path/server.key" "$db:/tmp/server.key"
docker cp "$cd_path/server.crt" "$db:/tmp/server.crt"
docker exec "$db" sh -ec 'chown postgres /tmp/server.key; chmod 0600 /tmp/server.key'
docker exec -u postgres "$db" sh -ec 'cd "$PGDATA"; { echo "hostssl postgres weak all password"; cat pg_hba.conf; } > hba; mv hba pg_hba.conf'
docker exec -i "$db" psql --set ON_ERROR_STOP=1 -U postgres <<'SQL'
ALTER SYSTEM SET ssl_cert_file = '/tmp/server.crt';
ALTER SYSTEM SET ssl_key_file = '/tmp/server.key';
ALTER SYSTEM SET ssl = on;
SELECT pg_reload_conf();
CREATE ROLE reader WITH LOGIN PASSWORD 'fixture-only';
CREATE ROLE weak WITH LOGIN PASSWORD 'fixture-only';
CREATE SCHEMA acquisition;
CREATE TABLE acquisition.snapshots(selection text, content bytea);
INSERT INTO acquisition.snapshots VALUES ('item',decode('000102ff','hex')), ('duplicate','a'), ('duplicate','b');
GRANT USAGE ON SCHEMA acquisition TO reader, weak;
GRANT SELECT ON acquisition.snapshots TO reader, weak;
SQL
"$1" "$cd_path/current.pub" "$cd_path/wrong.pub" "$cd_path/server.crt" "$cd_path/store"
"$1" --jvm_flag="-Djavax.net.ssl.trustStore=$cd_path/store" --jvm_flag=-Djavax.net.ssl.trustStorePassword=changeit \
    "$cd_path/current.pub" "$cd_path/wrong.pub"
