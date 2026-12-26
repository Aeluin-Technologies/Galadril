//! Exercise the reducer independently of the replay admission cap.
use eskg_core::Error;

use super::{Row, pair};

#[test]
fn tied_rows_do_not_depend_on_tile_boundaries() -> Result<(), Error> {
    for width in [1, 2, 7, 127] {
        let mut rows: Vec<_> = (0..129).map(|_| Row::default()).collect();
        for start in (0..129).step_by(width) {
            for right in start..129 {
                for left in start..right.min(start + width) {
                    pair(&mut rows, left, right, &[1.], &[1.])?;
                }
            }
        }
        for (i, row) in rows.iter().enumerate() {
            let expected: Vec<_> = (0..129)
                .filter(|k| *k != i)
                .take(3)
                .map(|k| (k, 1.))
                .collect();
            assert_eq!(row.0, expected);
        }
    }
    Ok(())
}

#[test]
fn overflow_does_not_create_a_positive_neighbor() {
    let mut rows = [Row::default(), Row::default()];
    assert_eq!(
        pair(&mut rows, 0, 1, &[f64::MAX], &[2.]),
        Err(Error::InvalidTuple)
    );
    assert!(rows.iter().all(|row| row.0.is_empty()));
}
