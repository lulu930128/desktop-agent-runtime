// Fit *only* the new/requested character. Anchors are model space origins,
// which need not be at the centre of a full-body model or on the display.
function placement(bounds, transform, workArea, occupied, limits) {
  if (!bounds || !(bounds.width > 0 && bounds.height > 0 && transform.zoomScale > 0) ||
      ![bounds.left,bounds.bottom,bounds.width,bounds.height,transform.zoomScale,
        transform.anchor.x,transform.anchor.y].every(Number.isFinite)) return null;
  const { x, y, width, height } = workArea;
  const gap = 24;
  const room = occupied.filter(r => r && r.left < x+width && r.right > x && r.top < y+height && r.bottom > y);
  const target = room[0];
  const footprint = target && Math.min(y+height, target.bottom) - Math.max(y, target.top);
  const preferredHeight = Math.min(footprint || height/2, height-gap*2);
  const baseline = Math.min(y+height-gap, Math.max(y+gap+preferredHeight, target?.bottom ?? y+height-gap));
  const desired = transform.zoomScale * preferredHeight/bounds.height;
  let intervals = [[x+gap, x+width-gap]];
  for (const peer of room) {
    intervals = intervals.flatMap(([left,right]) => [
      [left, Math.min(right, peer.left-gap)], [Math.max(left, peer.right+gap), right]
    ]).filter(([left,right]) => right > left);
  }
  const candidates = [];
  for (const [left,right] of intervals) {
    const scale = Math.min(desired, limits.maxZoomScale, transform.zoomScale * (right-left)/bounds.width);
    if (scale < limits.minZoomScale) continue;
    const ratio = scale/transform.zoomScale;
    const x0 = target && target.right < left ? left : right - bounds.width*ratio;
    const x1 = x0 + bounds.width*ratio;
    const distance = target ? Math.min(Math.abs(x1-target.left), Math.abs(target.right-x0)) : 0;
    candidates.push({
      distance, zoomScale:scale,
      anchor:{ x:x0 + (transform.anchor.x-bounds.left)*ratio,
               y:baseline + (transform.anchor.y-bounds.bottom)*ratio }
    });
  }
  candidates.sort((a,b) => b.zoomScale - a.zoomScale || a.distance - b.distance);
  return candidates[0] || null;
}

// Projection and ceil/floor of the transparent render surface introduce a
// pixel of drift per edge. Compare displacements in DIPs, not scale units.
function samePlacement(current, next, bounds) {
  return !!bounds && Math.abs(next.anchor.x-current.anchor.x) <= 2 &&
    Math.abs(next.anchor.y-current.anchor.y) <= 2 &&
    Math.abs(next.zoomScale-current.zoomScale)*bounds.height/current.zoomScale <= 2;
}

module.exports = { placement, samePlacement };
