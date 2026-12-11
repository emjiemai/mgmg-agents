/** Platform list filters, read from ?filter= in the address. */
export type Filter = "all" | "attention" | "operational" | "planned";
export const FILTERS: Filter[] = ["all", "attention", "operational", "planned"];

export function parseFilter(value: string | string[] | undefined): Filter {
  const v = Array.isArray(value) ? value[0] : value;
  return FILTERS.includes(v as Filter) ? (v as Filter) : "all";
}
