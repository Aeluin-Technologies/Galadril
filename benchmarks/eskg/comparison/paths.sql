-- Prefix-local least fixed point. UNION removes cyclic duplicates.
WITH RECURSIVE frames AS (
    SELECT * FROM unnest($1::int[], $2::int[]) WITH ORDINALITY AS f(pos, neg, id)
), edges AS (
    SELECT id, k / 4 AS x, k % 4 AS y FROM frames
    CROSS JOIN generate_series(0,15) k WHERE (pos & (1 << k)) <> 0
), opposed AS (
    SELECT id, k / 4 AS x, k % 4 AS y FROM frames
    CROSS JOIN generate_series(0,15) k WHERE (neg & (1 << k)) <> 0
), reach(id,x,y) AS (
    SELECT id,x,y FROM edges
    UNION
    SELECT r.id,r.x,e.y FROM reach r JOIN edges e ON e.id=r.id AND r.y=e.x
), refuted AS (
    SELECT id,x,y FROM opposed
), extensions AS (
    SELECT r.id,bit_or(1::bigint << (16*r.x+4*r.y+e.y)) AS mask
    FROM reach r JOIN edges e ON r.id=e.id AND r.y=e.x
    GROUP BY r.id
)
SELECT f.id,coalesce(r.mask,0),coalesce(n.mask,0),coalesce(x.mask,0),
       coalesce(s.mask,0),coalesce(o.mask,0)
FROM frames f
LEFT JOIN (SELECT id,bit_or(1 << (4*x+y)) AS mask FROM reach GROUP BY id) r USING(id)
LEFT JOIN (SELECT id,bit_or(1 << (4*x+y)) AS mask FROM refuted GROUP BY id) n USING(id)
LEFT JOIN extensions x USING(id)
LEFT JOIN (SELECT id,bit_or(1 << (4*x+y)) AS mask FROM edges GROUP BY id) s USING(id)
LEFT JOIN (SELECT id,bit_or(1 << (4*x+y)) AS mask FROM opposed GROUP BY id) o USING(id)
ORDER BY f.id
