/**
 * Opened from another device on the network (a TV, a tablet): use the camera of
 * the computer running this app, through MICE, not the viewer's own camera.
 * Browsers also have no camera at all on plain http from another device.
 * The dev server forwards /mice-cam.jpg to MICE (vite.config.ts). Without MICE,
 * or on the computer itself, the browser camera is used as before.
 * ?hubCamera=0 turns it off for one device, ?hubCamera=1 turns it back on.
 */
const KEY = "mice_hub_camera";
const URL_ = "/mice-cam.jpg";
const ID = "mice-hub";
const LABEL = "MICE camera";

function wanted(): boolean {
  const host = window.location.hostname;
  if (host === "localhost" || host === "127.0.0.1" || host === "[::1]") return false;
  try {
    const asked = new URLSearchParams(window.location.search).get("hubCamera");
    if (asked !== null) window.localStorage.setItem(KEY, asked);
    return window.localStorage.getItem(KEY) !== "0";
  } catch {
    return true;
  }
}

async function frame(): Promise<ImageBitmap> {
  const answer = await fetch(URL_, { cache: "no-store" });
  if (!answer.ok || !(answer.headers.get("content-type") || "").startsWith("image/")) {
    throw new DOMException("The camera on the main computer is not available.", "NotReadableError");
  }
  return createImageBitmap(await answer.blob());
}

async function hubStream(): Promise<MediaStream> {
  const first = await frame();
  const canvas = document.createElement("canvas");
  canvas.width = first.width;
  canvas.height = first.height;
  const pen = canvas.getContext("2d")!;
  pen.drawImage(first, 0, 0);
  first.close();
  const stream = canvas.captureStream(30);
  const track = stream.getVideoTracks()[0];
  let running = true;
  const stop = track.stop.bind(track);
  track.stop = () => {
    running = false;
    stop();
  };
  Object.defineProperty(track, "label", { value: LABEL });
  const settings = track.getSettings.bind(track);
  track.getSettings = () => ({
    ...settings(), deviceId: ID, width: canvas.width, height: canvas.height, frameRate: 15,
  });
  // One request at a time, so a slow network lowers the rate and never piles up.
  const next = async () => {
    if (!running) return;
    const began = performance.now();
    try {
      const picture = await frame();
      if (canvas.width !== picture.width || canvas.height !== picture.height) {
        canvas.width = picture.width;
        canvas.height = picture.height;
      }
      pen.drawImage(picture, 0, 0);
      picture.close();
      window.setTimeout(next, Math.max(0, 66 - (performance.now() - began)));
    } catch {
      window.setTimeout(next, 1000);
    }
  };
  void next();
  return stream;
}

export function installHubCamera(): void {
  if (!wanted()) return;
  const own = navigator.mediaDevices as MediaDevices | undefined;
  const open = own?.getUserMedia?.bind(own);
  const list = own?.enumerateDevices?.bind(own);
  const media = (own ?? new EventTarget()) as MediaDevices;
  if (!own) Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: media });
  media.getUserMedia = async (asked) => {
    if (!asked?.video) {
      if (open) return open(asked);
      throw new DOMException("No microphone on an http page.", "NotAllowedError");
    }
    try {
      return await hubStream();
    } catch (error) {
      if (open) return open(asked);
      throw error;
    }
  };
  media.enumerateDevices = async () => {
    try {
      (await frame()).close();
    } catch (error) {
      if (list) return list();
      throw error;
    }
    const camera = { deviceId: ID, groupId: ID, kind: "videoinput" as const, label: LABEL };
    return [{ ...camera, toJSON: () => camera }];
  };
}
