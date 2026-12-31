import { describe, expect, it, vi } from "vitest";
import type { MCPServerStatus } from "./types";
import { mcpAuthFamily, mcpSignInStore } from "./mcpSignIns";

// The hands-free pass, held open by each test until it decides how it ends.
let finishAuto: (ok: boolean) => void = () => {};
vi.mock("./workiqSignIn", () => ({
  autoReauthWorkiq: () => new Promise<boolean>((done) => (finishAuto = done)),
}));

const status = (fields: Partial<MCPServerStatus>) => fields as MCPServerStatus;

describe("mcpSignInStore", () => {
  it("learns families and OAuth user servers from the server list", () => {
    expect(mcpAuthFamily("never-listed")).toBe("never-listed");
    mcpSignInStore.learn([
      status({ name: "workiq-teams", id: null, auth: "none", auth_family: "agent365" }),
      status({ name: "gmail", id: 4, auth: "oauth", auth_family: "mcp_oauth:shared:1",
               oauth_authorization_server: "https://accounts.example", oauth_credential: "auto" }),
      status({ name: "local", id: 5, auth: "none", auth_family: null }),
      // Not offered: no authorization server entered, or following another server.
      status({ name: "notion", id: 6, auth: "oauth", auth_family: "n", oauth_authorization_server: null }),
      status({ name: "drive", id: 7, auth: "oauth", auth_family: "mcp_oauth:shared:1",
               oauth_authorization_server: "https://accounts.example", oauth_credential: 4 }),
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

describe("a hands-free pass whose notice moves to its family meanwhile", () => {
  it("still shows the banner when the pass fails", async () => {
    const { mcpAuthStore } = await import("./mcpAuth");
    mcpAuthStore.clear();
    mcpAuthStore.report("workiq-planner", "Sign in.");
    expect(mcpAuthStore.getSnapshot()).toHaveLength(0); // hidden while the pass runs
    mcpSignInStore.learnOne("workiq-planner", "agent365-family");
    finishAuto(false);
    await vi.waitFor(() => expect(mcpAuthStore.getSnapshot()).toHaveLength(1));
  });
});
