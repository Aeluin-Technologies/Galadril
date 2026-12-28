//! Splice attacks on individually valid GOL reads from different reviews.

use super::*;

fn refuses_splice(
    change: impl FnOnce(&mut Study, Evidence<'_>) -> Result<(), Error>,
) -> Result<(), Error> {
    let source = layout::reference()?;
    let input = source.evidence();
    let mut run = trial(input, "yates_1931_v1")?;
    let [model, identification, _]: [Slot; 3] = slots(&run, input, input)?
        .try_into()
        .map_err(|_| "missing roles")?;
    run.kinds = &["Estimate"];
    change(&mut run, input)?;
    let estimate =
        slots(&run, input, input)?.pop().ok_or("missing estimate")?;
    assert!(
        Dossier::checked(input, [model, identification, estimate]).is_err()
    );
    Ok(())
}

#[test]
fn same_obligation_union_does_not_authorize_swapping_control_and_seal()
-> Result<(), Error> {
    refuses_splice(|run, evidence| {
        run.seal_override = Some(run.control);
        run.control = Sha256::new()
            .chain_update("Estimate")
            .chain_update(evidence.canonical()?)
            .finalize()
            .into();
        Ok(())
    })
}

#[test]
fn a_common_destination_name_does_not_imply_a_common_flow() -> Result<(), Error>
{
    refuses_splice(|run, _| {
        run.classification = Classification::Confidential;
        Ok(())
    })
}

#[test]
fn estimate_cannot_reuse_the_identification_seal() -> Result<(), Error> {
    refuses_splice(|run, evidence| {
        run.seal_override = Some(
            Sha256::new()
                .chain_update("Identification")
                .chain_update(evidence.canonical()?)
                .finalize()
                .into(),
        );
        Ok(())
    })
}
