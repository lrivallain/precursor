import { describe, expect, it } from "vitest";
import type { MCPServerStatus } from "./types";
import { mcpAuthFamily, mcpSignInStore } from "./mcpSignIns";

const status = (fields: Partial<MCPServerStatus>) => fields as MCPServerStatus;

describe("mcpSignInStore", () => {
  it("learns families and OAuth user servers from the server list", () => {
    expect(mcpAuthFamily("never-listed")).toBe("never-listed");
    mcpSignInStore.learn([
      status({ name: "workiq-teams", id: null, auth: "none", auth_family: "agent365" }),
      status({ name: "gmail", id: 4, auth: "oauth", auth_family: "mcp_oauth:shared:1" }),
      status({ name: "local", id: 5, auth: "none", auth_family: null }),
    ]);
    expect(mcpAuthFamily("workiq-teams")).toBe("agent365");
    expect(mcpAuthFamily("gmail")).toBe("mcp_oauth:shared:1");
    expect(mcpAuthFamily("local")).toBe("local");
    expect(mcpSignInStore.oauthServers()).toEqual([{ id: 4, name: "gmail" }]);
  });

  it("learns one server's family from an auth-required event", () => {
    mcpSignInStore.learnOne("drive", "mcp_oauth:shared:1");
    mcpSignInStore.learnOne("drive", null);
    expect(mcpAuthFamily("drive")).toBe("mcp_oauth:shared:1");
  });
});

describe("mcpAuthStore with families learned late", () => {
  it("moves a notice filed before its family was known, and clears it by name", async () => {
    const { mcpAuthStore } = await import("./mcpAuth");
    mcpAuthStore.report("calendar", "Sign in.");
    mcpAuthStore.report("tasks", "Sign in.");
    expect(mcpAuthStore.getSnapshot()).toHaveLength(2);
    mcpSignInStore.learnOne("calendar", "mcp_oauth:shared:9");
    mcpSignInStore.learnOne("tasks", "mcp_oauth:shared:9");
    expect(mcpAuthStore.getSnapshot()).toHaveLength(1);
    mcpAuthStore.resolve("tasks");
    expect(mcpAuthStore.getSnapshot()).toHaveLength(0);
  });
});
