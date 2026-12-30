import { useState } from "react";

import { call } from "./apiClient";
import { runOnError, runOnOf, type HostFields, type RunOn } from "./runOn";

/** Move an agent to this gateway or a satellite's folder (#703); 409 while it runs. */
export function setAgentHost(agentId: number | string, value: RunOn) {
  return call("PUT /api/agents/{agent_id}/host", {
    path: { agent_id: String(agentId) },
    body: {
      satellite: value.satellite,
      folder: value.satellite ? value.folder : null,
    },
  });
}

/** A form's "Run on" for an existing agent: saved only when it changed. */
export function useAgentRunOn(agent: HostFields & { id: number }) {
  const saved = runOnOf(agent);
  const [value, setValue] = useState<RunOn>(saved);
  const changed =
    value.satellite !== saved.satellite || (value.satellite !== null && value.folder !== saved.folder);
  return {
    value,
    setValue,
    /** Throws what the user must fix first, before anything is saved. */
    check: () => {
      const error = changed ? runOnError(value, null) : null;
      if (error) throw new Error(error);
    },
    /** Moves the agent if the form changed where it runs (the next turn starts there). */
    persist: async () => {
      if (changed) await setAgentHost(agent.id, value);
    },
  };
}
