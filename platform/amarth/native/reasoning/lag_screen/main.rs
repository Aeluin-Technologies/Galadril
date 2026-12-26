//! Offline three-channel lag screen. Observational associations only.
#![forbid(unsafe_code)]
use std::io::{self, Read, Write};

use amarth_discovery::{
    Budget, Decision, Discover, Error, Evidence, PcStable, Premises, Query,
    Request, Stop,
};
use amarth_graph::{
    CandidateGraph, CheckedGraph, Domain, Edge, Family, Limits, Revision,
    Role, Scope, Study, Variable, VariableId,
};
#[cfg(test)]
mod tests;

struct Window(Vec<[f64; 3]>);

impl Evidence for Window {
    fn check(&self, request: &Request) -> Result<(), Stop> {
        if request.variables.len() != 3 ||
            !(32..=512).contains(&self.0.len()) ||
            self.0.iter().flatten().any(|v| !v.is_finite())
        {
            return Err(Stop::InvalidResponse);
        }
        Ok(())
    }

    fn test(&mut self, _: &Query) -> Result<Decision, Stop> {
        Err(Stop::Unavailable)
    }
}

fn changes(rows: &[[f64; 3]], column: usize) -> Result<Vec<f64>, Error> {
    rows.windows(2)
        .map(|pair| {
            let [a, b] = pair else {
                return Err(Error::Incompatible);
            };
            let delta = b.get(column).ok_or(Error::Incompatible)? -
                a.get(column).ok_or(Error::Incompatible)?;
            if !delta.is_finite() {
                return Err(Error::Incompatible);
            }
            Ok(delta)
        })
        .collect()
}

// The threshold is descriptive. No independence or multiple-testing guarantee.
fn strong(x: &[f64], y: &[f64], lag: usize) -> Result<bool, Error> {
    let y = y.get(lag..).ok_or(Error::Incompatible)?;
    let x = x.get(..y.len()).ok_or(Error::Incompatible)?;
    let n =
        f64::from(u32::try_from(x.len()).map_err(|_| Error::Incompatible)?);
    let mx = x.iter().sum::<f64>() / n;
    let my = y.iter().sum::<f64>() / n;
    let (mut xx, mut yy, mut xy) = (0.0, 0.0, 0.0);
    for (a, b) in x.iter().zip(y) {
        let dx = a - mx;
        let dy = b - my;
        xx += dx * dx;
        yy += dy * dy;
        xy += dx * dy;
    }
    let scale = xx.sqrt() * yy.sqrt();
    if !scale.is_finite() || scale <= 0.0 || !xy.is_finite() {
        return Err(Error::Incompatible);
    }
    Ok(xy.abs() / scale >= 0.20)
}

struct LagScreen;
impl Discover<Window> for LagScreen {
    type Candidate = CheckedGraph;

    fn discover(
        &self,
        request: &Request,
        evidence: &mut Window,
    ) -> Result<CheckedGraph, Error> {
        evidence.check(request).map_err(Error::Stopped)?;
        let mut vertices = Vec::new();
        let mut data = Vec::new();
        for (index, v) in request.variables.iter().enumerate() {
            let id = v.id();
            data.push((id, changes(&evidence.0, index)?));
            for tick in -3..=0 {
                vertices.push(
                    Variable::new(id.at(tick), Domain::Real, Role::Observed)
                        .map_err(|_| Error::Incompatible)?,
                );
            }
        }
        let mut edges = Vec::new();
        for (source, x) in &data {
            for (target, y) in &data {
                for lag in 1_u16..=3 {
                    if strong(x, y, usize::from(lag))? {
                        edges.push(
                            Edge::directed(
                                source.at(-i64::from(lag)),
                                target.at(0),
                                request.protocol,
                            )
                            .map_err(|_| Error::Incompatible)?,
                        );
                    }
                }
            }
        }
        CandidateGraph::new(
            request.study,
            request.output,
            Family::Dag,
            vertices,
            edges,
            Limits::default(),
        )
        .and_then(CandidateGraph::validate)
        .map_err(|_| Error::Incompatible)
    }
}

fn run(
    rows: Vec<[f64; 3]>,
) -> Result<CheckedGraph, Box<dyn std::error::Error>> {
    let scope = Scope::new(1, 1, 1, 1)?;
    let pin = |key| Revision::new(scope, key, 1);
    let study = Study::new(pin(1)?, pin(2)?)?;
    let variables = (1..=3)
        .map(|key| {
            Variable::new(
                VariableId::new(study, key)?,
                Domain::Real,
                Role::Observed,
            )
        })
        .collect::<Result<Vec<_>, _>>()?;
    let request = Request {
        study,
        protocol: pin(3)?,
        output: pin(4)?,
        variables,
        premises: Premises {
            acyclic: None,
            markov: None,
            faithful: None,
            sufficient: None,
            independent_units: Some(false),
            selection_free: None,
            valid_ci: None,
        },
        budget: Budget {
            tests: 27,
            depth: 3,
            steps: 100000,
        },
    };
    let mut evidence = Window(rows);
    if !matches!(
        PcStable.discover(&request, &mut evidence),
        Err(Error::Incompatible)
    ) {
        return Err("unsupported serial PC profile".into());
    }
    Ok(LagScreen.discover(&request, &mut evidence)?)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut input = String::new();
    io::stdin().take(65537).read_to_string(&mut input)?;
    if input.len() > 65536 {
        return Err("oversized request".into());
    }
    let mut rows = Vec::new();
    for line in input.lines() {
        let mut fields = line.split_ascii_whitespace();
        let (Some(a), Some(b), Some(c), None) =
            (fields.next(), fields.next(), fields.next(), fields.next())
        else {
            return Err("invalid width".into());
        };
        if rows.len() >= 512 {
            return Err("row limit".into());
        }
        rows.push([a.parse()?, b.parse()?, c.parse()?]);
    }
    let graph = run(rows)?;
    let mut out = io::stdout().lock();
    for edge in graph.edges() {
        let (source, target) = edge.direction().ok_or("direction")?;
        writeln!(
            out,
            "{} {} {}",
            source.key(),
            target.key(),
            edge.lag().ok_or("lag")?
        )?;
    }
    Ok(())
}
