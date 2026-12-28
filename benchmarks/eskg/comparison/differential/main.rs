//! Single-worker, set-valued transitive closure over eight input frontiers.

use std::cell::{Cell, RefCell};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufRead, Write};
use std::rc::Rc;
use std::time::Instant;

use anyhow::{Context, Result, ensure};
use differential_dataflow::input::InputSession;
use differential_dataflow::operators::{Iterate, Join, Threshold};

#[cfg(test)]
mod tests;

type Edge = (u32, u32, u32, u32);
type Member = (u32, u32, u32);

fn update(
    keys: &mut BTreeSet<Member>,
    key: Member,
    delta: isize,
) -> Result<()> {
    match delta {
        1 => ensure!(keys.insert(key), "duplicate member"),
        -1 => ensure!(keys.remove(&key), "absent member"),
        _ => anyhow::bail!("unexpected set weight"),
    }
    Ok(())
}

fn parse(line: &str) -> Result<(Edge, isize)> {
    let fields = line
        .split_whitespace()
        .map(str::parse::<u32>)
        .collect::<Result<Vec<_>, _>>()?;
    let [f, x, y, sign, insert] = fields.as_slice() else {
        anyhow::bail!("bad edit")
    };
    ensure!(
        *f < 10_000 && *x < 4 && *y < 4 && *insert <= 1,
        "bad edit field"
    );
    ensure!(
        *sign < 2 || (*sign == 2 && (*x, *y, *insert) == (0, 0, 1)),
        "bad sign"
    );
    Ok(((*f, *x, *y, *sign), if *insert == 1 { 1 } else { -1 }))
}

fn main() -> Result<()> {
    timely::execute_directly(|worker| -> Result<()> {
        let mut input = InputSession::<u64, Edge, isize>::new();
        let mut probe = timely::dataflow::operators::probe::Handle::new();
        let pending = Rc::new(RefCell::new(Vec::new()));
        let failed = Rc::new(Cell::new(false));
        worker.dataflow::<u64, _, _>(|scope| {
            let data = input.to_collection(scope);
            let edges = data
                .filter(|row| row.3 == 0)
                .map(|(f, x, y, _)| ((f, x), y));
            let reach = edges.iterate(|inside| {
                let base = edges.enter(&inside.scope());
                inside
                    .map(|((f, x), y)| ((f, y), x))
                    .join_map(&base, |&(f, _), &x, &z| ((f, x), z))
                    .concat(&base)
                    .distinct()
            });
            let supports = reach
                .map(|((f, x), y)| ((f, y), x))
                .join_map(&edges, |&(f, y), &x, &z| {
                    (f, 2, 16 * x + 4 * y + z)
                });
            let positive = reach.map(|((f, x), y)| (f, 0, 4 * x + y));
            let negative = data
                .filter(|row| row.3 == 1)
                .map(|(f, x, y, _)| (f, 1, 4 * x + y));
            let direct = data.map(|(f, x, y, s)| (f, 3 + s, 4 * x + y));
            let log = Rc::clone(&pending);
            let error = Rc::clone(&failed);
            positive
                .concat(&negative)
                .concat(&supports)
                .concat(&direct)
                .inspect(move |entry| {
                    if let Ok(mut buffer) = log.try_borrow_mut() &&
                        buffer.len() < 5_000_000
                    {
                        buffer.push(*entry);
                    } else {
                        error.set(true);
                    }
                })
                .probe_with(&mut probe);
        });
        let mut lines = io::stdin().lock().lines();
        let mut output = io::BufWriter::new(io::stdout().lock());
        let mut members = BTreeSet::new();
        for epoch in 0..8 {
            let size = lines
                .next()
                .context("missing edit count")??
                .parse::<usize>()?;
            ensure!(size <= 330_000, "oversized batch");
            let mut edits = Vec::with_capacity(size);
            for _ in 0..size {
                edits.push(parse(&lines.next().context("missing edit")??)?);
            }
            let started = Instant::now();
            for (edge, diff) in edits {
                input.update(edge, diff);
            }
            input.advance_to(epoch + 1);
            input.flush();
            while probe.less_than(input.time()) {
                worker.step();
            }
            eprintln!(
                "epoch={} edits={size} advance_ns={}",
                epoch + 1,
                started.elapsed().as_nanos()
            );
            ensure!(!failed.get(), "output buffer failure");
            let mut net = BTreeMap::<Member, isize>::new();
            for (row, time, delta) in pending.try_borrow_mut()?.drain(..) {
                ensure!(time == epoch, "out-of-order output");
                let weight = net.entry(row).or_default();
                *weight = weight.checked_add(delta).context("overflow")?;
            }
            for (row, diff) in net {
                if diff != 0 {
                    update(&mut members, row, diff)?;
                }
            }
            for (f, kind, value) in &members {
                writeln!(output, "{f}\t{kind}\t{value}")?;
            }
            writeln!(output, "END {}", epoch + 1)?;
        }
        ensure!(lines.next().is_none(), "trailing edits");
        output.flush()?;
        Ok(())
    })
}
