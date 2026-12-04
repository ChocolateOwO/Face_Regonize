/**
 * Turn the browser camera by 90 / 180 / 270 degrees, for a camera mounted sideways.
 * Off until chosen: open the page once with ?cameraTurn=270 (0 turns it off again);
 * kept per site in this browser. Every getUserMedia video caller gets the turned picture.
 */
const KEY = "mice_camera_turn";

function chosenTurn(): number {
  try {
    const asked = new URLSearchParams(window.location.search).get("cameraTurn");
    if (asked !== null) window.localStorage.setItem(KEY, asked);
    return Number(window.localStorage.getItem(KEY)) || 0;
  } catch {
    return 0;
  }
}

async function turnStream(source: MediaStream, deg: number): Promise<MediaStream> {
  const track = source.getVideoTracks()[0];
  if (!track) return source;
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.srcObject = source;
  await video.play();
  const width = video.videoWidth;
  const height = video.videoHeight;
  const canvas = document.createElement("canvas");
  canvas.width = deg === 180 ? width : height;
  canvas.height = deg === 180 ? height : width;
  const pen = canvas.getContext("2d");
  if (!pen) return source;
  const draw = () => {
    pen.setTransform(1, 0, 0, 1, 0, 0);
    pen.translate(canvas.width / 2, canvas.height / 2);
    pen.rotate((deg * Math.PI) / 180);
    pen.drawImage(video, -width / 2, -height / 2, width, height);
  };
  draw();
  const timer = window.setInterval(draw, 33);
  const out = canvas.captureStream(30);
  const turned = out.getVideoTracks()[0];
  Object.defineProperty(turned, "label", { value: track.label });
  const stop = turned.stop.bind(turned);
  turned.stop = () => {
    window.clearInterval(timer);
    track.stop();
    stop();
  };
  turned.getSettings = () => ({ ...track.getSettings(), width: canvas.width, height: canvas.height });
  track.addEventListener("ended", () => {
    window.clearInterval(timer);
    stop();
    turned.dispatchEvent(new Event("ended"));
  });
  source.getAudioTracks().forEach((audio) => out.addTrack(audio));
  return out;
}

export function installCameraTurn(): void {
  const deg = chosenTurn();
  const flags = window as unknown as { __cameraTurn?: boolean };
  const media = navigator.mediaDevices;
  if (![90, 180, 270].includes(deg) || !media?.getUserMedia || flags.__cameraTurn) return;
  flags.__cameraTurn = true;
  const open = media.getUserMedia.bind(media);
  media.getUserMedia = async (wanted) => {
    const source = await open(wanted);
    return wanted?.video ? turnStream(source, deg) : source;
  };
}
