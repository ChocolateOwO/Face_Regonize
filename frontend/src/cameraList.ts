// One physical camera, one line in the CCTV station's camera list.
// On the Hub's own computer a camera shows up twice: as the browser's device
// ("FHD Camera (5986:1193)") and as the Hub's relay ("Hub · FHD Camera"),
// plus the Hub's shared virtual camera. Keep the browser's line only; if the
// Hub holds that camera, the station reads the Hub's relay behind that line.
import type { CameraDevice } from "./api/cameras";

const HUB_ID = /^hub:/;
const HUB_LABEL = /^Hub · /;
const USB_ID = /\s*\([0-9a-f]{4}:[0-9a-f]{4}\)$/i;
const SHARED_PICTURE = /^Unity Video Capture/i;

/** Hub cameras belong to this browser's computer only when the page is opened on it. */
export function sameComputer(hostname: string): boolean {
  return ["localhost", "127.0.0.1", "[::1]"].includes(hostname);
}

/** The Hub entry for the same physical camera as `local`, or undefined when
 * there is none or the name is not unique (two cameras of one model). */
export function hubTwin<T extends CameraDevice>(local: CameraDevice, all: T[], hostname: string): T | undefined {
  if (!sameComputer(hostname) || HUB_ID.test(local.deviceId)) return undefined;
  const name = local.label.replace(USB_ID, "");
  const hubs = all.filter((d) => HUB_ID.test(d.deviceId) && d.label.replace(HUB_LABEL, "") === name);
  const locals = all.filter((d) => !HUB_ID.test(d.deviceId) && d.label.replace(USB_ID, "") === name);
  return hubs.length === 1 && locals.length === 1 ? hubs[0] : undefined;
}

/** The reverse of hubTwin: the one local camera with the name of a Hub entry.
 * Works from the saved label, so it also works while the Hub is closed. */
export function localTwin<T extends CameraDevice>(hub: CameraDevice, all: T[], hostname: string): T | undefined {
  if (!sameComputer(hostname) || !HUB_ID.test(hub.deviceId)) return undefined;
  const name = hub.label.replace(HUB_LABEL, "");
  const locals = all.filter((d) => !HUB_ID.test(d.deviceId) && d.label.replace(USB_ID, "") === name);
  return locals.length === 1 ? locals[0] : undefined;
}

/** The lines to show: duplicates are dropped unless the user already ticked them. */
export function visibleCameras<T extends CameraDevice & { enabled: boolean }>(
  all: T[], availableIds: Set<string>, hostname: string,
): T[] {
  if (!sameComputer(hostname)) return all;
  const present = all.filter((d) => availableIds.has(d.deviceId));
  const merged = new Set(present.map((d) => hubTwin(d, present, hostname)?.deviceId));
  const hubListed = present.some((d) => HUB_ID.test(d.deviceId));
  // A ticked Hub line stands for its local camera too: one line per camera.
  const ticked = new Set(all.filter((d) => d.enabled).map((d) => localTwin(d, present, hostname)?.deviceId));
  return all.filter((d) => d.enabled || !(merged.has(d.deviceId) || ticked.has(d.deviceId) || (hubListed && SHARED_PICTURE.test(d.label))));
}
