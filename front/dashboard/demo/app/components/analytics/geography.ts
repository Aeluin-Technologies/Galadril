/** H3 v4.3.0 boundaries at resolution 4, generated once for the synthetic sites. */
interface SiteCell {
  siteId: string;
  index: string;
  city: string;
  center: readonly [number, number];
  boundary: readonly (readonly [number, number])[];
}

export const siteCells: readonly SiteCell[] = [
  {
    siteId: "lyon",
    city: "Lyon",
    index: "841f903ffffffff",
    center: [45.764, 4.8357],
    boundary: [
      [45.9059, 4.47509],
      [45.67917, 4.40593],
      [45.53927, 4.64746],
      [45.62583, 4.95913],
      [45.85279, 5.03013],
      [45.99297, 4.78763],
    ],
  },
  {
    siteId: "lille",
    city: "Lille",
    index: "84194d3ffffffff",
    center: [50.6292, 3.0573],
    boundary: [
      [50.88416, 3.41925],
      [50.83459, 3.10114],
      [50.61864, 3.03182],
      [50.45298, 3.27902],
      [50.50277, 3.59462],
      [50.71801, 3.66552],
    ],
  },
  {
    siteId: "nantes",
    city: "Nantes",
    index: "8418459ffffffff",
    center: [47.2184, -1.5536],
    boundary: [
      [47.60246, -1.65479],
      [47.5315, -1.96538],
      [47.30153, -2.01556],
      [47.14318, -1.7569],
      [47.21421, -1.44852],
      [47.44351, -1.39661],
    ],
  },
];

export const projectCoordinate = ([lat, lng]: readonly [number, number]) =>
  [32 + (lng + 5.2) * 21, 20 + (51.3 - lat) * 28] as const;

/** Simplified continental outline provides context for the indexed fixture cells. */
const mainland: readonly (readonly [number, number])[] = [
  [51.1, 2.53],
  [50.75, 1.55],
  [49.94, 1.15],
  [49.67, -1.84],
  [48.73, -1.57],
  [48.38, -4.78],
  [47.54, -3.27],
  [46.73, -1.86],
  [45.61, -1.35],
  [43.38, -1.76],
  [42.79, 0.18],
  [42.44, 3.18],
  [43.15, 3.03],
  [43.39, 5.42],
  [43.6, 7.52],
  [44.19, 7.67],
  [45.16, 6.93],
  [46.33, 6.12],
  [47.53, 7.58],
  [49.02, 8.19],
  [49.49, 5.52],
  [49.95, 4.15],
  [50.81, 3.13],
];

export const coordinatesToPolygon = (
  boundary: readonly (readonly [number, number])[],
) => boundary.map((point) => projectCoordinate(point).join(",")).join(" ");

export const mainlandPolygon = coordinatesToPolygon(mainland);
