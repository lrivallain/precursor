import { describe, expect, it, vi } from "vitest";
import { followWorkspaceChanges, workspaceChanges } from "./workspaceChanges";

describe("followWorkspaceChanges", () => {
  it("reloads every loaded list, in each tab, and leaves unloaded ones alone", () => {
    // Tab A is in Files; tab B loaded its list, then left Files (its list stays).
    let bLoaded = true;
    const reloadA = vi.fn();
    const reloadB = vi.fn();
    const reloadC = vi.fn();
    const stopA = followWorkspaceChanges(() => true, reloadA);
    const stopB = followWorkspaceChanges(() => bLoaded, reloadB);
    // Tab C never opened Files: it reads the list fresh when it does.
    const stopC = followWorkspaceChanges(() => false, reloadC);

    workspaceChanges.emit();
    expect(reloadA).toHaveBeenCalledTimes(1);
    expect(reloadB).toHaveBeenCalledTimes(1);
    expect(reloadC).not.toHaveBeenCalled();

    bLoaded = false;
    stopA();
    workspaceChanges.emit();
    expect(reloadA).toHaveBeenCalledTimes(1);
    expect(reloadB).toHaveBeenCalledTimes(1);
    stopB();
    stopC();
  });
});
