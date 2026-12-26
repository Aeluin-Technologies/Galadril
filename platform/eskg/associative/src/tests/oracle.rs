//! Solve the stationary distribution for every unweighted 3-vertex digraph.
//! Six clears every possible row denominator. With restart 3/20 the
//! integer system is (120 I - 17 (6 P)^T) x = 18 e₀.
//! Each determinant fits in 6 × 120³, so integer arithmetic is exact.
type Column = [i32; 3];

fn determinant(
    [a, b, c]: Column,
    [d, e, f]: Column,
    [g, h, i]: Column,
) -> i32 {
    a * (e * i - f * h) - d * (b * i - c * h) + g * (b * f - c * e)
}

fn column(mut row: Column, identity: Column) -> Column {
    if row == [0; 3] {
        row = [1, 0, 0];
    }
    let denominator = row.iter().sum::<i32>();
    for (weight, diagonal) in row.iter_mut().zip(identity) {
        *weight = 120 * diagonal - 102 * *weight / denominator;
    }
    row
}

pub fn stationary([a, b, c]: [Column; 3]) -> [f64; 3] {
    let u = column(a, [1, 0, 0]);
    let v = column(b, [0, 1, 0]);
    let w = column(c, [0, 0, 1]);
    let rhs = [18, 0, 0];
    let divisor = determinant(u, v, w);
    assert_ne!(divisor, 0);
    [
        determinant(rhs, v, w),
        determinant(u, rhs, w),
        determinant(u, v, rhs),
    ]
    .map(|n| f64::from(n) / f64::from(divisor))
}

#[test]
fn absorbing_and_isolated() {
    assert_eq!(
        stationary([[0, 1, 0], [0, 1, 0], [0, 0, 0]]),
        [0.15, 0.85, 0.0]
    );
    assert_eq!(stationary([[0; 3]; 3]), [1.0, 0.0, 0.0]);
}
