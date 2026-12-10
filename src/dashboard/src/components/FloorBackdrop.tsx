import { useEffect, useState } from "react";
import { cameras } from "../cameras";
import { config } from "../config";
import { mockSnapshot } from "../api/mock";

/** What is drawn under the table polygons. Returns null when there is nothing usable (the plan grid shows instead). */
export function FloorBackdrop({ onUnavailable }: { onUnavailable: () => void }) {
  // the table polygons are drawn on the hall camera's frame
  const hall = cameras.find((c) => c.id === "wide") ?? cameras.find((c) => c.stream) ?? cameras[0];
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!failed) return;
    const id = setTimeout(() => { setFailed(false); setAttempt((a) => a + 1); }, 5000);
    return () => clearTimeout(id);
  }, [failed]);
  // the demo draws its own floor, matching its tables exactly
  const snap = config.useMock ? mockSnapshot() : "";
  useEffect(() => { if (config.useMock && !snap) onUnavailable(); }, [snap, onUnavailable]);

  if (config.useMock) return snap ? <img className="tmap-bg" src={snap} alt="" /> : null;
  // a photo chosen by the restaurant wins over the live picture; if the file is missing the plan grid shows instead
  if (config.floorImage) return <img className="tmap-bg" src={config.floorImage} alt="" onError={onUnavailable} />;
  if (hall?.stream) {
    if (failed) return <div className="tmap-bg off" aria-hidden="true" />;
    const src = `${hall.stream}${hall.stream.includes("?") ? "&" : "?"}t=${attempt}`;
    return <img className="tmap-bg" src={src} alt="" onError={() => setFailed(true)} />;
  }
  return <video className="tmap-bg" src={config.videoFile} autoPlay muted loop playsInline aria-hidden="true" onError={onUnavailable} />;
}
