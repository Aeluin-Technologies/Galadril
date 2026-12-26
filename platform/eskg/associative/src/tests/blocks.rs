//! Independent dense controls. The test corpus has no answers or relevance
//! labels.
use std::collections::BTreeMap;

use eskg_core::{
    Cancellation, Error, Extent, Key, Kind, Record, Ref, Snapshot,
};

use crate::{
    Blocked, Channel, Hit, Index, Link, Profile, Relation, Segment, Session,
    SessionFeatures, Signal, Status, recall,
};

struct Live;
impl Cancellation for Live {
    fn cancelled(&self) -> bool {
        false
    }
}

type Terms = BTreeMap<Key, u32>;
struct Hash;
impl SessionFeatures for Hash {
    fn tokens(
        &self,
        text: &str,
        emit: &mut dyn FnMut(&str) -> Result<(), Error>,
    ) -> Result<(), Error> {
        for term in words(text) {
            emit(&term)?;
        }
        Ok(())
    }

    fn vector(
        &self,
        _id: Option<&Ref>,
        tf: &Terms,
        df: &Terms,
        n: u32,
        out: &mut [f64],
    ) -> Result<(), Error> {
        for (term, freq) in tf {
            let h =
                term.as_str().bytes().fold(14695981039346656037u64, |h, b| {
                    (h ^ u64::from(b)).wrapping_mul(1099511628211)
                });
            let bucket =
                usize::try_from(h % 1024).map_err(|_| Error::InvalidTuple)?;
            let idf = 1. +
                ((1. + f64::from(n)) /
                    (1. + f64::from(df.get(term).copied().unwrap_or(0))))
                .ln();
            *out.get_mut(bucket).ok_or(Error::InvalidTuple)? +=
                if h >> 63 == 0 { 1. } else { -1. } *
                    (1. + f64::from(*freq).ln()) *
                    idf;
        }
        let norm = out.iter().map(|x| x * x).sum::<f64>().sqrt();
        if norm > 0. {
            for x in out {
                *x /= norm;
            }
        }
        Ok(())
    }
}

fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|t| (2..=64).contains(&t.len()))
        .map(str::to_owned)
        .collect()
}

fn address(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("bench", "session", kind, key, "1")
}

fn graph(n: usize) -> Result<Snapshot, Error> {
    let records = (0..n)
        .map(|i| {
            Ok(Record {
                reference: address(Kind::Passage, &format!("{i:03}"))?,
                extent: Extent::Point(
                    i64::try_from(i).map_err(|_| Error::Budget)?,
                ),
            })
        })
        .collect::<Result<Vec<_>, Error>>()?;
    Snapshot::new(
        "bench",
        Key::new("session")?,
        Key::new("v1")?,
        1,
        1,
        records,
        vec![address(Kind::Selector, "all")?],
    )
}

fn sessions<'a>(graph: &'a Snapshot, texts: &'a [String]) -> Vec<Session<'a>> {
    graph
        .records()
        .iter()
        .zip(texts)
        .map(|(r, text)| Session {
            id: &r.reference,
            text,
        })
        .collect()
}

fn terms(text: &str) -> Result<Vec<Key>, Error> {
    words(text).into_iter().map(|t| Key::new(&t)).collect()
}

fn counts(tokens: &[Key]) -> Terms {
    let mut tf = Terms::new();
    for token in tokens {
        *tf.entry(token.clone()).or_default() += 1;
    }
    tf
}

fn vector(tokens: &[Key], df: &Terms, n: u32) -> Result<Vec<f64>, Error> {
    let mut out = vec![0.; 1024];
    Hash.vector(None, &counts(tokens), df, n, &mut out)?;
    Ok(out)
}

fn exhaustive<'a>(segments: &[Segment<'a>]) -> Vec<Link<'a>> {
    let mut links = vec![];
    for from in segments {
        let mut row = vec![];
        for to in segments.iter().filter(|s| s.id != from.id) {
            let dot = from
                .vector
                .iter()
                .zip(to.vector)
                .map(|(a, b)| a * b)
                .sum::<f64>();
            if dot > 0. {
                row.push((to.id, dot));
            }
        }
        row.sort_by(|(a, x), (b, y)| y.total_cmp(x).then(a.cmp(b)));
        for (ordinal, (to, weight)) in (0..).zip(row.into_iter().take(3)) {
            links.push(Link {
                from: from.id,
                to,
                evidence: from.id,
                ordinal,
                channel: Relation::Similarity,
                weight,
            });
        }
    }
    links
}

fn score(s: Signal) -> f64 {
    match s {
        Signal::Bm25(x) => -x,
        Signal::Distance(x) => x,
        _ => f64::NAN,
    }
}

fn order(hits: &mut [Hit<'_>]) {
    hits.sort_by(|a, b| {
        score(a.signal)
            .total_cmp(&score(b.signal))
            .then(a.target.cmp(b.target))
    });
}

fn baseline<'a>(
    view: &'a Snapshot,
    links: &[Link<'a>],
    hits: [&[Hit<'_>]; 2],
    run: &Ref,
) -> Result<crate::Recall<'a>, Error> {
    let channels = hits.map(|hits| Channel {
        hits,
        coefficient: 1.,
        cap: 10,
        offset: 1.,
    });
    recall(
        view,
        links,
        &channels,
        run,
        Profile {
            restart: 0.15,
            tolerance: 1e-11,
            iterations: 200,
            approximate: false,
            max_items: 25_000,
            max_work: 5_000_000,
            coefficients: [1.; 4],
        },
        &Live,
    )
}

fn parity(
    texts: &[String],
    query: &str,
    tiles: &[usize],
) -> Result<(), Error> {
    let graph = graph(texts.len())?;
    let docs = sessions(&graph, texts);
    let n = u32::try_from(texts.len()).map_err(|_| Error::Budget)?;
    let tokens = texts
        .iter()
        .map(|text| terms(text))
        .collect::<Result<Vec<_>, _>>()?;
    let mut df = Terms::new();
    for row in &tokens {
        for key in counts(row).into_keys() {
            *df.entry(key).or_default() += 1;
        }
    }
    let vectors = tokens
        .iter()
        .map(|t| vector(t, &df, n))
        .collect::<Result<Vec<_>, _>>()?;
    let segments = docs
        .iter()
        .zip(tokens.iter().zip(&vectors))
        .map(|(doc, (tokens, vector))| Segment {
            id: doc.id,
            tokens,
            vector,
        })
        .collect::<Vec<_>>();
    let q = terms(query)?;
    let qv = vector(&q, &df, n)?;
    let (mut lexical, mut dense) = independent(&segments, &q, &qv, &df, n)?;
    if n <= 128 {
        let full = Index::build(&graph, &segments, 1024, 150_000, &Live)?;
        assert_eq!(full.lexical(&q, 1.2, 0.75, &Live)?, lexical);
        assert_eq!(full.distances(&qv, &Live)?, dense);
    }
    order(&mut lexical);
    order(&mut dense);
    let links = exhaustive(&segments);
    for &tile in tiles {
        let staged = Blocked::build(&graph, &docs, &Hash, tile, &Live)?;
        assert_eq!(staged.frequencies(), &df);
        let mut result = staged.query(query)?;
        assert_eq!(result.links(), links);
        assert_eq!(result.lexical(), lexical);
        assert_eq!(result.distances(), dense);
        assert_eq!(result.stats().pairs, texts.len() * (texts.len() - 1) / 2);
        assert!(result.stats().peak_items <= 150_000);
        for linked in [false, true] {
            let run =
                address(Kind::Run, if linked { "linked" } else { "prior" })?;
            let oracle = baseline(
                &graph,
                if linked { &links } else { &[] },
                [&lexical, &dense],
                &run,
            )?;
            let found = result.walk(linked, &run)?;
            assert_eq!(found.status, Status::Empirical);
            assert_eq!(found.step, oracle.step);
            assert_eq!(
                found.residual.map(f64::to_bits),
                oracle.residual.map(f64::to_bits)
            );
            assert_eq!(found.influences, oracle.influences);
            assert_eq!(found.trace, oracle.trace);
            let bits = |walk: &crate::Recall<'_>| {
                walk.passages()
                    .map(|(id, m)| (id.clone(), m.value().to_bits()))
                    .collect::<Vec<_>>()
            };
            assert_eq!(bits(&found), bits(&oracle));
        }
    }
    Ok(())
}

type Arms<'a> = (Vec<Hit<'a>>, Vec<Hit<'a>>);

fn independent<'a>(
    segments: &[Segment<'a>],
    q: &[Key],
    qv: &[f64],
    df: &Terms,
    n: u32,
) -> Result<Arms<'a>, Error> {
    let number =
        |len| u32::try_from(len).map(f64::from).map_err(|_| Error::Budget);
    let total = segments.iter().map(|s| s.tokens.len()).sum::<usize>();
    let avg = number(total)? / f64::from(n);
    let mut lexical = vec![];
    let mut dense = vec![];
    for segment in segments {
        let mut relevance = 0.;
        let freqs = counts(segment.tokens);
        for term in counts(q).keys() {
            if let Some(tf) = freqs.get(term) {
                let frequency = f64::from(*tf);
                let d = f64::from(*df.get(term).ok_or(Error::Conflict)?);
                let factor = ((f64::from(n) - d + 0.5) / (d + 0.5)).ln_1p();
                let denom = frequency +
                    1.2 * (1. - 0.75 +
                        0.75 * number(segment.tokens.len())? / avg);
                relevance += factor * frequency * (1.2 + 1.) / denom;
            }
        }
        if relevance > 0. {
            lexical.push(Hit {
                target: segment.id,
                signal: Signal::Bm25(relevance),
            });
        }
        let distance = segment
            .vector
            .iter()
            .zip(qv)
            .fold(0_f64, |norm, (a, b)| norm.hypot(a - b));
        dense.push(Hit {
            target: segment.id,
            signal: Signal::Distance(distance),
        });
    }
    Ok((lexical, dense))
}

#[test]
fn global_reductions_and_neighbors_are_bitwise_invariant() -> Result<(), Error>
{
    let texts = (0..129)
        .map(|i| match i {
            0 | 128 => "rare winner winner".to_owned(),
            1 | 2 => "ΟΣ ÉTÉ 漢字".to_owned(),
            3 => "!?".to_owned(),
            _ => format!("repeated term{} repeat{} shared", i % 7, i % 31),
        })
        .collect::<Vec<_>>();
    parity(
        texts.get(..16).ok_or(Error::Conflict)?,
        "rare rare shared ΟΣ unseen",
        &[1, 2, 7, 127],
    )?;
    parity(&texts, "rare rare shared ΟΣ unseen", &[7, 127])?;
    parity(&["".to_owned(), "! ?".to_owned()], "", &[1, 2])?;
    Ok(())
}

#[test]
fn refuse_overruns_and_incomplete_replays() -> Result<(), Error> {
    let view = graph(129)?;
    let texts = vec!["small".to_owned(); 129];
    let mut docs = sessions(&view, &texts);
    for tile in [0, 1, 2, 128] {
        assert_eq!(
            Blocked::build(&view, &docs, &Hash, tile, &Live).err(),
            Some(Error::Budget)
        );
    }
    docs.reverse();
    assert!(Blocked::build(&view, &docs, &Hash, 7, &Live).is_err());
    docs.pop();
    assert!(Blocked::build(&view, &docs, &Hash, 7, &Live).is_err());
    Ok(())
}

#[test]
fn bucket_collision_does_not_merge_lexical_terms() -> Result<(), Error> {
    parity(
        &[
            "key109 key109".to_owned(),
            "key202".to_owned(),
            "key202 key109".to_owned(),
        ],
        "key109",
        &[1, 2],
    )
}

#[test]
fn one_item_over_and_one_pass_over_are_refused() -> Result<(), Error> {
    let view = graph(1)?;
    let input = ["ab ".repeat(147_949)];
    let docs = sessions(&view, &input);
    let sealed = Blocked::build(&view, &docs, &Hash, 1, &Live)?;
    assert_eq!(sealed.query("")?.stats().peak_items, 150_000);
    let sealed = Blocked::build(&view, &docs, &Hash, 1, &Live)?;
    assert_eq!(sealed.query("ab").err(), Some(Error::Budget));
    for n in [30, 31, 513] {
        let view = graph(n)?;
        let input = vec![String::new(); n];
        let docs = sessions(&view, &input);
        let tile = if n > 31 { 127 } else { 1 };
        let staged = Blocked::build(&view, &docs, &Hash, tile, &Live);
        if n == 30 {
            assert_eq!(staged?.query("")?.stats().passes, 32);
        } else {
            assert_eq!(staged.err(), Some(Error::Budget));
        }
    }
    Ok(())
}

#[test]
fn failed_arm_burns_both_and_cancellation_drops_the_query() -> Result<(), Error>
{
    use std::cell::Cell;
    struct Stop(Cell<bool>);
    impl Cancellation for Stop {
        fn cancelled(&self) -> bool {
            self.0.get()
        }
    }
    let stop = Stop(Cell::new(false));
    let view = graph(2)?;
    let input = ["alpha".to_owned(), "beta".to_owned()];
    let docs = sessions(&view, &input);
    let history = Blocked::build(&view, &docs, &Hash, 1, &stop)?;
    stop.0.set(true);
    assert_eq!(history.query("alpha").err(), Some(Error::Cancelled));
    let mut result =
        Blocked::build(&view, &docs, &Hash, 1, &Live)?.query("alpha")?;
    let run = address(Kind::Run, "once")?;
    result.walk(false, &run)?;
    assert_eq!(result.walk(false, &run).err(), Some(Error::Conflict));
    assert_eq!(result.walk(true, &run).err(), Some(Error::Conflict));
    Ok(())
}

struct Bad;
impl SessionFeatures for Bad {
    fn tokens(
        &self,
        _text: &str,
        emit: &mut dyn FnMut(&str) -> Result<(), Error>,
    ) -> Result<(), Error> {
        if emit("").is_err() {
            return Ok(());
        }
        Ok(())
    }

    fn vector(
        &self,
        _id: Option<&Ref>,
        _: &Terms,
        _: &Terms,
        _: u32,
        _: &mut [f64],
    ) -> Result<(), Error> {
        Ok(())
    }
}

#[test]
fn suppressed_token_refusal_is_terminal() -> Result<(), Error> {
    let view = graph(1)?;
    let input = ["malformed".to_owned()];
    let docs = sessions(&view, &input);
    assert!(Blocked::build(&view, &docs, &Bad, 1, &Live).is_err());
    Ok(())
}
