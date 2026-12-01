import { ActiveTabContext, TabIdContext } from "../../lib/tabContext";
import { RouteSourceProvider } from "../../lib/useRoute";
import { TabWorkspace } from "../shell/TabWorkspace";
import { useTabs } from "./useTabs";

/**
 * The workspaces of the mounted tabs, each on its own route source. A hidden
 * tab stays fully mounted, effects included, so nothing is torn down or reset
 * on a switch: it is only hidden (`display: none`) and `inert`. Its window key
 * and pointer handlers check `useIsActiveTab()`. Discarded tabs are not
 * rendered; they remount on activation.
 */
export function TabHost() {
  const tabs = useTabs();
  const activeId = tabs.active().id;
  return (
    <>
      {tabs.tabs().map((tab) => {
        if (!tabs.isMounted(tab.id)) return null;
        const active = tab.id === activeId;
        return (
          <div key={tab.id} className={active ? "contents" : "hidden"} inert={!active} data-tab-id={tab.id}>
            <TabIdContext.Provider value={tab.id}>
              <ActiveTabContext.Provider value={active}>
                <RouteSourceProvider source={tabs.source(tab.id)}>
                  <TabWorkspace tabId={tab.id} />
                </RouteSourceProvider>
              </ActiveTabContext.Provider>
            </TabIdContext.Provider>
          </div>
        );
      })}
    </>
  );
}
