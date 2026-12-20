package galadril.fixture.domain

import galadril.intake.composition.PreviewRoute

/** Deliberately violates inward dependency direction in test bytecode only. */
internal class ForbiddenDependency(
    val route: PreviewRoute,
)
