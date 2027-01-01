"""Audit missing rivals under a strict last-state recency contract."""

from dataclasses import dataclass

type Publication = tuple[int, str, bool]
type Ranking = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Support:
    """One authorized prefix and its disjoint reasons for candidate exclusion.

    A time tie is simultaneous at the publication resolution. Neither a
    replacement nor a strict predecessor proves fault membership. Discard
    the entire plan and its answers when that prefix is invalidated.
    """

    initial: Ranking
    cut: int | None
    alarms: frozenset[str]
    tied: frozenset[str]
    later: frozenset[str]
    no_prior: frozenset[str]

    @property
    def masked(self) -> frozenset[str]:
        """Return exactly those omitted channels with a strict predecessor."""
        return self.tied | self.later

    def complete(self, second: Ranking) -> tuple[Ranking, Ranking]:
        """Insert recovered rivals in provider slots and keep a tail control.

        Args:
            second: Bound answer on the same prefix with all alarms retained
                and non-alarm publications at or after the cut removed when
                a masked channel exists. Otherwise use the original view.

        Returns:
            Stable insertion and append-only control, preserving the original
            order in both. The caller retains the original answer separately.

        Raises:
            ValueError: The answer duplicates, omits or adds an unexpected key.
        """
        extra = self.masked
        if (
            len(second) != len(self.initial) + len(extra)
            or set(second) != set(self.initial) | extra
        ):
            raise ValueError("Unexpected pre-alarm support")
        old = iter(self.initial)
        stable = tuple(key if key in extra else next(old) for key in second)
        return stable, self.initial + tuple(k for k in second if k in extra)


def _windows(
    events: tuple[Publication, ...],
) -> tuple[dict[str, int], dict[str, int], frozenset[str]]:
    first: dict[str, int] = {}
    last: dict[str, int] = {}
    alarms: set[str] = set()
    previous = 0
    for at, key, alarm in events:
        if (
            type(at) is not int
            or at < previous
            or type(key) is not str
            or not key
            or len(key) > 256
            or type(alarm) is not bool
            or (key in first and alarm != (key in alarms))
        ):
            raise ValueError("Invalid publication history")
        previous = at
        first.setdefault(key, at)
        last[key] = at
        if alarm:
            alarms.add(key)
    return first, last, frozenset(alarms)


def inspect(initial: Ranking, events: tuple[Publication, ...]) -> Support:
    """Detect candidates lost by keeping only the last state per channel.

    Args:
        initial: Complete unfiltered recency ranking, without alarm channels.
        events: One admitted and ordered prefix of (milliseconds, channel,
            alarm type). Include alarm resets independently of current state.

    Returns:
        An exact partition of the observed channels. With no alarms the
        recency contract ranks all non-alarm channels. Otherwise, a channel
        can precede at least one final alarm exactly when it precedes the
        latest of them. A second reading can restore it only if its first
        publication already preceded that boundary.

    Raises:
        ValueError: Missing, inconsistent or unordered history, or provider
            output not matching this specific last-state contract.
    """
    if not events:
        raise ValueError("Empty publication history")
    first, last, alarms = _windows(events)
    cut = max((last[k] for k in alarms), default=None)
    candidates = last.keys() - alarms
    visible = {k for k in candidates if cut is None or last[k] < cut}
    if set(initial) != visible or len(initial) != len(visible):
        raise ValueError("Unexpected initial support")
    hidden = candidates - visible
    prior = {k for k in hidden if cut is not None and first[k] < cut}
    tied = frozenset(k for k in prior if last[k] == cut)
    return Support(
        initial,
        cut,
        alarms,
        tied,
        frozenset(prior - tied),
        frozenset(hidden - prior),
    )
