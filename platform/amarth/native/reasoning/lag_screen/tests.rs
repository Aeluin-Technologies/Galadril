//! Counterexamples for orientation, clock aliasing and support.
use super::*;

#[test]
fn transport_preserves_lag_and_never_orients_backwards()
-> Result<(), Box<dyn std::error::Error>> {
    let mut x = 0.0;
    let mut y = 0.0;
    let mut z = 0.0;
    let mut previous = 0.0;
    let mut rows = Vec::new();
    for i in 1..=128 {
        let change = f64::from((i * 37 * i + 17) % 113);
        x += change;
        y += previous;
        z += f64::from(i % 7);
        rows.push([x, y, z]);
        previous = change;
    }
    let result = run(rows)?;
    let mut found = false;
    for edge in result.edges() {
        let (source, target) = edge.direction().ok_or("direction")?;
        assert!(source.tick() < target.tick());
        if source.key() == 1 && target.key() == 2 && edge.lag() == Some(1) {
            found = true;
        }
    }
    assert!(found);
    Ok(())
}

#[test]
fn unusable_channels_refuse_the_whole_fit() {
    assert!(run(vec![[0.0; 3]; 64]).is_err());
    assert!(run(vec![[f64::NAN; 3]; 64]).is_err());
    assert!(run(vec![[0.0; 3]; 2]).is_err());
}
