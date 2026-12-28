CREATE TABLE inputs(f INT, x INT, y INT, polarity INT);
CREATE LOCAL VIEW edges AS SELECT f,x,y FROM inputs WHERE polarity = 0;
CREATE LOCAL VIEW opposed AS SELECT f,x,y FROM inputs WHERE polarity = 1;
DECLARE RECURSIVE VIEW reachable(f INT, x INT, y INT);
CREATE LOCAL VIEW path_step AS
SELECT r.f, r.x, e.y FROM reachable r JOIN edges e ON r.f=e.f AND r.y=e.x;
CREATE MATERIALIZED VIEW reachable AS
(SELECT f,x,y FROM edges) UNION (SELECT f,x,y FROM path_step);
CREATE MATERIALIZED VIEW witnesses AS
SELECT f, 0 AS kind, 4*x+y AS pos FROM reachable
UNION ALL SELECT f, 1, 4*x+y FROM opposed
UNION ALL SELECT r.f, 2, 16*r.x+4*r.y+e.y
FROM reachable r JOIN edges e ON r.f=e.f AND r.y=e.x
UNION ALL SELECT f, 3, 4*x+y FROM edges
UNION ALL SELECT f, 4, 4*x+y FROM opposed
UNION ALL SELECT f, 5, 0 FROM inputs WHERE polarity=2;
