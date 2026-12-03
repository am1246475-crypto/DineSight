import { useEffect } from "react";
import { NowCard } from "../components/Kpis";
import { VideoPanel } from "../components/VideoPanel";
import { useDashboard } from "../app/dashboard";

export default function CameraPage() {
  const d = useDashboard();
  // the F shortcut was pressed on another page: this page was still loading, so open full screen now that the video panel is mounted
  useEffect(() => {
    if (d.pendingFullscreen.current) { d.pendingFullscreen.current = false; d.camApi.current?.fullscreen(); }
  }, [d.pendingFullscreen, d.camApi]);
  return (
    <div className="hero">
      <VideoPanel occ={d.occInside} focusId={d.route.focus} onFocus={(id) => d.go({ page: "camera", focus: id })} apiRef={d.camApi} />
      <NowCard occ={d.occInside} cap={d.cap} setCap={d.setCap} />
    </div>
  );
}
