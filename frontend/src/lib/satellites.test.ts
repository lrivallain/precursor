import { describe, expect, it } from "vitest";
import type { RemoteSession, SatellitePairing } from "./remoteAccessApi";
import { satelliteCommands, satelliteNameProblem, splitSessions } from "./satellites";

function session(id: string, kind: "device" | "satellite"): RemoteSession {
  return {
    id,
    label: id,
    kind,
    online: false,
    created_at: "2026-12-29T10:00:00Z",
    last_used_at: "2026-12-29T10:00:00Z",
  };
}

describe("splitSessions", () => {
  it("lists satellites apart from phones and browsers", () => {
    const { devices, satellites } = splitSessions([
      session("iphone", "device"),
      session("mac", "satellite"),
      session("ipad", "device"),
    ]);
    expect(devices.map((d) => d.id)).toEqual(["iphone", "ipad"]);
    expect(satellites.map((s) => s.id)).toEqual(["mac"]);
  });
});

describe("satelliteNameProblem", () => {
  it("takes the names the backend takes", () => {
    expect(satelliteNameProblem("mac")).toBeNull();
    expect(satelliteNameProblem("work-laptop-2")).toBeNull();
    expect(satelliteNameProblem("")).toMatch(/name/);
    expect(satelliteNameProblem("Mac")).toMatch(/Lowercase/);
    expect(satelliteNameProblem("my_mac")).toMatch(/Lowercase/);
    expect(satelliteNameProblem("-mac")).toMatch(/Lowercase/);
    expect(satelliteNameProblem("default")).toMatch(/taken/);
    expect(satelliteNameProblem("tray")).toMatch(/taken/);
  });
});

describe("satelliteCommands", () => {
  it("adds, pairs, then runs the satellite instance", () => {
    const pairing: SatellitePairing = {
      name: "mac",
      link: "precursor-satellite:1:abc",
      commands: [
        "precursor instance add mac --role satellite",
        'precursor --instance mac satellite pair "precursor-satellite:1:abc"',
      ],
      expires_at: "2026-12-29T10:30:00Z",
    };
    expect(satelliteCommands(pairing).map((c) => c.command)).toEqual([
      "precursor instance add mac --role satellite",
      'precursor --instance mac satellite pair "precursor-satellite:1:abc"',
      "precursor --instance mac satellite run",
    ]);
  });
});
