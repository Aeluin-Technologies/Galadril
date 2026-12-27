set -o pipefail
sha256sum -c - >&2 <<'HASHES'
@FROZEN@
HASHES
mkdir artifacts
width=2
if [ "$2" = 100 ]; then width=3; fi
assignments=(@ASSIGNMENT@)
if [[ " ${assignments[*]} " == *":sql "* ]]; then
    git -C /repository/gtfs-bench diff --exit-code --quiet HEAD -- utils/mysql5.sql
    mkdir -p /data/datasets/sql/1
    cp -- *.csv /data/datasets/sql/1/
    mysql --local-infile=1 -u root < /repository/gtfs-bench/utils/mysql5.sql >&2
fi
if [[ " ${assignments[*]} " == *":xml "* ]]; then
    converter=$(find / -xdev -name di-csv2xml -type f -print -quit)
    test -x "$converter"
fi
for pair in "${assignments[@]}"; do
    name=${pair%:*}
    fmt=${pair#*:}
    case "$fmt" in
        csv) continue ;;
        sql)
            mysql --default-character-set=utf8mb4 -u root --batch gtfs1 \
                -e "SELECT * FROM $name" > "artifacts/$name-00.sql"
            continue ;;
        json|xml) ;;
        *) exit 2 ;;
    esac
    tail -n +2 "$name.csv" | split -l 20000 -a "$width" -d - "$name-"
    for part in "$name"-[0-9]*; do
        { head -n 1 "$name.csv"; cat "$part"; } > chunk.tmp
        mv chunk.tmp chunk.csv
        if [ "$fmt" = json ]; then
            python3 -m csv2all -f json -i chunk.csv -o "artifacts/$part.json" >&2
        else
            "$converter" Category -i chunk.csv -o "artifacts/$part.xml" >&2
        fi
    done
done
tar -cf - -- AGENCY.csv CALENDAR.csv CALENDAR_DATES.csv FEED_INFO.csv FREQUENCIES.csv ROUTES.csv SHAPES.csv STOPS.csv STOP_TIMES.csv TRIPS.csv artifacts/*
