set -o pipefail
git -C /repository/gtfs-bench diff --exit-code --quiet HEAD -- utils/mysql5.sql
sha256sum -c - >&2 <<'HASHES'
@FROZEN@
HASHES
mkdir -p /data/datasets/sql/1
cp -- *.csv /data/datasets/sql/1/
mysql --local-infile=1 -u root < /repository/gtfs-bench/utils/mysql5.sql >&2
query() {
    mysql -u root --batch --skip-column-names --raw gtfs1 -e "$1"
}
for file in *.csv; do
    table=${file%.csv}
    query "SELECT '$table', COUNT(*) FROM $table"
done > counts.tsv
query "SELECT R.route_id, COUNT(*)
       FROM STOP_TIMES V JOIN STOPS S ON V.stop_id=S.stop_id
       JOIN TRIPS T ON V.trip_id=T.trip_id JOIN ROUTES R ON T.route_id=R.route_id
       GROUP BY R.route_id ORDER BY R.route_id" > result.tsv
files=(counts.tsv result.tsv STOP_TIMES.csv STOPS.csv ROUTES.csv TRIPS.csv)
if [ "$3" = mixed ]; then
    query 'SELECT route_id FROM ROUTES ORDER BY route_id' > routes.tsv
    converter=$(find / -xdev -name di-csv2xml -type f -print -quit)
    test -x "$converter"
    "$converter" Category -i TRIPS.csv -o TRIPS.xml >&2
    tail -n +2 STOP_TIMES.csv | split -l 20000 -d - visits-
    for part in visits-??; do
        { head -n 1 STOP_TIMES.csv; cat "$part"; } > chunk.csv
        python3 -m csv2all -f json -i chunk.csv -o "$part.json" >&2
    done
    files+=(routes.tsv TRIPS.xml visits-??.json)
fi
tar -cf - -- "${files[@]}"
