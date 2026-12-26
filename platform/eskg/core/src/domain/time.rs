use crate::Error;
/// Nonempty half-open range of signed UTC Unix microseconds.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Period {
    start: i64,
    end: i64,
}
impl Period {
    /// Build a half-open interval.
    ///
    /// # Errors
    /// Rejects empty and inverted ranges.
    pub fn new(start: i64, end: i64) -> Result<Self, Error> {
        if start >= end {
            return Err(Error::InvalidTime);
        }
        Ok(Self { start, end })
    }
    /// Inclusive lower endpoint.
    pub fn start(self) -> i64 {
        self.start
    }
    /// Exclusive upper endpoint.
    pub fn end(self) -> i64 {
        self.end
    }
}

/// Phenomenon time on a common, already aligned microsecond clock.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Extent {
    /// Isolated event.
    Point(i64),
    /// Half-open interval.
    Period(Period),
    /// Inclusive lower bound without a finite end.
    From(i64),
    /// Explicitly undated.
    Unknown,
}
impl Extent {
    /// Construct a bounded extent.
    ///
    /// # Errors
    /// Rejects nonpositive duration.
    pub fn period(start: i64, end: i64) -> Result<Self, Error> {
        Period::new(start, end).map(Self::Period)
    }
    /// Test an instant without incrementing it.
    pub fn contains(self, t: i64) -> bool {
        match self {
            Self::Point(v) => v == t,
            Self::From(v) => v <= t,
            Self::Period(p) => p.start <= t && t < p.end,
            Self::Unknown => false,
        }
    }
    /// Whether both contain a common known instant.
    pub fn overlaps(self, other: Self) -> bool {
        match (self, other) {
            (Self::Unknown, _) | (_, Self::Unknown) => false,
            (Self::Point(t), e) | (e, Self::Point(t)) => e.contains(t),
            (Self::Period(a), Self::Period(b)) => {
                a.start < b.end && b.start < a.end
            },
            (Self::From(t), Self::Period(p))
            | (Self::Period(p), Self::From(t)) => t < p.end,
            (Self::From(_), Self::From(_)) => true,
        }
    }
}
