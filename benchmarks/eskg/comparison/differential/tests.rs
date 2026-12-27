//! An update may change a set but cannot leave negative or duplicate weight.

use super::*;

#[test]
fn signed_updates_change_a_set_once() -> Result<()> {
    let mut keys = BTreeSet::new();
    update(&mut keys, (0, 3, 0), 1)?;
    ensure!(update(&mut keys, (0, 3, 0), 1).is_err());
    update(&mut keys, (0, 3, 0), -1)?;
    ensure!(update(&mut keys, (0, 3, 0), -1).is_err());
    ensure!(update(&mut keys, (0, 3, 0), 2).is_err());
    Ok(())
}
