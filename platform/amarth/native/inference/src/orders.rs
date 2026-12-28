//! Import nested fixing witnesses without invoking the native order search.

use super::{
    Block, Error, Expression, Family, Fix, Proof, Query, Set, VariableId,
    Verified, replay, verify,
};

/// An untrusted district and ordered list of eliminations in the host's
/// variable namespace. Preserve duplicate entries until validation.
#[derive(Debug, Eq, PartialEq)]
pub struct FixingOrder {
    /// Claimed remaining random vertices.
    pub district: Vec<VariableId>,
    /// Elimination order for the complement, starting with all vertices.
    pub steps: Vec<VariableId>,
}

impl FixingOrder {
    fn block(
        &self,
        query: &Query<'_>,
        vertices: &Set,
    ) -> Result<Block, Error> {
        if self.district.is_empty() ||
            self.district.len() > vertices.len() ||
            self.steps.len() != vertices.len() - self.district.len()
        {
            return Err(Error::InvalidProof);
        }

        let mut random = vertices.clone();
        let mut steps = Vec::with_capacity(self.steps.len());
        for &node in &self.steps {
            if !random.contains(&node) {
                return Err(Error::InvalidProof);
            }
            // The provider supplies the order only. Derive each denominator
            // from the random set *before* removing the selected vertex.
            let below = replay::descendants(query.graph, &random, node)?;
            steps.push(Fix {
                node,
                given: &random - &below,
            });
            random.remove(&node);
        }
        let district: Set = self.district.iter().copied().collect();
        if district != random {
            return Err(Error::InvalidProof);
        }
        Ok(Block { district, steps })
    }
}

/// Check the provider's actual orders for a marginal finite ADMG query.
/// The host must authenticate the mapping to scoped variables and bind
/// the reply to its request. Only the derived fixing functional is checked.
/// A symbolic expression or a Boolean refusal needs separate evidence.
///
/// # Errors
/// Returns the query validation error, [Error::Unsupported] outside the
/// ADMG profile, or [Error::InvalidProof] for missing or illegal steps,
/// districts or coverage. Never searches for a replacement witness.
pub fn import_orders<'g>(
    query: &Query<'g>,
    orders: &[FixingOrder],
) -> Result<Proof<'g>, Error> {
    let vertices = query.validate()?;
    if query.graph.family() != Family::Admg {
        return Err(Error::Unsupported);
    }
    if orders.is_empty() || orders.len() > vertices.len() {
        return Err(Error::InvalidProof);
    }
    let mut ancestors = Set::new();
    let mut blocks = Vec::with_capacity(orders.len());
    for order in orders {
        let block = order.block(query, &vertices)?;
        ancestors.extend(&block.district);
        blocks.push(block);
    }
    let proof = Proof {
        query: query.clone(),
        expression: Expression::Product { ancestors, blocks },
    };
    match verify(query, &proof)? {
        Verified::Functional(_) => Ok(proof),
        Verified::Obstruction(_) => Err(Error::InvalidProof),
    }
}
