package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;

/** Bounded WGS84 positions, including antimeridian-crossing bounding boxes. */
final class Geometry {
    private Geometry() {}

    static void validate(JsonNode geometry) throws Rejected {
        if (geometry.has("crs")) throw new Rejected();
        var coordinates = geometry.path("coordinates");
        switch (geometry.path("type").asText("")) {
            case "Point" -> position(coordinates);
            case "MultiPoint" -> line(coordinates, 1);
            case "LineString" -> line(coordinates, 2);
            case "MultiLineString" -> {
                requireArray(coordinates, 1);
                for (var segment : coordinates) line(segment, 2);
            }
            case "Polygon" -> polygon(coordinates);
            case "MultiPolygon" -> {
                requireArray(coordinates, 1);
                for (var part : coordinates) polygon(part);
            }
            default -> throw new Rejected();
        }
    }

    static void bounds(JsonNode box) throws Rejected {
        if (!box.isArray() || (box.size() != 4 && box.size() != 6)) throw new Rejected();
        int dimensions = box.size() / 2;
        for (int i = 0; i < dimensions; i++) {
            double lower = ordinate(box.path(i), i);
            double upper = ordinate(box.path(i + dimensions), i);
            if (i > 0 && lower > upper) throw new Rejected();
        }
    }

    private static void polygon(JsonNode polygon) throws Rejected {
        requireArray(polygon, 1);
        for (var ring : polygon) {
            line(ring, 4);
            if (!ring.path(0).equals(ring.path(ring.size() - 1))) throw new Rejected();
        }
    }

    private static void line(JsonNode line, int minimum) throws Rejected {
        requireArray(line, minimum);
        for (var point : line) position(point);
    }

    private static void requireArray(JsonNode array, int minimum) throws Rejected {
        if (!array.isArray() || array.size() < minimum) throw new Rejected();
    }

    private static void position(JsonNode position) throws Rejected {
        requireArray(position, 2);
        if (position.size() > 3) throw new Rejected();
        for (int i = 0; i < position.size(); i++) ordinate(position.path(i), i);
    }

    private static double ordinate(JsonNode coordinate, int axis) throws Rejected {
        double value = coordinate.doubleValue();
        if (!coordinate.isNumber() || !Double.isFinite(value)
                || (axis == 0 && Math.abs(value) > 180)
                || (axis == 1 && Math.abs(value) > 90)) throw new Rejected();
        return value;
    }
}
