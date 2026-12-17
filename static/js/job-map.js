(function () {
  const DEFAULT_MARKER = "#090088"; // cobalt (palette)

  // Same stack as Imageomics Species Map Explorer: Esri World Topo + light relief.
  const BASE_TILE_URL =
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}";
  const BASE_TILE_ATTR =
    'Tiles &copy; <a href="https://www.esri.com/" target="_blank" rel="noopener">Esri</a> — Esri, TomTom, Garmin, FAO, NOAA, USGS &amp; GIS User Community';
  const ELEV_TILE_URL =
    "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png";
  const ELEV_TILE_ATTR =
    'Relief <a href="https://registry.opendata.aws/terrain-tiles/" target="_blank" rel="noopener">AWS Terrain Tiles</a>';
  const HILLSHADE_OPACITY = 0.28;

  /** Soft grayscale hillshade over land only (oceans stay clear). */
  function createHillshadeLayer() {
    const Hillshade = L.GridLayer.extend({
      options: {
        tileSize: 256,
        minZoom: 0,
        maxZoom: 15,
        maxNativeZoom: 15,
        opacity: HILLSHADE_OPACITY,
        attribution: ELEV_TILE_ATTR,
        className: "map-hillshade",
        noWrap: false,
      },
      createTile(coords, done) {
        const size = this.getTileSize();
        const canvas = document.createElement("canvas");
        canvas.width = size.x;
        canvas.height = size.y;
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        const tileRange = Math.pow(2, coords.z);
        const tileX = ((coords.x % tileRange) + tileRange) % tileRange;
        const url = L.Util.template(ELEV_TILE_URL, {
          z: coords.z,
          x: tileX,
          y: coords.y,
        });
        const img = new Image();
        img.crossOrigin = "anonymous";
        img.onload = () => {
          try {
            ctx.drawImage(img, 0, 0, size.x, size.y);
            const imageData = ctx.getImageData(0, 0, size.x, size.y);
            const data = imageData.data;
            const w = size.x;
            const h = size.y;
            const elev = new Float32Array(w * h);
            for (let i = 0, p = 0; i < data.length; i += 4, p++) {
              elev[p] = data[i] * 256 + data[i + 1] + data[i + 2] / 256 - 32768;
            }
            const n =
              Math.PI - (2 * Math.PI * (coords.y + 0.5)) / Math.pow(2, coords.z);
            const lat =
              (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
            const mPerPx =
              (156543.03392 * Math.cos((lat * Math.PI) / 180)) /
              Math.pow(2, coords.z);
            for (let y = 0; y < h; y++) {
              for (let x = 0; x < w; x++) {
                const p = y * w + x;
                const i = p * 4;
                const z = elev[p];
                if (z < 0) {
                  data[i] = data[i + 1] = data[i + 2] = data[i + 3] = 0;
                  continue;
                }
                const zl = elev[y * w + Math.max(0, x - 1)];
                const zr = elev[y * w + Math.min(w - 1, x + 1)];
                const zt = elev[Math.max(0, y - 1) * w + x];
                const zb = elev[Math.min(h - 1, y + 1) * w + x];
                const dzdx = (zr - zl) / (2 * Math.max(mPerPx, 1));
                const dzdy = (zb - zt) / (2 * Math.max(mPerPx, 1));
                const slope = Math.atan(Math.sqrt(dzdx * dzdx + dzdy * dzdy));
                const aspect = Math.atan2(dzdy, -dzdx);
                const zenith = (45 * Math.PI) / 180;
                const azimuth = (315 * Math.PI) / 180;
                let shade =
                  Math.cos(zenith) * Math.cos(slope) +
                  Math.sin(zenith) *
                    Math.sin(slope) *
                    Math.cos(azimuth - aspect);
                shade = Math.max(0, Math.min(1, shade));
                // Multiply blend: darken slopes only, leave flats nearly clear
                const v = Math.round(255 * (0.35 + 0.65 * shade));
                const a = Math.round(140 * (1 - shade));
                data[i] = data[i + 1] = data[i + 2] = v;
                data[i + 3] = a;
              }
            }
            ctx.putImageData(imageData, 0, 0);
            done(null, canvas);
          } catch (err) {
            done(err, canvas);
          }
        };
        img.onerror = () => done(new Error("Hillshade tile failed"), canvas);
        img.src = url;
        return canvas;
      },
    });
    return new Hillshade();
  }

  function esc(s) {
    if (!s) return "";
    const d = document.createElement("div");
    d.textContent = s;
    return d.innerHTML;
  }

  function cssVar(name, fallback) {
    try {
      const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return v || fallback;
    } catch {
      return fallback;
    }
  }

  function markerColor() {
    return cssVar("--map-marker", DEFAULT_MARKER);
  }

  function accentColor() {
    return cssVar("--accent", markerColor());
  }

  function contrastRing() {
    return cssVar("--text", cssVar("--text-primary", "#ffffff"));
  }

  // Single restrained accent for all markers (no rainbow); precision only
  // changes size / opacity.
  function precisionColor() {
    return markerColor();
  }

  function precisionOpacity(precision) {
    if (precision === "campus") return 0.95;
    if (precision === "city") return 0.85;
    if (precision === "region") return 0.7;
    return 0.8;
  }

  function precisionRadius(precision) {
    return precision === "campus" ? 7 : 6;
  }

  function jobLink(jobId) {
    if (window.JobBoardsJobUrl) return JobBoardsJobUrl(jobId);
    return `/jobs/${jobId}`;
  }

  function precisionLabel(precision) {
    if (precision === "campus") return "Campus location";
    if (precision === "city") return "City-level approximate location";
    if (precision === "region" || precision === "country") return "Approximate region (not shown as a pin ideally)";
    return null;
  }

  function popupHtml(job) {
    const title = job.subject_area || job.institution || "Job";
    const place = [job.institution, job.location].filter(Boolean).join(" · ");
    const prec = precisionLabel(job && job.geo_precision);
    const precLine = prec ? `<div class="map-popup-precision">${esc(prec)}</div>` : "";
    return `
      <div class="map-popup">
        <strong>${esc(title)}</strong>
        <div>${esc(place)}</div>
        ${precLine}
        <a href="${jobLink(job.id)}">View listing</a>
      </div>`;
  }

  function clusterTooltipHtml(markers) {
    const jobs = markers.map((m) => m._jobData).filter(Boolean);
    const count = jobs.length || markers.length;
    if (!jobs.length) {
      return `<div class="map-popup map-popup-cluster"><strong>${count} jobs</strong></div>`;
    }
    const items = jobs
      .slice(0, 5)
      .map((job) => {
        const title = job.subject_area || job.title || job.institution || "Job";
        return `<div class="map-popup-item">${esc(title)}</div>`;
      })
      .join("");
    const more = jobs.length > 5 ? `<div class="map-popup-more">+ ${jobs.length - 5} more</div>` : "";
    return `<div class="map-popup map-popup-cluster"><strong>${jobs.length} jobs</strong>${items}${more}</div>`;
  }

  function clusterIcon(cluster) {
    const count = cluster.getChildCount();
    const size = count < 10 ? 30 : count < 100 ? 38 : 48;
    const fontSize = count < 10 ? 13 : count < 100 ? 14 : 15;
    return L.divIcon({
      html:
        `<span style="display:flex;align-items:center;justify-content:center;width:100%;height:100%;` +
        `border-radius:50%;background:var(--map-marker, ${DEFAULT_MARKER});color:#fff;` +
        `font-weight:700;font-size:${fontSize}px;line-height:1;` +
        `box-shadow:0 0 0 3px rgba(255,255,255,0.35), 0 1px 4px rgba(0,0,0,0.4);">${count}</span>`,
      className: "nhm-cluster",
      iconSize: L.point(size, size),
    });
  }

  const HOVER_CLOSE_DELAY_MS = 350;

  function createHoverCard(map) {
    const container = map.getContainer();
    const card = document.createElement("div");
    card.className = "map-hover-card";
    card.setAttribute("role", "tooltip");
    card.hidden = true;
    container.appendChild(card);

    let closeTimer = null;
    let anchorLatLng = null;

    function cancelClose() {
      if (closeTimer) {
        clearTimeout(closeTimer);
        closeTimer = null;
      }
    }

    function hide() {
      cancelClose();
      card.hidden = true;
      anchorLatLng = null;
    }

    function scheduleClose() {
      cancelClose();
      closeTimer = setTimeout(hide, HOVER_CLOSE_DELAY_MS);
    }

    function position() {
      if (!anchorLatLng || card.hidden) return;
      const point = map.latLngToContainerPoint(anchorLatLng);
      card.style.left = `${point.x}px`;
      card.style.top = `${point.y}px`;
    }

    function show(latlng, html) {
      cancelClose();
      anchorLatLng = latlng;
      card.innerHTML = html;
      card.hidden = false;
      position();
    }

    card.addEventListener("mouseenter", cancelClose);
    card.addEventListener("mouseleave", scheduleClose);
    L.DomEvent.disableClickPropagation(card);
    L.DomEvent.disableScrollPropagation(card);

    map.on("move zoom resize", position);

    function bindLayer(layer, html) {
      layer.on("mouseover", () => {
        show(layer.getLatLng(), html);
      });
      layer.on("mouseout", scheduleClose);
    }

    return { show, hide, scheduleClose, bindLayer };
  }

  function createController(container, options) {
    const opts = options || {};
    // Horizontal wrap: tiles repeat; worldCopyJump keeps markers aligned as you pan.
    const map = L.map(container, {
      scrollWheelZoom: true,
      zoomControl: false,
      maxZoom: 18,
      minZoom: 0,
      // Fractional zoom so the full world can fill the square exactly.
      zoomSnap: 0,
      zoomDelta: 0.5,
      worldCopyJump: true,
      attributionControl: false,
    }).setView([0, 0], 1);
    // Allow diagnostics / tooling to reach the Leaflet instance from the DOM node.
    container._jobBoardsLeaflet = map;

    L.control
      .attribution({ position: "bottomright", prefix: '<a href="https://leafletjs.com" target="_blank" rel="noopener">Leaflet</a>' })
      .addTo(map);

    // ---- Basemap (Esri World Topo + soft AWS hillshade) ----
    let baseLayer = null;
    let hillshadeLayer = null;

    function applyTiles() {
      if (!baseLayer) {
        baseLayer = L.tileLayer(BASE_TILE_URL, {
          attribution: BASE_TILE_ATTR,
          maxZoom: 19,
          maxNativeZoom: 19,
          noWrap: false,
        }).addTo(map);
      }
      if (!hillshadeLayer) {
        try {
          hillshadeLayer = createHillshadeLayer();
          hillshadeLayer.addTo(map);
          // Keep relief under markers / area select
          if (typeof hillshadeLayer.setZIndex === "function") hillshadeLayer.setZIndex(200);
        } catch (err) {
          console.warn("[JobBoardsMap] Hillshade overlay unavailable.", err);
        }
      }
      // Match Esri topo oceans so letterboxed edges don't flash theme chrome.
      container.style.background = "#a8c8d8";
    }

    applyTiles();

    function zoomToShowWorld() {
      const size = map.getSize();
      if (!size.x || !size.y) return 1;
      // Full mercator world is 256 * 2^z CSS px wide — fractional zoom so
      // the whole world fills the square with no side gutters or crop.
      return Math.max(0, Math.log2(Math.max(size.x, 1) / 256));
    }

    function fitJobsBounds(latLngs, options) {
      const opts = options || {};
      if (!latLngs || !latLngs.length) return;
      if (latLngs.length === 1) {
        map.setView(latLngs[0], opts.zoom || 10, { animate: false });
        return;
      }
      let bounds = L.latLngBounds(latLngs);
      // Soft-clip poles so overview fits the square without empty ocean bands.
      if (!opts.exact) {
        const south = Math.max(bounds.getSouth(), -58);
        const north = Math.min(bounds.getNorth(), 72);
        bounds = L.latLngBounds(
          [south, bounds.getWest()],
          [north, bounds.getEast()]
        );
      }
      const lngSpan = Math.abs(bounds.getEast() - bounds.getWest());
      // Global / near-global: show the full world, edge-to-edge in the square.
      if (!opts.exact && lngSpan > 120) {
        const z = Math.min(opts.maxZoom || 8, zoomToShowWorld());
        map.setView([0, 0], z, { animate: false });
        return;
      }
      map.fitBounds(bounds, {
        padding: opts.padding || [16, 16],
        maxZoom: opts.maxZoom || 8,
        animate: false,
      });
    }

    // ---- Readiness: view-affecting operations wait until the map has size ----
    let isReady = false;
    const pending = [];

    function whenReady(fn) {
      if (isReady) fn();
      else pending.push(fn);
    }

    // ---- Markers / clusters ----
    const hoverCard = createHoverCard(map);

    const cluster = L.markerClusterGroup({
      showCoverageOnHover: false,
      maxClusterRadius: 42,
      disableClusteringAtZoom: 15,
      spiderfyOnMaxZoom: true,
      spiderfyDistanceMultiplier: 2.5,
      zoomToBoundsOnClick: true,
      iconCreateFunction: clusterIcon,
    });

    cluster.on("clusterclick", () => {
      hoverCard.hide();
    });
    cluster.on("spiderfied", (e) => {
      for (const marker of e.markers) {
        if (marker.bringToFront) marker.bringToFront();
      }
    });

    cluster.on("clustermouseover", (e) => {
      const markers = e.layer.getAllChildMarkers();
      hoverCard.show(e.layer.getLatLng(), clusterTooltipHtml(markers));
    });
    cluster.on("clustermouseout", () => {
      hoverCard.scheduleClose();
    });

    const markersById = new Map();
    let focusedId = null;
    let fitOnNextLoad = true;

    function markerStyle(job, highlighted) {
      const color = precisionColor(job && job.geo_precision);
      const precision = job && job.geo_precision;
      return {
        radius: highlighted ? 10 : precisionRadius(precision),
        color: highlighted ? contrastRing() : color,
        fillColor: color,
        fillOpacity: highlighted ? 1 : precisionOpacity(precision),
        weight: highlighted ? 3 : 1,
      };
    }

    function restyleMarkers() {
      markersById.forEach((m, id) => {
        if (m._jobData) m.setStyle(markerStyle(m._jobData, id === focusedId));
      });
    }

    /** Keep longitude within ±180° of the map center so markers show on wrapped worlds. */
    function wrapLngNear(lng, centerLng) {
      let x = Number(lng);
      if (!Number.isFinite(x) || !Number.isFinite(centerLng)) return x;
      while (x - centerLng > 180) x -= 360;
      while (x - centerLng < -180) x += 360;
      return x;
    }

    function wrappedLatLngForJob(job) {
      const centerLng = map.getCenter().lng;
      return L.latLng(job.lat, wrapLngNear(job.lon, centerLng));
    }

    function syncMarkerWrap() {
      if (!markersById.size) return;
      const centerLng = map.getCenter().lng;
      let changed = false;
      markersById.forEach((marker) => {
        const job = marker._jobData;
        if (!job || !Number.isFinite(job.lat) || !Number.isFinite(job.lon)) return;
        const nextLng = wrapLngNear(job.lon, centerLng);
        const cur = marker.getLatLng();
        if (Math.abs(cur.lng - nextLng) > 1e-6 || Math.abs(cur.lat - job.lat) > 1e-9) {
          marker.setLatLng([job.lat, nextLng]);
          changed = true;
        }
      });
      if (changed && typeof cluster.refreshClusters === "function") {
        cluster.refreshClusters();
      }
    }

    function makeMarker(job, highlighted) {
      const marker = L.circleMarker(wrappedLatLngForJob(job), {
        ...markerStyle(job, highlighted),
        bubblingMouseEvents: false,
      });
      marker._jobData = job;
      hoverCard.bindLayer(marker, popupHtml(job));
      marker._jobId = job.id;
      return marker;
    }

    map.on("move", syncMarkerWrap);

    function setMarkers(jobs, opts) {
      const options = opts || {};
      cluster.clearLayers();
      markersById.clear();

      if (!jobs.length) return false;

      const bounds = [];
      for (const job of jobs) {
        const highlighted = job.id === focusedId;
        const marker = makeMarker(job, highlighted);
        markersById.set(job.id, marker);
        cluster.addLayer(marker);
        bounds.push([job.lat, job.lon]);
      }

      if (options.focusId && markersById.has(options.focusId)) {
        focusJob(options.focusId, options.zoom || 12, false);
        return true;
      }

      if (fitOnNextLoad && !options.skipFit) {
        fitOnNextLoad = false;
        whenReady(() => {
          fitJobsBounds(bounds, {
            zoom: options.zoom,
            maxZoom: options.maxZoom || 8,
            exact: !!options.exactFit,
          });
        });
      }
      return true;
    }

    function focusJob(jobId, zoom, openPopup) {
      focusedId = jobId;
      const marker = markersById.get(jobId);
      if (!marker) return false;

      restyleMarkers();

      whenReady(() => {
        const job = marker._jobData;
        const latlng = job ? wrappedLatLngForJob(job) : marker.getLatLng();
        if (job) marker.setLatLng(latlng);
        map.setView(latlng, zoom || 12, { animate: true });
        if (openPopup !== false && job) hoverCard.show(latlng, popupHtml(job));
      });
      return true;
    }

    function highlightJob(jobId) {
      focusedId = jobId;
      markersById.forEach((m, id) => {
        const job = m._jobData;
        if (!job) return;
        const style = markerStyle(job, id === jobId);
        if (id === jobId) style.radius = 9;
        m.setStyle(style);
      });
    }

    function showSingle(job, zoom) {
      cluster.clearLayers();
      markersById.clear();
      focusedId = job.id;
      const marker = makeMarker(job, true);
      markersById.set(job.id, marker);
      cluster.addLayer(marker);
      whenReady(() => {
        map.setView([job.lat, job.lon], zoom || 13);
        hoverCard.show([job.lat, job.lon], popupHtml(job));
        setTimeout(() => map.invalidateSize(), 50);
      });
    }

    function attachJobData(jobs) {
      for (const job of jobs) {
        const marker = markersById.get(job.id);
        if (marker) marker._jobData = job;
      }
    }

    function fitAll(maxZoom) {
      whenReady(() => {
        const layers = cluster.getLayers();
        if (!layers.length) return;
        const latLngs = layers.map((layer) => layer.getLatLng());
        fitJobsBounds(latLngs, { maxZoom: maxZoom || 8 });
      });
    }

    function resetFit() {
      fitOnNextLoad = true;
    }

    // ---- Area select ----
    let areaLayer = null;
    let areaBoundsPending = null;
    let dragRect = null;
    let selectMode = false;
    let selectStart = null;
    let onAreaSelected = null;
    let selectBtn = null;
    let clearBtn = null;

    function setSelectMode(on) {
      selectMode = on;
      map.getContainer().classList.toggle("map-selecting", on);
      if (selectBtn) selectBtn.classList.toggle("is-active", on);
      if (on) {
        map.dragging.disable();
        map.boxZoom.disable();
        map.doubleClickZoom.disable();
      } else {
        map.dragging.enable();
        map.boxZoom.enable();
        map.doubleClickZoom.enable();
        selectStart = null;
        if (dragRect) {
          map.removeLayer(dragRect);
          dragRect = null;
        }
      }
    }

    function areaColor() {
      return accentColor();
    }

    function setAreaBounds(bounds) {
      if (areaLayer) {
        map.removeLayer(areaLayer);
        areaLayer = null;
      }
      areaBoundsPending = null;
      if (!bounds) {
        if (clearBtn) clearBtn.hidden = true;
        return;
      }
      const latLngBounds =
        bounds instanceof L.LatLngBounds
          ? bounds
          : L.latLngBounds([bounds.south, bounds.west], [bounds.north, bounds.east]);
      areaBoundsPending = latLngBounds;
      if (clearBtn) clearBtn.hidden = false;
      whenReady(() => {
        if (areaBoundsPending !== latLngBounds) return; // superseded
        const accent = areaColor();
        areaLayer = L.rectangle(latLngBounds, {
          color: accent,
          weight: 2,
          dashArray: "6 4",
          fillColor: accent,
          fillOpacity: 0.12,
        });
        areaLayer.addTo(map);
      });
    }

    function clearAreaBounds() {
      setAreaBounds(null);
    }

    function finishAreaSelect(bounds) {
      setSelectMode(false);
      if (bounds.getNorth() - bounds.getSouth() < 0.001 && bounds.getEast() - bounds.getWest() < 0.001) {
        if (dragRect) {
          map.removeLayer(dragRect);
          dragRect = null;
        }
        return;
      }
      if (dragRect) {
        map.removeLayer(dragRect);
        dragRect = null;
      }
      setAreaBounds(bounds);
      if (onAreaSelected) onAreaSelected(bounds);
    }

    // ---- Theme ----
    function setTheme() {
      applyTiles();
      restyleMarkers();
      const accent = areaColor();
      if (areaLayer) areaLayer.setStyle({ color: accent, fillColor: accent });
      if (dragRect) dragRect.setStyle({ color: accent, fillColor: accent });
      map.invalidateSize();
      setTimeout(() => map.invalidateSize(), 50);
    }

    // ---- Controls ----
    if (opts.fullscreenTarget) {
      const fullscreenTarget = opts.fullscreenTarget;
      const fullscreenCtrl = L.control({ position: "topright" });
      fullscreenCtrl.onAdd = function () {
        const div = L.DomUtil.create("div", "map-fullscreen-control leaflet-control");
        div.innerHTML = `
          <button type="button" class="map-tool-btn map-tool-btn-icon" data-action="fullscreen" title="Toggle fullscreen map" aria-label="Toggle fullscreen map">
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" d="M8 4H4v4M16 4h4v4M8 20H4v-4M16 20h4v-4"/>
            </svg>
          </button>`;
        L.DomEvent.disableClickPropagation(div);
        L.DomEvent.disableScrollPropagation(div);
        const fullscreenBtn = div.querySelector('[data-action="fullscreen"]');

        function fsElement() {
          return document.fullscreenElement || document.webkitFullscreenElement || null;
        }

        function preferCssFullscreen() {
          // iOS / many mobile browsers only fullscreen <video>, not arbitrary elements.
          const narrow =
            typeof window.matchMedia === "function" &&
            window.matchMedia("(max-width: 767px)").matches;
          const canNative = !!(
            fullscreenTarget.requestFullscreen ||
            fullscreenTarget.webkitRequestFullscreen ||
            fullscreenTarget.webkitRequestFullScreen
          );
          return narrow || !canNative;
        }

        function isFsActive() {
          return fsElement() === fullscreenTarget || fullscreenTarget.classList.contains("is-map-fullscreen");
        }

        function enterCssFs() {
          fullscreenTarget.classList.add("is-map-fullscreen");
          document.body.classList.add("map-is-fullscreen");
        }

        function exitCssFs() {
          fullscreenTarget.classList.remove("is-map-fullscreen");
          document.body.classList.remove("map-is-fullscreen");
        }

        function enterNativeFs() {
          if (fullscreenTarget.requestFullscreen) return fullscreenTarget.requestFullscreen();
          if (fullscreenTarget.webkitRequestFullscreen) {
            return fullscreenTarget.webkitRequestFullscreen();
          }
          if (fullscreenTarget.webkitRequestFullScreen) {
            return fullscreenTarget.webkitRequestFullScreen();
          }
          return Promise.reject(new Error("fullscreen unsupported"));
        }

        function exitNativeFs() {
          if (document.exitFullscreen) return document.exitFullscreen();
          if (document.webkitExitFullscreen) return document.webkitExitFullscreen();
          return Promise.resolve();
        }

        function refreshMapSize() {
          map.invalidateSize({ pan: false });
          setTimeout(() => map.invalidateSize({ pan: false }), 80);
          setTimeout(() => map.invalidateSize({ pan: false }), 220);
        }

        const syncFullscreen = () => {
          // If the browser dropped native FS, clear any leftover CSS class mismatch.
          if (fsElement() && fsElement() !== fullscreenTarget) exitCssFs();
          const active = isFsActive();
          fullscreenBtn.classList.toggle("is-active", active);
          fullscreenBtn.title = active ? "Exit fullscreen" : "Toggle fullscreen map";
          fullscreenBtn.setAttribute(
            "aria-label",
            active ? "Exit fullscreen map" : "Toggle fullscreen map"
          );
          refreshMapSize();
        };

        fullscreenBtn.addEventListener("click", () => {
          if (isFsActive()) {
            if (fsElement() === fullscreenTarget) {
              Promise.resolve(exitNativeFs()).catch(() => {}).finally(() => {
                exitCssFs();
                syncFullscreen();
              });
            } else {
              exitCssFs();
              syncFullscreen();
            }
            return;
          }

          if (preferCssFullscreen()) {
            enterCssFs();
            syncFullscreen();
            return;
          }

          Promise.resolve(enterNativeFs())
            .then(() => syncFullscreen())
            .catch(() => {
              enterCssFs();
              syncFullscreen();
            });
        });

        document.addEventListener("fullscreenchange", syncFullscreen);
        document.addEventListener("webkitfullscreenchange", syncFullscreen);
        document.addEventListener("keydown", (e) => {
          if (e.key !== "Escape") return;
          if (!fullscreenTarget.classList.contains("is-map-fullscreen")) return;
          exitCssFs();
          syncFullscreen();
        });
        return div;
      };
      fullscreenCtrl.addTo(map);
    }

    L.control.zoom({ position: "topright" }).addTo(map);

    if (opts.areaSelect) {
      const toolbar = L.control({ position: "topleft" });
      toolbar.onAdd = function () {
        const div = L.DomUtil.create("div", "map-area-toolbar");
        div.innerHTML = `
          <button type="button" class="map-tool-btn" data-action="select" title="Draw a rectangle to filter jobs">Select area</button>
          <button type="button" class="map-tool-btn" data-action="clear" title="Clear map area filter" hidden>Clear</button>`;
        L.DomEvent.disableClickPropagation(div);
        L.DomEvent.disableScrollPropagation(div);
        selectBtn = div.querySelector('[data-action="select"]');
        clearBtn = div.querySelector('[data-action="clear"]');
        selectBtn.addEventListener("click", () => setSelectMode(!selectMode));
        clearBtn.addEventListener("click", () => {
          clearAreaBounds();
          if (onAreaSelected) onAreaSelected(null);
        });
        return div;
      };
      toolbar.addTo(map);
    }

    if (opts.areaSelect) {
      map.on("mousedown", (e) => {
        if (!selectMode) return;
        L.DomEvent.stop(e.originalEvent);
        selectStart = e.latlng;
        if (dragRect) map.removeLayer(dragRect);
        const accent = areaColor();
        dragRect = L.rectangle([selectStart, selectStart], {
          color: accent,
          weight: 2,
          fillColor: accent,
          fillOpacity: 0.2,
        });
        dragRect.addTo(map);
      });

      map.on("mousemove", (e) => {
        if (!selectMode || !selectStart || !dragRect) return;
        dragRect.setBounds(L.latLngBounds(selectStart, e.latlng));
      });

      map.on("mouseup", (e) => {
        if (!selectMode || !selectStart || !dragRect) return;
        L.DomEvent.stop(e.originalEvent);
        finishAreaSelect(dragRect.getBounds());
        selectStart = null;
      });
    }

    // ---- Boot ----
    let bootAttempts = 0;

    function becomeReady() {
      if (isReady) return;
      map.invalidateSize({ pan: false });
      const size = map.getSize();
      if (!size.x || !size.y) {
        bootAttempts += 1;
        if (bootAttempts < 40) {
          setTimeout(becomeReady, 50);
          return;
        }
      }

      if (!map.hasLayer(cluster)) map.addLayer(cluster);

      isReady = true;
      const queued = pending.splice(0, pending.length);
      for (const fn of queued) {
        try {
          fn();
        } catch (err) {
          console.warn("[JobBoardsMap] Deferred map operation failed.", err);
        }
      }
      requestAnimationFrame(() => {
        map.invalidateSize({ pan: false });
        setTimeout(() => map.invalidateSize({ pan: false }), 120);
      });
    }

    map.whenReady(becomeReady);
    setTimeout(becomeReady, 0);

    return {
      map,
      setMarkers(jobs, opts) {
        setMarkers(jobs, opts);
        attachJobData(jobs);
      },
      focusJob,
      highlightJob,
      showSingle,
      fitAll,
      resetFit,
      setAreaBounds,
      clearAreaBounds,
      setTheme,
      invalidateSize() {
        setTimeout(() => map.invalidateSize(), 50);
      },
      onAreaSelected(cb) {
        onAreaSelected = cb;
      },
      getAreaBounds() {
        return areaLayer ? areaLayer.getBounds() : areaBoundsPending;
      },
      hasJob(jobId) {
        return markersById.has(jobId);
      },
    };
  }

  window.JobBoardsMap = {
    create(container, options) {
      if (!container || !window.L) return null;
      return createController(container, options);
    },
    precisionColor,
    popupHtml,
    esc,
  };
})();
