import { computed } from "vue";
import { company } from "~/data/company";
import {
  emptySelection,
  filterSales,
  toggleMember,
  type Dimension,
  type Selection,
} from "./model";

/** Shared local selection used by standalone analysis and linked dashboard widgets. */
export const useSalesSelection = () => {
  const selection = useState<Selection>("demo-sales-selection", emptySelection);
  const collection = useState<Selection | null>(
    "demo-sales-collection",
    () => null,
  );
  const records = computed(() => filterSales(company.sales, selection.value));

  const select = (dimension: Dimension, key: string) => {
    const current = selection.value;
    if (dimension === "site") {
      selection.value = {
        ...current,
        siteIds: toggleMember(current.siteIds, key),
      };
    } else if (dimension === "product") {
      selection.value = {
        ...current,
        productIds: toggleMember(current.productIds, key),
      };
    } else {
      selection.value = { ...current, month: current.month === key ? "" : key };
    }
  };

  const clear = () => (selection.value = emptySelection());
  const saveCollection = () => (collection.value = selection.value);
  const restoreCollection = () => {
    if (collection.value) selection.value = collection.value;
  };

  const active = computed(() =>
    Boolean(
      selection.value.month ||
      selection.value.siteIds.length ||
      selection.value.productIds.length,
    ),
  );
  return {
    selection,
    records,
    select,
    clear,
    collection,
    saveCollection,
    restoreCollection,
    active,
  };
};
