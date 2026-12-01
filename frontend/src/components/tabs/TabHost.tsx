import { Activity } from "react";
import { TabIdContext } from "../../lib/useKeepAliveEffect";
import { RouteSourceProvider } from "../../lib/useRoute";
import { TabWorkspace } from "../shell/TabWorkspace";
import { useTabs } from "./useTabs";

/**
 * The workspaces of the mounted tabs, each on its own route source. Hidden
 * tabs keep their state and DOM inside `<Activity mode="hidden">`, with their
 * effects (listeners, timers, bus subscriptions) paused until shown again.
 * Discarded tabs are not rendered; they remount on activation.
 */
export function TabHost() {
  const tabs = useTabs();
  const activeId = tabs.active().id;
  return (
    <>
      {tabs.tabs().map((tab) =>
        tabs.isMounted(tab.id) ? (
          <Activity key={tab.id} mode={tab.id === activeId ? "visible" : "hidden"}>
            <TabIdContext.Provider value={tab.id}>
              <RouteSourceProvider source={tabs.source(tab.id)}>
                <TabWorkspace tabId={tab.id} />
              </RouteSourceProvider>
            </TabIdContext.Provider>
          </Activity>
        ) : null,
      )}
    </>
  );
}
