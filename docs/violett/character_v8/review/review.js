'use strict';

const intents = ['idle', 'listening', 'thinking', 'speaking'];
const locomotionModes = ['hovering', 'flying', 'settling'];
const libraryGroups = {
  reference: 'Visual and motion references',
  history: 'Historical articulation tests',
  candidate: 'V8 candidates'
};
const initialState = Object.freeze({ intent: 'idle', locomotion: 'hovering', amplitude: 0, reducedMotion: false });

function reduceEvent(state, event) {
  switch (event.type) {
    case 'intent':
      return intents.includes(event.value) ? { ...state, intent: event.value } : state;
    case 'locomotion':
      return locomotionModes.includes(event.value) ? { ...state, locomotion: event.value } : state;
    case 'amplitude':
      return Number.isFinite(event.value)
        ? { ...state, amplitude: Math.min(100, Math.max(0, Math.round(event.value))) }
        : state;
    case 'reduced-motion':
      return { ...state, reducedMotion: event.value === true };
    default:
      return state;
  }
}

function fileFormat(file) {
  if (file.type.startsWith('video/') || /\.(mp4|webm|mov)$/i.test(file.name)) return 'video';
  if (file.type.startsWith('image/') || /\.(png|jpe?g|webp)$/i.test(file.name)) return 'image';
  if (file.type === 'application/json' || /\.json$/i.test(file.name)) return 'report';
  return null;
}

function displayName(value) {
  return value[0].toUpperCase() + value.slice(1);
}

function mountReview(window, document, catalog) {
  const element = (id) => document.getElementById(id);
  const wave = element('waveform');
  const waveShape = [0.24, 0.52, 0.78, 1, 0.7, 0.48, 0.31];
  const bars = waveShape.map(() => wave.appendChild(document.createElement('span')));
  const image = element('image');
  const video = element('video');
  const report = element('report');
  const placeholder = element('placeholder');
  const sourceLink = element('source-link');
  const fileInput = element('media-file');
  const reducedMotion = element('reduced-motion');
  const amplitude = element('amplitude');
  const intentButtons = Array.from(document.querySelectorAll('[data-intent]'));
  const locomotionButtons = Array.from(document.querySelectorAll('[data-locomotion]'));
  const motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)');
  let state = { ...initialState, reducedMotion: motionPreference.matches };
  let currentMedia = null;
  let localUrl = null;
  let requestId = 0;
  let motionOverride = false;

  function reflectState() {
    document.documentElement.dataset.reducedMotion = String(state.reducedMotion);
    reducedMotion.checked = state.reducedMotion;
    amplitude.value = state.amplitude;
    element('level').value = state.amplitude + '%';
    element('state-status').textContent = displayName(state.intent) + ' · ' + displayName(state.locomotion);
    for (const button of intentButtons) button.setAttribute('aria-pressed', String(button.dataset.intent === state.intent));
    for (const button of locomotionButtons) button.setAttribute('aria-pressed', String(button.dataset.locomotion === state.locomotion));
    for (let i = 0; i < bars.length; i++) {
      bars[i].style.height = (3 + 20 * waveShape[i] * state.amplitude / 100) + 'px';
    }
    wave.setAttribute('aria-label', 'Simulated audio amplitude ' + state.amplitude + ' percent');
  }

  function dispatch(event) {
    const before = state;
    state = reduceEvent(state, event);
    if (!before.reducedMotion && state.reducedMotion) video.pause();
    reflectState();
  }

  for (const button of intentButtons) {
    button.addEventListener('click', () => dispatch({ type: 'intent', value: button.dataset.intent }));
  }
  for (const button of locomotionButtons) {
    button.addEventListener('click', () => dispatch({ type: 'locomotion', value: button.dataset.locomotion }));
  }
  amplitude.addEventListener('input', () => dispatch({ type: 'amplitude', value: amplitude.valueAsNumber }));
  reducedMotion.addEventListener('change', () => {
    motionOverride = true;
    dispatch({ type: 'reduced-motion', value: reducedMotion.checked });
  });
  motionPreference.addEventListener('change', (event) => {
    if (!motionOverride) dispatch({ type: 'reduced-motion', value: event.matches });
  });

  function clearViewer() {
    video.pause();
    video.onloadedmetadata = null;
    video.onerror = null;
    video.removeAttribute('src');
    video.load();
    image.onload = null;
    image.onerror = null;
    image.removeAttribute('src');
    report.textContent = '';
    for (const media of [video, image, report]) media.hidden = true;
    if (localUrl) window.URL.revokeObjectURL(localUrl);
    localUrl = null;
    sourceLink.hidden = true;
    sourceLink.removeAttribute('href');
  }

  function status(text, showInViewer = false) {
    element('media-status').textContent = showInViewer ? '' : text;
    placeholder.hidden = !showInViewer;
    placeholder.textContent = showInViewer ? text : '';
  }

  function selectMedia(entry, file) {
    const token = ++requestId;
    clearViewer();
    if (currentMedia?.button) currentMedia.button.removeAttribute('aria-current');
    currentMedia = entry;
    if (entry.button) entry.button.setAttribute('aria-current', 'true');
    element('media-kind').textContent = libraryGroups[entry.kind] || 'Local file';
    element('media-title').textContent = entry.title;
    element('media-title').hidden = false;
    element('media-note').textContent = entry.note || '';
    element('media-note').hidden = !entry.note;

    if (entry.format === 'report' && file) {
      status('Loading report…', true);
      if (file.size > 2 * 1024 * 1024) {
        status('The report is larger than 2 MB. Open it in a text editor.', true);
        return;
      }
      file.text().then((text) => {
        if (requestId !== token) return;
        report.textContent = JSON.stringify(JSON.parse(text), null, 2);
        report.hidden = false;
        status('');
      }).catch(() => {
        if (requestId === token) status('This file could not be read as JSON.', true);
      });
      return;
    }

    const src = file ? (localUrl = window.URL.createObjectURL(file)) : entry.src;
    if (!file) {
      sourceLink.href = src;
      sourceLink.hidden = false;
    }
    const media = entry.format === 'video' ? video : image;
    const showLoaded = () => {
      if (requestId !== token) return;
      media.hidden = false;
      status('');
    };
    const showError = () => {
      if (requestId !== token) return;
      media.hidden = true;
      status('This source is unavailable or the browser cannot display its format.', true);
    };
    if (media === video) {
      video.onloadedmetadata = showLoaded;
      video.onerror = showError;
    } else {
      image.alt = entry.title;
      image.onload = showLoaded;
      image.onerror = showError;
    }
    status('Loading media…', true);
    media.src = src;
  }

  fileInput.addEventListener('change', () => {
    const file = fileInput.files[0];
    fileInput.value = '';
    if (!file) return;
    const format = fileFormat(file);
    if (!format) {
      element('media-status').textContent = 'Choose an image, video or JSON report.';
      return;
    }
    selectMedia({ title: file.name, format }, file);
  });

  let firstEntry = null;
  for (const [kind, label] of Object.entries(libraryGroups)) {
    const sources = catalog.filter((entry) => entry.kind === kind && ['image', 'video'].includes(entry.format));
    if (!sources.length) continue;
    const group = document.createElement('section');
    group.className = 'library-group';
    const heading = group.appendChild(document.createElement('h3'));
    heading.textContent = label;
    for (const source of sources) {
      const entry = { ...source, button: group.appendChild(document.createElement('button')) };
      entry.button.type = 'button';
      entry.button.textContent = entry.title;
      entry.button.addEventListener('click', () => selectMedia(entry));
      firstEntry ||= entry;
    }
    element('library').appendChild(group);
  }
  reflectState();
  if (firstEntry) selectMedia(firstEntry);
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { initialState, reduceEvent, fileFormat };
} else {
  mountReview(window, document, window.v8ReviewCatalog || []);
}
