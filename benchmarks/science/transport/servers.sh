#!/usr/bin/env bash
# A private Linux runner with Docker. All endpoints bind to loopback.
set -euo pipefail
umask 077
client=$(realpath "$1")
if [[ $# == 2 ]]; then
    exec <"$2"
elif [[ $# != 1 ]]; then
    exit 2
fi
work=$(mktemp -d "${TEST_TMPDIR:-/tmp}/scientific.XXXXXXXX")
cd "$work"
containers=()
cleanup() {
    if ((${#containers[@]})); then docker rm -fv "${containers[@]}" >/dev/null; fi
    rm -f -- snapshot password server.key server.crt current.pub trust
    rmdir "$work"
}
trap cleanup EXIT
head -c 524289 > snapshot
[[ -s snapshot && $(wc -c < snapshot) -le 524288 ]]
postgres_image=postgres:17.6-alpine@sha256:ef257d85f76e48da1c64832459b59fcaba1a4dac97bf5d7450c77753542eee94
sftp_image=atmoz/sftp:alpine@sha256:4cb76cde79548347a17f4ff6c047c434bd138df9800376a93b374fd06c211005
broker_image=redpandadata/redpanda:v26.2.2@sha256:468bd13a9f2bd24794cb7fddc867c767fb1008b9a07b297b89fde48c564d7d96
reader=$(openssl rand -hex 24)
printf '%s' "$reader" >password
db=$(docker run -d -p 127.0.0.1:15432:5432 -e POSTGRES_PASSWORD="$(openssl rand -hex 24)" "$postgres_image")
containers+=("$db")
ssh_server=$(docker run -d -p 127.0.0.1:10022:22 "$sftp_image" "reader:$reader:1001:1001:data")
containers+=("$ssh_server")
broker=$(docker run -d -p 127.0.0.1:19092:19092 "$broker_image" redpanda start --mode dev-container \
    --smp 1 --memory 512M --node-id 0 --kafka-addr internal://127.0.0.1:9092,external://0.0.0.0:19092 \
    --advertise-kafka-addr internal://127.0.0.1:9092,external://127.0.0.1:19092)
containers+=("$broker")
deadline=$((SECONDS+90))
until docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null && \
      docker exec "$ssh_server" test -s /etc/ssh/ssh_host_ed25519_key.pub && \
      docker exec "$broker" rpk cluster health --exit-when-healthy >/dev/null 2>&1; do
    (( SECONDS < deadline )) || exit 1
    sleep 1
done
docker exec "$broker" rpk topic create snapshot --partitions 1 --replicas 1
docker cp "$ssh_server:/etc/ssh/ssh_host_ed25519_key.pub" current.pub
docker exec -i "$ssh_server" sh -ec 'cat >/home/reader/data/item; chmod 0444 /home/reader/data/item' <snapshot
openssl req -new -x509 -nodes -days 1 -newkey rsa:2048 -subj '/CN=fixture' \
    -addext 'subjectAltName=IP:127.0.0.1' -keyout server.key -out server.crt 2>/dev/null
docker cp server.key "$db:/tmp/server.key"
docker cp server.crt "$db:/tmp/server.crt"
docker cp snapshot "$db:/tmp/snapshot"
docker exec "$db" sh -ec 'chown postgres /tmp/server.key /tmp/server.crt /tmp/snapshot; chmod 0600 /tmp/server.key /tmp/server.crt /tmp/snapshot'
docker exec -i "$db" psql --set ON_ERROR_STOP=1 -U postgres <<SQL
ALTER SYSTEM SET ssl_cert_file = '/tmp/server.crt';
ALTER SYSTEM SET ssl_key_file = '/tmp/server.key';
ALTER SYSTEM SET ssl = on;
SELECT pg_reload_conf();
CREATE ROLE reader WITH LOGIN PASSWORD '$reader';
CREATE SCHEMA acquisition;
CREATE TABLE acquisition.snapshots(selection text PRIMARY KEY, content bytea NOT NULL);
INSERT INTO acquisition.snapshots VALUES ('item', pg_read_binary_file('/tmp/snapshot'));
GRANT USAGE ON SCHEMA acquisition TO reader;
GRANT SELECT ON acquisition.snapshots TO reader;
SQL
"$client" --trust
"$client" --jvm_flag="-Djavax.net.ssl.trustStore=$work/trust" --jvm_flag=-Djavax.net.ssl.trustStorePassword=changeit <snapshot
