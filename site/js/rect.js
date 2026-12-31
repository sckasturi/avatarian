/* Shared source-image rectangle editor and crop preview.
 * Rectangles use normalized original-image coordinates: x/y/width/height in [0,1].
 */
(function (root) {
  "use strict";
  const clamp = n => Math.max(0, Math.min(1, n));
  // Fixed dimension for sighting thumbnails. Change this single value to
  // resize both horizontal and vertical crops consistently.
  const CROP_FIXED_SIZE = 80;
  function clean(r) {
    if (!r || ![r.x, r.y, r.width, r.height].every(Number.isFinite)) return null;
    const x = clamp(r.x), y = clamp(r.y);
    const right = clamp(r.x + r.width), bottom = clamp(r.y + r.height);
    if (right - x < 0.002 || bottom - y < 0.002) return null;
    return { x, y, width: right - x, height: bottom - y };
  }
  function crop(src, rect, label = "Selected source area") {
    const r = clean(rect); if (!src || !r) return null;
    const box = document.createElement("span"); box.className = "av-rect-crop";
    box.setAttribute("role", "img"); box.setAttribute("aria-label", label);
    const img = document.createElement("img"); img.src = src; img.alt = ""; img.draggable = false;
    // The crop's displayed aspect ratio is the pixel aspect ratio of the
    // selected region, not merely width/height in normalized image space.
    // Include the source image's intrinsic aspect ratio or non-square source
    // images produce distorted crops and incorrect vertical offsets.
    const size = () => {
      if (!img.naturalWidth || !img.naturalHeight) return;
      // Rectangles are normalized against the full source image. Compare the
      // resulting cropped pixel dimensions, not the normalized rect values:
      // a non-square source can change the crop's actual orientation.
      const cropWidth = r.width * img.naturalWidth;
      const cropHeight = r.height * img.naturalHeight;
      box.style.aspectRatio = `${cropWidth} / ${cropHeight}`;
      if (cropWidth < cropHeight) {
        box.style.width = `${CROP_FIXED_SIZE}px`;
        box.style.height = `${CROP_FIXED_SIZE * cropHeight / cropWidth}px`;
      } else {
        box.style.height = `${CROP_FIXED_SIZE}px`;
        box.style.width = `${CROP_FIXED_SIZE * cropWidth / cropHeight}px`;
      }
    };
    img.addEventListener("load", size);
    img.style.width = `${100 / r.width}%`;
    img.style.left = `${-100 * r.x / r.width}%`;
    img.style.top = `${-100 * r.y / r.height}%`;
    box.appendChild(img);
    if (img.complete) size();
    return box;
  }
  let modal = null;
  function open(src, initial, onSave, options = {}) {
    if (!src) return;
    if (modal) modal.remove();
    const rootEl = document.createElement("div"); rootEl.className = "av-rect-modal";
    const dialog = document.createElement("section"); dialog.className = "av-rect-dialog";
    const head = document.createElement("header"); head.className = "av-rect-head";
    const title = document.createElement("strong"); title.textContent = "Select word position";
    const help = document.createElement("span"); help.textContent = "Drag to draw · drag the outline to move · drag a handle to resize";
    head.append(title, help);
    const contextToggleLabel = document.createElement("label"); contextToggleLabel.className = "av-rect-context-toggle";
    const contextToggle = document.createElement("input"); contextToggle.type = "checkbox"; contextToggle.checked = options.showContext !== false;
    contextToggleLabel.append(contextToggle, document.createTextNode(" show other positions")); head.appendChild(contextToggleLabel);
    const zoomLabel = document.createElement("label"); zoomLabel.className = "av-rect-zoom";
    zoomLabel.append(document.createTextNode("Zoom "));
    const zoom = document.createElement("input"); zoom.type = "range"; zoom.min = "100"; zoom.max = "400"; zoom.step = "10"; zoom.value = "100";
    const zoomValue = document.createElement("output"); zoomValue.textContent = "100%";
    zoomLabel.append(zoom, zoomValue); head.appendChild(zoomLabel);
    const viewport = document.createElement("div"); viewport.className = "av-rect-viewport";
    const stage = document.createElement("div"); stage.className = "av-rect-stage";
    const img = document.createElement("img"); img.src = src; img.alt = "Source image"; img.draggable = false;
    const overlay = document.createElement("div"); overlay.className = "av-rect-overlay";
    const contextLayer = document.createElement("div"); contextLayer.className = "av-rect-context";
    const selection = document.createElement("div"); selection.className = "av-rect-selection";
    overlay.append(contextLayer, selection); stage.append(img, overlay); viewport.appendChild(stage);
    const foot = document.createElement("footer"); foot.className = "av-rect-foot";
    const reset = document.createElement("button"); reset.type = "button"; reset.textContent = "Clear selection";
    const spacer = document.createElement("span"); spacer.className = "av-rect-spacer";
    const cancel = document.createElement("button"); cancel.type = "button"; cancel.textContent = "Cancel";
    const save = document.createElement("button"); save.type = "button"; save.className = "primary"; save.textContent = "Use selection";
    foot.append(reset, spacer, cancel, save); dialog.append(head, viewport, foot); rootEl.appendChild(dialog);
    document.body.appendChild(rootEl); modal = rootEl;
    let rect = clean(initial), drag = null;
    function paint() {
      selection.innerHTML = "";
      contextLayer.innerHTML = "";
      for (const item of (contextToggle.checked ? (options.contextRects || []) : [])) {
        const r = clean(item.rect); if (!r) continue;
        const mark = document.createElement("span"); mark.className = `av-rect-context-box is-${item.color === "green" ? "green" : item.color === "yellow" ? "yellow" : "blue"}`;
        mark.style.left = `${r.x * 100}%`; mark.style.top = `${r.y * 100}%`;
        mark.style.width = `${r.width * 100}%`; mark.style.height = `${r.height * 100}%`;
        contextLayer.appendChild(mark);
      }
      if (!rect) { selection.hidden = true; save.disabled = true; reset.disabled = true; return; }
      selection.hidden = false; save.disabled = false; reset.disabled = false;
      selection.style.left = `${rect.x * 100}%`; selection.style.top = `${rect.y * 100}%`;
      selection.style.width = `${rect.width * 100}%`; selection.style.height = `${rect.height * 100}%`;
      for (const h of ["nw","n","ne","e","se","s","sw","w"]) {
        const el = document.createElement("i"); el.className = `av-rect-handle h-${h}`; el.dataset.handle = h; selection.appendChild(el);
      }
    }
    contextToggle.addEventListener("change", paint);
    const close = () => { rootEl.remove(); if (modal === rootEl) modal = null; };
    function coords(e) {
      const b = img.getBoundingClientRect();
      return { x: clamp((e.clientX - b.left) / b.width), y: clamp((e.clientY - b.top) / b.height) };
    }
    overlay.addEventListener("pointerdown", e => {
      if (e.button !== 0 || !img.naturalWidth) return;
      const p = coords(e), handle = e.target.dataset.handle;
      let mode = "draw", base = null;
      if (handle && rect) { mode = "resize"; base = { ...rect, handle }; }
      else if (rect && e.target === selection) { mode = "move"; base = { ...rect, px:p.x, py:p.y }; }
      drag = { mode, start:p, base }; overlay.setPointerCapture(e.pointerId); e.preventDefault();
    });
    overlay.addEventListener("pointermove", e => {
      if (!drag) return; const p = coords(e);
      if (drag.mode === "draw") {
        rect = clean({ x:Math.min(p.x,drag.start.x), y:Math.min(p.y,drag.start.y), width:Math.abs(p.x-drag.start.x), height:Math.abs(p.y-drag.start.y) });
      } else if (drag.mode === "move") {
        const b=drag.base, dx=p.x-b.px, dy=p.y-b.py;
        const x=Math.max(0,Math.min(1-b.width,b.x+dx)), y=Math.max(0,Math.min(1-b.height,b.y+dy));
        rect={x,y,width:b.width,height:b.height};
      } else {
        const b=drag.base, h=b.handle; let x1=b.x,y1=b.y,x2=b.x+b.width,y2=b.y+b.height;
        if(h.includes("w")) x1=Math.min(p.x,x2-.002); if(h.includes("e")) x2=Math.max(p.x,x1+.002);
        if(h.includes("n")) y1=Math.min(p.y,y2-.002); if(h.includes("s")) y2=Math.max(p.y,y1+.002);
        rect=clean({x:x1,y:y1,width:x2-x1,height:y2-y1});
      }
      paint();
    });
    const end = () => { drag=null; }; overlay.addEventListener("pointerup",end); overlay.addEventListener("pointercancel",end);
    reset.addEventListener("click",()=>{rect=null;paint();});
    cancel.addEventListener("click",close); save.addEventListener("click",()=>{onSave(rect);close();});
    rootEl.addEventListener("click",e=>{if(e.target===rootEl)close();});
    const esc=e=>{if(e.key==="Escape"&&modal===rootEl){close();document.removeEventListener("keydown",esc,true);}};
    document.addEventListener("keydown",esc,true);
    let baseWidth = 0;
    const sizeStage = () => {
      if (!img.naturalWidth) return;
      if (!baseWidth) baseWidth = img.clientWidth;
      const scale = Number(zoom.value) / 100;
      img.style.maxWidth = "none";
      img.style.maxHeight = "none";
      img.style.width = `${baseWidth * scale}px`;
      stage.style.width = img.clientWidth + "px";
      stage.style.height = img.clientHeight + "px";
      zoomValue.textContent = `${zoom.value}%`;
      paint();
    };
    zoom.addEventListener("input", sizeStage);
    img.addEventListener("load", sizeStage);
    if (img.complete && img.naturalWidth) sizeStage();
    paint();
  }
  root.AvatarianRects = { clean, crop, open };
})(typeof window !== "undefined" ? window : globalThis);
