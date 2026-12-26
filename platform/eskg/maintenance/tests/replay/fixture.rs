use super::*;

pub(super) struct Live;
impl Cancellation for Live {
    fn cancelled(&self) -> bool {
        false
    }
}

pub(super) fn profile() -> Profile {
    // Two vertices, two links, three selectors, one channel and two
    // candidates. The nonstationary seed needs one update plus its final
    // residual check.
    Profile {
        restart: 0.75,
        tolerance: 0.,
        iterations: 1,
        approximate: false,
        max_items: 10,
        max_work: 8,
        coefficients: [1.; 4],
    }
}

pub(super) fn pin(name: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "installation", Kind::Selector, name, "v1")
}

#[derive(Debug, PartialEq)]
pub(super) struct Corpus {
    pub graph: Snapshot,
    pub moved: Ref,
    pub fixed: Ref,
    pub run_id: Ref,
    token: Key,
    vector: [f64; 1],
    reads: [Subscription; 3],
}

impl Corpus {
    pub fn new(frontier: u64, scope: &str) -> Result<Self, Error> {
        let revision = frontier.to_string();
        let moved = Ref::new(
            "tenant",
            "installation",
            Kind::Passage,
            "moved",
            &revision,
        )?;
        let fixed =
            Ref::new("tenant", "installation", Kind::Passage, "fixed", "1")?;
        let run_id =
            Ref::new("tenant", "installation", Kind::Run, scope, &revision)?;
        let first = frontier == 1;
        let early = Extent::period(1, 5)?;
        let late = Extent::period(7, 9)?;
        let stable = Extent::Point(10);
        let rows = vec![
            Record {
                reference: moved.clone(),
                extent: if first { early } else { late },
            },
            Record {
                reference: fixed.clone(),
                extent: stable,
            },
        ];
        let read = |name: &str, extent| {
            Subscription::new(
                pin(name)?,
                "installation",
                Kind::Passage,
                extent,
            )
        };
        let reads = [
            read("early", early)?,
            read("late", late)?,
            read("stable", stable)?,
        ];
        let graph = Snapshot::new(
            "tenant",
            Key::new(scope)?,
            Key::new("recall")?,
            frontier,
            frontier,
            rows,
            reads.iter().map(|s| s.selector().clone()).collect(),
        )?;
        Ok(Self {
            graph,
            moved,
            fixed,
            run_id,
            token: Key::new("observation")?,
            vector: [if first { 0. } else { 2. }],
            reads,
        })
    }

    pub fn replacement(&self) -> Segment<'_> {
        Segment {
            id: &self.moved,
            tokens: std::slice::from_ref(&self.token),
            vector: &self.vector,
        }
    }

    pub fn build_with(&self, limit: usize) -> Result<Index<'_>, Error> {
        let stable = Segment {
            id: &self.fixed,
            tokens: std::slice::from_ref(&self.token),
            vector: &[1.],
        };
        Index::build(
            &self.graph,
            &[stable, self.replacement()],
            1,
            limit,
            &Live,
        )
    }

    pub fn build(&self) -> Result<Index<'_>, Error> {
        self.build_with(6)
    }

    pub fn cut(
        &self,
        edges: impl IntoIterator<Item = Influence>,
    ) -> Result<Cut, Error> {
        Cut::with_runs(
            self.graph.clone(),
            Dependencies::new(edges, self.reads.clone())?,
            [self.run_id.clone()],
        )
    }

    pub fn run<'a>(
        &'a self,
        index: &Index<'a>,
        limits: Profile,
    ) -> Result<Report<'a>, Error> {
        let hits = index.distances(&[0.], &Live)?;
        let channels = [Channel {
            hits: &hits,
            coefficient: 1.,
            cap: 1,
            offset: 1.,
        }];
        let links = [&self.fixed, &self.moved].map(|from| Link {
            from,
            to: &self.fixed,
            evidence: from,
            ordinal: 0,
            channel: Relation::Mention,
            weight: 1.,
        });
        let result = recall(
            &self.graph,
            &links,
            &channels,
            &self.run_id,
            limits,
            &Live,
        )?;
        let ranked = result
            .passages()
            .map(|(id, mass)| (id, mass.value().to_bits()))
            .collect();
        Ok(Report {
            source: self,
            run: &self.run_id,
            status: result.status,
            step: result.step,
            residual: result.residual.map(f64::to_bits),
            ranked,
            trace: result.trace,
            influences: result.influences,
            counts: BTreeMap::new(),
        })
    }
}

#[derive(Clone, Debug, PartialEq)]
pub(super) struct Report<'a> {
    source: &'a Corpus,
    pub run: &'a Ref,
    pub status: Status,
    pub step: u32,
    pub residual: Option<u64>,
    pub ranked: Vec<(&'a Ref, u64)>,
    pub trace: Vec<Contribution<'a>>,
    pub influences: Vec<Influence>,
    pub counts: BTreeMap<Ref, u64>,
}

impl<'a> Report<'a> {
    pub fn cut(&self) -> Result<Cut, Error> {
        self.source.cut(self.influences.iter().cloned())
    }

    pub fn admit(&self) -> Admission<'a> {
        Admission {
            report: self.clone(),
            revoked: None,
        }
    }
}

pub(super) struct Admission<'a> {
    report: Report<'a>,
    pub revoked: Option<Ref>,
}

impl Cancellation for Admission<'_> {
    fn cancelled(&self) -> bool {
        false
    }
}

pub(super) fn required_inputs(
    graph: &Snapshot,
    run: &Ref,
) -> Result<Vec<Influence>, Error> {
    graph
        .records()
        .iter()
        .map(|row| &row.reference)
        .chain(graph.selectors())
        .enumerate()
        .map(|(ordinal, input)| {
            Ok(Influence {
                input: input.clone(),
                consumer: run.clone(),
                kind: InfluenceKind::Associative,
                site: 0,
                group: 0,
                occurrence: u32::try_from(ordinal)
                    .map_err(|_| Error::Budget)?,
            })
        })
        .collect()
}

impl<'a> Owner for Admission<'a> {
    type Output = Report<'a>;

    fn readmit(&self, old: Option<&Cut>, next: &Cut) -> Result<(), Error> {
        for cut in old.into_iter().chain([next]) {
            if self.revoked.as_ref().is_some_and(|id| {
                cut.snapshot().records().iter().any(|r| &r.reference == id)
            }) {
                return Err(Error::Denied);
            }
            if cut.snapshot().scope() != self.report.source.graph.scope() {
                return Err(Error::Scope);
            }
        }
        let source = self.report.source;
        if next.snapshot() != &source.graph ||
            !next.runs().iter().eq([&source.run_id])
        {
            return Err(Error::Scope);
        }
        let required = required_inputs(&source.graph, &source.run_id)?;
        let expected: BTreeSet<_> = required.iter().collect();
        if self.report.influences != required ||
            !next.dependencies().inputs(&source.run_id).eq(expected)
        {
            return Err(Error::Unavailable);
        }
        Ok(())
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        if !work.dirty.contains(self.report.run) {
            return Err(Error::Conflict);
        }
        let mut staged = self.report.clone();
        staged.counts.clone_from(work.counts);
        Ok(staged)
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        let source = self.report.source;
        let first = source.graph.frontier() == 1;
        // Every transition leads to the fixed passage. Restart puts 3/4
        // on the sole seed, and all remaining mass goes to the fixed row.
        let ranking = if first {
            [
                (&source.moved, 0.75_f64.to_bits()),
                (&source.fixed, 0.25_f64.to_bits()),
            ]
        } else {
            [
                (&source.fixed, 1_f64.to_bits()),
                (&source.moved, 0_f64.to_bits()),
            ]
        };
        let counts = BTreeMap::from([
            (pin("early")?, u64::from(first)),
            (pin("late")?, u64::from(!first)),
            (pin("stable")?, 1),
        ]);
        if !next.runs().contains(value.run) ||
            !value.counts.keys().eq(next.snapshot().selectors()) ||
            value.counts != counts ||
            value.ranked != ranking ||
            value.influences !=
                required_inputs(&source.graph, &source.run_id)? ||
            value.step != u32::from(first) ||
            value.status != Status::Empirical ||
            value.residual != Some(0_f64.to_bits())
        {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}
