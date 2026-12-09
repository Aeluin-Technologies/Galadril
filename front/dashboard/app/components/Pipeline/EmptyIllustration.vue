<template>
  <svg
    class="pipeline-illustration"
    viewBox="0 0 128 72"
    fill="none"
    aria-hidden="true"
    focusable="false"
  >
    <path
      d="M37 36h16m27 0h12v-19h9m-9 19v19h9"
      class="pipeline-illustration__route"
    />
    <path
      d="M9 25h28v22H9zm92-15h18v14h-18zm0 38h18v14h-18z"
      class="pipeline-illustration__nodes"
    />
    <path d="M53 24h27v24H53z" class="pipeline-illustration__block" />
    <path d="m60 31 5 5-5 5m8 0h6" class="pipeline-illustration__glyph" />
    <path d="M15 33h16m-16 6h11" class="pipeline-illustration__route" />
  </svg>
</template>

<style scoped>
.pipeline-illustration {
  inline-size: 8rem;
  max-inline-size: 100%;
}

.pipeline-illustration__route {
  stroke: var(--cds-icon-secondary);
}

.pipeline-illustration__nodes {
  stroke: var(--cds-icon-secondary);
  fill: var(--cds-layer-02);
}

.pipeline-illustration__block {
  stroke: var(--ui-primary-foreground);
  fill: var(--ui-primary-subtle);
}

.pipeline-illustration__glyph {
  stroke: var(--ui-primary-foreground);
}
</style>
