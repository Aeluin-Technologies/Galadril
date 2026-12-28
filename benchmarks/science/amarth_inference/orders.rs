//! Frozen five-axis provider protocol. The driver owns every query and
//! checks the supplied order against the original graph and population.

use amarth_inference::{FixingOrder, import_orders};

use super::*;

fn size(input: &mut impl Read, maximum: usize) -> Check<usize> {
    let mut raw = [0];
    input.read_exact(&mut raw)?;
    let [value] = raw;
    let value = usize::from(value);
    if value > maximum {
        return Err("invalid order frame length".into());
    }
    Ok(value)
}

fn decode(input: &mut impl Read, axes: &Axes) -> Check<Vec<FixingOrder>> {
    let count = size(input, axes.len())?;
    let mut orders = Vec::with_capacity(count);
    for _ in 0..count {
        let width = size(input, axes.len())?;
        let mut bytes = [0; 5];
        input.read_exact(&mut bytes)?;
        let mut district = bytes
            .into_iter()
            .map(|index| {
                axes.get(usize::from(index)).copied().ok_or("foreign axis")
            })
            .collect::<Result<Vec<_>, _>>()?;
        let steps = district.split_off(width);
        orders.push(FixingOrder { district, steps });
    }
    Ok(orders)
}

fn evaluate(
    q: &Query<'_>,
    orders: &[FixingOrder],
    sample: Sample<'_>,
) -> Check<Option<Vec<f64>>> {
    if orders.is_empty() {
        // A provider refusal cannot stand in for a negative certificate.
        let proof = identify(q)?;
        return match verify(q, &proof)? {
            Verified::Obstruction(_) => Ok(None),
            Verified::Functional(_) => Err("unsupported refusal".into()),
        };
    }
    let proof = import_orders(q, orders)?;
    let Verified::Functional(f) = verify(q, &proof)? else {
        return Err("provider witness rejected".into());
    };
    Ok(Some(f.estimate(sample)?))
}

pub(super) fn run(input: &mut impl Read, out: &mut impl Write) -> Check<()> {
    for mask in 0..1024 {
        let (g, axes) = graph(mask, Family::Admg)?;
        let [_, _, _, x, y] = axes;
        let law = Revision::new(g.study().scope(), 6, u64::from(mask) + 1)?;
        let q = Query {
            graph: &g,
            law,
            premises: g.study().revision(),
            interventions: BTreeMap::from([(x, 1)]),
            outcomes: BTreeSet::from([y]),
        };
        let counts = read_counts(input)?;
        let sample = Sample {
            revision: law,
            axes: &axes,
            counts: &counts,
        };
        let orders = decode(input, &axes)?;
        let result = evaluate(&q, &orders, sample)
            .map_err(|error| format!("mask {mask} failed replay: {error}"))?;
        report(out, &format!("{mask}:2:1:all"), result.as_deref(), 1.0)?;
    }
    if input.read(&mut [0])? != 0 {
        return Err("trailing order data".into());
    }
    Ok(out.flush()?)
}
