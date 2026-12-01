import { newPane, type PanesState } from "./panes";
import { newTab } from "./tabs";

/** Test panes of tabs, one URL list per pane (ids `p0`, `p0t0`...); the first pane is focused. */
export function panes(...lists: string[][]): PanesState {
  return {
    panes: lists.map((urls, p) => {
      const tabs = urls.map((url, i) => newTab(`p${p}t${i}`, url, i));
      return { ...newPane(`p${p}`, tabs[0]), tabs };
    }),
    focusedId: "p0",
    closed: [],
  };
}
