<template>
  <header
    data-ui="shell-header"
    class="flex min-h-[var(--ui-shell-height)] items-stretch justify-between bg-shell text-ui text-shell-text"
    :class="{ 'ui-shell-header--centered': $slots.center }"
  >
    <div class="flex min-w-0 items-stretch"><slot /></div>
    <div v-if="$slots.center" class="ui-shell-header__center">
      <slot name="center" />
    </div>
    <div v-if="$slots.actions" class="flex shrink-0 items-stretch">
      <slot name="actions" />
    </div>
  </header>
</template>
