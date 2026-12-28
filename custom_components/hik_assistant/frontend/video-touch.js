// Keep page scrolling available until two fingers take control of the video.
export function bindVideoTouch(surface, active, move, finish) {
  let previous, drag, moved = false;
  // Capture fresh drags on the stationary frame, not the transformed video.
  // A pinch and the finger left on screen after it stay with the touch handler.
  surface.addEventListener("pointerdown", e => {
    if (!e.isPrimary || e.button !== 0) return;
    moved = false;
    if (!active() || e.target.closest(".media-state")) return;
    drag = {id:e.pointerId, x:e.clientX, y:e.clientY};
    surface.setPointerCapture(e.pointerId);
  });
  surface.addEventListener("pointermove", e => {
    if (drag?.id !== e.pointerId || !active()) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!moved && Math.hypot(dx,dy) < 3) return;
    moved = true;
    drag.x = e.clientX;
    drag.y = e.clientY;
    move(1, 0, 0, dx, dy);
  });
  const endDrag = e => {
    if (drag?.id === e.pointerId) drag = null;
  };
  for (const type of ["pointerup","pointercancel","lostpointercapture"])
    surface.addEventListener(type, endDrag);
  surface.addEventListener("click", e => {
    if (!moved || !e.detail) return;
    moved = false;
    e.preventDefault();
    e.stopPropagation();
  }, true);
  const geometry = touches => {
    const [a, b = a] = touches;
    const rect = surface.getBoundingClientRect();
    return {x:(a.clientX+b.clientX)/2-rect.left, y:(a.clientY+b.clientY)/2-rect.top,
      distance:Math.hypot(a.clientX-b.clientX, a.clientY-b.clientY)};
  };
  const reset = () => { previous = drag = null; };
  surface.addEventListener("touchstart", e => {
    if (e.target.closest(".media-state") || e.touches.length > 2 ||
        ![...e.touches].every(t => surface.contains(t.target) && !t.target.closest(".media-state"))) {
      reset();
      return;
    }
    if (e.touches.length === 2) {
      drag = null;
      moved = true;
      if (e.cancelable) e.preventDefault();
    }
    previous = geometry(e.touches);
  }, {passive:false});
  surface.addEventListener("touchmove", e => {
    if (!previous || (!previous.distance && !active())) return;
    if (e.cancelable) e.preventDefault();
    if (drag) return;
    moved = true;
    const next = geometry(e.touches);
    move(previous.distance ? next.distance / previous.distance : 1,
      previous.x, previous.y, next.x-previous.x, next.y-previous.y);
    previous = next;
  }, {passive:false});
  surface.addEventListener("touchend", e => {
    if (!previous) return;
    previous = e.touches.length === 1 ? geometry(e.touches) : null;
    if (!previous) finish();
  });
  surface.addEventListener("touchcancel", () => { reset(); finish(); });
  return reset;
}
