<template>
  <svg
    class="registry-illustration"
    viewBox="0 0 128 88"
    fill="none"
    aria-hidden="true"
    focusable="false"
  >
    <path
      d="M56 44h18V24h12m-12 20v20h12"
      class="registry-illustration__lines"
    />
    <path d="M8 24h48v40H8z" class="registry-illustration__source" />
    <path
      d="M9 34h46m-36 11h20m-20 8h13"
      class="registry-illustration__lines"
    />
    <path
      d="M86 10h34v28H86zm0 40h34v28H86z"
      class="registry-illustration__targets"
    />
    <path
      d="M94 21h18m-18 6h12m-12 35h18m-18 6h12"
      class="registry-illustration__lines"
    />
    <circle cx="74" cy="44" r="3" class="registry-illustration__junction" />
  </svg>
</template>

<style scoped>
.registry-illustration {
  inline-size: 8rem;
  max-inline-size: 100%;
}

.registry-illustration__source {
  stroke: var(--ui-primary-foreground);
  fill: var(--ui-primary-subtle);
}

.registry-illustration__lines,
.registry-illustration__targets {
  stroke: var(--cds-icon-secondary);
}

.registry-illustration__targets {
  fill: var(--cds-layer-02);
}

.registry-illustration__junction {
  fill: var(--ui-primary-foreground);
}
</style>
