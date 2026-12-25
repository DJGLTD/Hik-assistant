// Keep page scrolling available until two fingers take control of the video.
export function bindVideoTouch(surface, active, move, finish) {
  let previous;
  const geometry = touches => {
    const [a, b = a] = touches;
    const rect = surface.getBoundingClientRect();
    return {x:(a.clientX+b.clientX)/2-rect.left, y:(a.clientY+b.clientY)/2-rect.top,
      distance:Math.hypot(a.clientX-b.clientX, a.clientY-b.clientY)};
  };
  const reset = () => { previous = null; };
  surface.addEventListener("touchstart", e => {
    if (e.target.closest(".media-state") || e.touches.length > 2 ||
        ![...e.touches].every(t => surface.contains(t.target) && !t.target.closest(".media-state"))) {
      reset();
      return;
    }
    if (e.touches.length === 2 && e.cancelable) e.preventDefault();
    previous = geometry(e.touches);
  }, {passive:false});
  surface.addEventListener("touchmove", e => {
    if (!previous || (!previous.distance && !active())) return;
    if (e.cancelable) e.preventDefault();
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
