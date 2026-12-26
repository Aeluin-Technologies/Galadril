use super::*;

fn reference(kind: Kind, key: &str, rev: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "installation", kind, key, rev)
}

#[test]
fn parity_keeps_whole_tuples() -> Result<(), Error> {
    for tuples in [[0, 3, 5, 6], [1, 2, 4, 7]] {
        let mut rows = std::collections::BTreeMap::new();
        for n in tuples {
            let line = reference(Kind::Assertion, &n.to_string(), "v1")?;
            for bit in 0..3 {
                let target = reference(
                    Kind::Entity,
                    &((n >> bit) & 1).to_string(),
                    "v1",
                )?;
                let role = RoleOccurrence::new(
                    &bit.to_string(),
                    0,
                    Address::Exact(target),
                )?;
                rows.entry(line.clone()).or_insert_with(Vec::new).push(role);
            }
        }
        let mut recovered = Vec::new();
        for roles in rows.values() {
            let mut n = 0;
            for (bit, role) in roles.iter().enumerate() {
                n |= i32::from(role.address().stable().key() == "1") << bit;
            }
            recovered.push(n);
        }
        assert_eq!(recovered, tuples);
    }
    Ok(())
}
