//! Sharp identification sets for binary responses under consistency alone.

/// Compute plug-in limits on the average effect E[Y(1)−Y(0)] for complete
/// target counts indexed by `[treatment][response]`. Each missing response can
/// be zero or one independently. These are identification endpoints under
/// consistency alone, without sampling uncertainty. None means no
/// observations.
pub fn bounds([[c0, c1], [t0, t1]]: [[u32; 2]; 2]) -> Option<(f64, f64)> {
    let n = [c0, c1, t0, t1].into_iter().map(f64::from).sum::<f64>();
    (n > 0.0).then(|| {
        (
            -(f64::from(c1) + f64::from(t0)) / n,
            (f64::from(c0) + f64::from(t1)) / n,
        )
    })
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn equal_cells_and_missing_arm_still_have_bounds() {
        assert_eq!(bounds([[1, 1], [1, 1]]), Some((-0.5, 0.5)));
        assert_eq!(bounds([[1, 3], [0, 0]]), Some((-0.75, 0.25)));
        assert_eq!(bounds([[0; 2]; 2]), None);
    }

    #[test]
    fn sharpness_matches_all_binary_counterfactual_completions() {
        for encoded in 0_u32..256 {
            let mut cells = [[0_u32; 2]; 2];
            for (shift, count) in cells.iter_mut().flatten().enumerate() {
                *count = (encoded >> (shift * 2)) & 3;
            }
            let [[c0, c1], [t0, t1]] = cells;
            let size = c0 + c1 + t0 + t1;
            if size == 0 {
                continue;
            }
            let mut lo = 1.0_f64;
            let mut hi = -1.0_f64;
            for y1 in 0..=c0 + c1 {
                for y0 in 0..=t0 + t1 {
                    let effect = (f64::from(t1 + y1) - f64::from(c1 + y0)) /
                        f64::from(size);
                    lo = lo.min(effect);
                    hi = hi.max(effect);
                }
            }
            assert_eq!(bounds(cells), Some((lo, hi)));
        }
    }
}
