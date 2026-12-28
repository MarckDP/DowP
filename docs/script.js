// ── Internacionalización (i18n) ───────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    let lang = localStorage.getItem('dowp_lang');
    if (!lang) {
        const navLang = navigator.language.slice(0, 2);
        lang = (navLang === 'es' || navLang === 'pt') ? navLang : 'en'; // Default a inglés
        localStorage.setItem('dowp_lang', lang);
    }
    setLanguage(lang);

    document.querySelectorAll('[data-lang]').forEach(btn => {
        btn.addEventListener('click', (e) => {
            e.preventDefault();
            const selectedLang = btn.getAttribute('data-lang');
            localStorage.setItem('dowp_lang', selectedLang);
            setLanguage(selectedLang);
        });
    });
});

function setLanguage(lang) {
    document.documentElement.lang = lang;
    
    document.querySelectorAll('[data-lang]').forEach(btn => {
        if (btn.getAttribute('data-lang') === lang) {
            btn.classList.add('active');
        } else {
            btn.classList.remove('active');
        }
    });

    if (lang === 'es' || typeof translations === 'undefined' || !translations[lang]) {
        if (lang === 'es' && document.body.dataset.currentLang !== 'es') {
            if (document.body.dataset.currentLang) window.location.reload();
            document.body.dataset.currentLang = 'es';
        }
        return;
    }

    document.body.dataset.currentLang = lang;
    const dict = translations[lang];

    document.querySelectorAll('[data-i18n]').forEach(el => {
        const key = el.getAttribute('data-i18n');
        if (dict[key]) {
            el.innerHTML = dict[key];
        }
    });

    document.querySelectorAll('[data-i18n-caption]').forEach(el => {
        const key = el.getAttribute('data-i18n-caption');
        if (dict[key]) {
            el.setAttribute('data-caption', dict[key]);
        }
    });

    // Reaplicar el número de versión dinámico si ya fue obtenido
    if (window.dowpLatestVersion) {
        document.querySelectorAll('.js-version').forEach((el) => { el.textContent = window.dowpLatestVersion; });
    }
    showOtherVersions();
}

// ── Últimos datos de GitHub (una sola consulta para toda la página) ───────
// De la lista de releases salen: la última versión publicada (no borrador ni
// pre-release, igual que /releases/latest), sus instaladores reales y el total de
// descargas. Así no hay que tocar este archivo al publicar una versión nueva.
// Sin API (sin red o cupo de 60 consultas/hora agotado): los botones llevan a la
// página de Releases, donde siempre está todo.
// La última versión vista, para mostrarla al instante mientras responde GitHub.
function rememberedVersion(value) {
    try {
        if (value) localStorage.setItem('dowp_ultima_version', value);
        return localStorage.getItem('dowp_ultima_version');
    } catch (e) {
        return null;
    }
}

const RELEASES_PAGE = "https://github.com/MarckDP/DowP/releases";
const releasesPromise = fetch("https://api.github.com/repos/MarckDP/DowP/releases?per_page=100")
    .then((res) => (res.ok ? res.json() : null))
    .catch(() => null);

function findAsset(release, pattern) {
    const asset = (release && release.assets || []).find((a) => pattern.test(a.name));
    return asset ? asset.browser_download_url : null;
}

// ── Botones de descarga ───────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
    const savedVersion = rememberedVersion();
    if (savedVersion && !window.dowpLatestVersion) {
        document.querySelectorAll('.js-version').forEach((el) => { el.textContent = savedVersion; });
    }

    const btnText = document.getElementById('btn-text');
    const mainBtn = document.getElementById('main-download-btn');
    const linkWin = document.getElementById('link-win');
    const linkSilicon = document.getElementById('link-mac-silicon');
    const linkIntel = document.getElementById('link-mac-intel');
    const linkLinux = document.getElementById('link-linux');
    const avisoPrincipal = document.getElementById('dl-aviso-principal');

    // Mientras llega la respuesta (o si falla), todo lleva a Releases.
    for (const el of [mainBtn, linkWin, linkSilicon, linkIntel, linkLinux]) el.href = RELEASES_PAGE;

    // Detección de OS
    let osName = "Unknown";
    const userAgent = window.navigator.userAgent;
    const platform = window.navigator.platform || "";
    const macosPlatforms = ['Macintosh', 'MacIntel', 'MacPPC', 'Mac68K'];
    const windowsPlatforms = ['Win32', 'Win64', 'Windows', 'WinCE'];

    if (macosPlatforms.indexOf(platform) !== -1 || userAgent.includes("Mac")) {
        osName = 'Mac';
    } else if (userAgent.includes("Linux") && !userAgent.includes("Android")) {
        osName = 'Linux';
    } else if (windowsPlatforms.indexOf(platform) !== -1 || userAgent.includes("Win")) {
        osName = 'Windows';
    }

    // Detección de arquitectura para Mac
    // Solo se ofrece Intel si hay señal clara: Safari oculta el chip, y un Mac con
    // Apple Silicon no debe recibir por defecto la versión sin probar.
    let isAppleSilicon = true;

    if (osName === 'Mac') {
        // Truco 1: UserAgentData API (Chromium-based)
        if (navigator.userAgentData && navigator.userAgentData.getHighEntropyValues) {
            try {
                const ua = await navigator.userAgentData.getHighEntropyValues(["architecture"]);
                if (ua.architecture === 'x86') {
                    isAppleSilicon = false;
                }
            } catch (e) { }
        }

        // Truco 2: WebGL Renderer (Safari, Firefox y fallback)
        if (isAppleSilicon) {
            try {
                const canvas = document.createElement('canvas');
                const gl = canvas.getContext('webgl');
                if (gl) {
                    const debugInfo = gl.getExtension('WEBGL_debug_renderer_info');
                    if (debugInfo) {
                        const renderer = gl.getParameter(debugInfo.UNMASKED_RENDERER_WEBGL);
                        if (renderer && renderer.match(/Intel|AMD|Radeon|NVIDIA/i)) {
                            isAppleSilicon = false;
                        }
                    }
                }
            } catch (e) { }
        }
    }

    function setDynamicBtn(key) {
        btnText.setAttribute('data-i18n', key);
        const currentLang = document.documentElement.lang || 'es';
        if (translations[currentLang] && translations[currentLang][key]) {
            btnText.innerHTML = translations[currentLang][key];
        }
    }

    setDynamicBtn('dl_search');
    const releases = await releasesPromise;
    const latest = Array.isArray(releases) ? releases.find((r) => !r.draft && !r.prerelease) : null;

    const urlWindows = findAsset(latest, /\.exe$/i);
    const urlMacSilicon = findAsset(latest, /arm64\.dmg$/i);
    const urlMacIntel = findAsset(latest, /x64\.dmg$/i);
    const urlLinux = findAsset(latest, /linux-x64\.tar\.gz$/i);

    if (latest) {
        // Número de versión en todos los textos marcados (hero, marquesina...).
        const version = String(latest.tag_name || "").replace(/^v/i, "");
        if (version) {
            window.dowpLatestVersion = version;
            rememberedVersion(version);
            document.querySelectorAll('.js-version').forEach((el) => { el.textContent = version; });
        }
    }
    if (urlWindows) linkWin.href = urlWindows;
    if (urlMacSilicon) linkSilicon.href = urlMacSilicon;
    // Estas tarjetas solo aparecen si esa versión trae su archivo.
    if (urlMacIntel) {
        linkIntel.href = urlMacIntel;
        linkIntel.hidden = false;
    }
    if (urlLinux) {
        linkLinux.href = urlLinux;
        linkLinux.hidden = false;
    }

    // Configurar botón principal
    if (osName === 'Mac') {
        // Sin .dmg de Intel, todo Mac recibe el de Apple Silicon.
        if (isAppleSilicon || !urlMacIntel) {
            setDynamicBtn('dl_mac_silicon_btn');
            mainBtn.href = urlMacSilicon || RELEASES_PAGE;
        } else {
            setDynamicBtn('dl_mac_intel_btn');
            mainBtn.href = urlMacIntel;
            avisoPrincipal.hidden = false;
        }
    } else if (osName === 'Windows') {
        setDynamicBtn('dl_win_btn');
        mainBtn.href = urlWindows || RELEASES_PAGE;
    } else if (osName === 'Linux' && urlLinux) {
        setDynamicBtn('dl_linux_btn');
        mainBtn.href = urlLinux;
        avisoPrincipal.hidden = false;
    } else {
        // Fallback genérico para desconocidos, o Linux en una versión sin su archivo
        setDynamicBtn('dl_win_btn');
        mainBtn.href = urlWindows || RELEASES_PAGE;
    }
});

// ── Beta y todas las versiones ────────────────────────────────────────────
// Salen de las mismas releases. En la portada, la beta solo se ofrece si es más nueva
// que la estable: al publicar la definitiva desaparece sola. Todas están en versiones.html.
const SYSTEMS = [
    ['Windows', '.exe', /\.exe$/i],
    ['Mac Apple Silicon', '.dmg', /arm64\.dmg$/i],
    ['Mac Intel', '.dmg', /x64\.dmg$/i],
    ['Linux', '.tar.gz', /linux-x64\.tar\.gz$/i],
];

const versionOf = (release) => String(release.tag_name || '').replace(/^v/i, '');

// "1.9.6-beta.2" -> [1, 9, 6, 0, 2]; la definitiva lleva un 1 donde la prueba lleva un 0.
function versionKey(version) {
    const [base, suffix] = version.split('-');
    const nums = base.split('.').map(Number);
    return [nums[0] || 0, nums[1] || 0, nums[2] || 0, suffix ? 0 : 1, Number((suffix || '').replace(/\D/g, '')) || 0];
}

function compareVersions(a, b) {
    const x = versionKey(a), y = versionKey(b);
    const i = x.findIndex((n, k) => n !== y[k]);
    return i < 0 ? 0 : x[i] - y[i];
}

function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text) el.textContent = text;
    return el;
}

function link(text, href, outside) {
    const a = element('a', '', text);
    a.href = href;
    if (outside) { a.target = '_blank'; a.rel = 'noopener'; }
    return a;
}

// Se llama al cargar y cada vez que cambia el idioma.
async function showOtherVersions() {
    const button = document.getElementById('ver-beta');
    const table = document.getElementById('filas');
    if (!button && !table) return;  // Créditos y Temas usan este mismo archivo
    const releases = await releasesPromise;
    const lang = document.documentElement.lang || 'es';
    const text = (key) => (translations[lang] || translations.es)[key];
    if (!Array.isArray(releases)) {
        if (table) table.innerHTML = `<tr><td colspan="5">${text('vers_error')}</td></tr>`;
        return;
    }
    const published = releases.filter((r) => !r.draft).sort((a, b) => compareVersions(versionOf(b), versionOf(a)));
    const newest = published[0];
    if (button && newest && newest.prerelease) {
        const box = document.querySelector('#beta-links .enlaces');
        box.textContent = '';
        for (const [name, , pattern] of SYSTEMS) {
            const url = findAsset(newest, pattern);
            if (url) box.append(link(name, url));
        }
        document.getElementById('beta-version').textContent = versionOf(newest);
        document.getElementById('beta-notas').href = newest.html_url;
        button.hidden = !box.childElementCount;
    }
    if (!table) return;

    // La misma "última" que usa el botón grande de la portada.
    const latest = releases.find((r) => !r.draft && !r.prerelease);
    table.textContent = '';
    const group = (title, note, list, className) => {
        if (!list.length) return;
        const head = element('th', '', text(title));
        head.colSpan = 5;
        head.append(element('small', '', text(note)));
        const row = element('tr', `grupo ${className}`);
        row.append(head);
        table.append(row);
        for (const release of list) table.append(versionRow(release));
    };
    const versionRow = (release) => {
        const version = versionOf(release);
        // Hasta la 1.9.3 no entienden "-beta": con una prueba como lo más nuevo, no ven ninguna actualización.
        const deaf = newest.prerelease && compareVersions(version, '1.9.4') < 0;
        if (deaf) document.getElementById('nota').hidden = false;
        const row = element('tr', release === latest ? 'actual' : '');
        const first = element('td');
        first.append(element('strong', '', version + (deaf ? ' *' : '')));
        if (release === latest) first.append(' ', element('em', 'tag', text('vers_current')));
        const date = element('small', '', new Date(release.published_at).toLocaleDateString(lang,
            { day: 'numeric', month: 'short', year: 'numeric' }));
        if ((release.body || '').trim()) date.append(' · ', link(text('ver_notes').toLowerCase(), release.html_url, true));
        first.append(date);
        row.append(first);
        for (const [name, extension, pattern] of SYSTEMS) {
            const cell = element('td');
            const url = findAsset(release, pattern);
            const download = url ? link(extension, url) : element('span', 'nada', '—');
            if (url) download.setAttribute('aria-label', `${version} ${name} ${extension}`);
            cell.append(download);
            row.append(cell);
        }
        return row;
    };
    group('vers_stable', 'vers_stable_d', published.filter((r) => !r.prerelease), '');
    group('vers_test', 'vers_test_d', published.filter((r) => r.prerelease), 'prueba');
}
document.addEventListener('DOMContentLoaded', () => {
    showOtherVersions();
    const button = document.getElementById('ver-beta');
    if (button) button.addEventListener('click', () => {
        const box = document.getElementById('beta-links');
        box.hidden = !box.hidden;
        button.setAttribute('aria-expanded', String(!box.hidden));
    });
});

// ── Pestañas de "DowP por dentro" ─────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    const tabs = [...document.querySelectorAll('[role="tab"]')];
    const show = (chosen) => tabs.forEach((tab) => {
        const on = tab === chosen;
        tab.setAttribute('aria-selected', String(on));
        tab.tabIndex = on ? 0 : -1;
        document.getElementById(tab.getAttribute('aria-controls')).hidden = !on;
    });
    tabs.forEach((tab, index) => {
        tab.addEventListener('click', () => show(tab));
        tab.addEventListener('keydown', (e) => {
            const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
            if (!step) return;
            const next = tabs[(index + step + tabs.length) % tabs.length];
            show(next);
            next.focus();
        });
    });
    if (tabs.length) show(tabs[0]);
});

// ── Un tema de la comunidad en la columna lateral ─────────────────────────
// Sin galería o sin temas, la ventana se queda solo con su texto y su enlace.
document.addEventListener('DOMContentLoaded', () => {
    const GALERIA = "https://marckdp.github.io/dowp-temas/";
    fetch(`${GALERIA}temas.json`, { cache: "no-cache" })
        .then((res) => (res.ok ? res.json() : []))
        .then((temas) => {
            if (!Array.isArray(temas) || !temas.length) return;
            const tema = temas[Math.floor(Math.random() * temas.length)];
            const id = encodeURIComponent(tema.id);
            const img = document.getElementById('temas-lateral-img');
            img.src = `${GALERIA}temas/${id}/vista.jpg`;
            document.getElementById('temas-lateral-nombre').textContent = tema.nombre;
            const link = document.getElementById('temas-lateral-tema');
            link.href = `temas.html#tema=${id}`;
            link.hidden = false;
        })
        .catch(() => {});
});

// ── Contador de descargas (misma respuesta de GitHub) ─────────────────────
// Suma las descargas de los instaladores (.exe/.dmg) de todos los releases.
// Si la API falla o se agota el cupo, el contador se queda en "------".
document.addEventListener('DOMContentLoaded', async () => {
    const counter = document.getElementById('download-counter');
    if (!counter) return;
    const releases = await releasesPromise;
    if (!Array.isArray(releases)) return;
    let total = 0;
    for (const rel of releases) {
        for (const asset of rel.assets || []) {
            if (/\.(exe|dmg)$|linux-x64\.tar\.gz$/i.test(asset.name)) total += asset.download_count;
        }
    }
    const digits = String(total).padStart(6, '0').split('');
    counter.textContent = '';
    for (const d of digits) {
        const span = document.createElement('span');
        span.textContent = d;
        counter.appendChild(span);
    }
    counter.setAttribute('aria-label', `${total} descargas`);
});

// ── Visor de capturas ─────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    const viewer = document.getElementById('viewer');
    if (!viewer || typeof viewer.showModal !== 'function') return;

    const img = document.getElementById('viewer-img');
    const caption = document.getElementById('viewer-caption');
    const title = document.getElementById('viewer-title');

    const shots = [...document.querySelectorAll('.shot')];
    let current = 0;

    function showShot(index) {
        current = (index + shots.length) % shots.length;
        const shot = shots[current];
        img.src = shot.dataset.src;
        img.alt = shot.querySelector('img').alt;
        caption.textContent = shot.dataset.caption || '';
        title.textContent = `${shot.querySelector('span').textContent} (${current + 1}/${shots.length})`;
        // La siguiente queda en caché: el cambio se siente inmediato.
        new Image().src = shots[(current + 1) % shots.length].dataset.src;
    }

    shots.forEach((shot, index) => {
        shot.addEventListener('click', () => {
            showShot(index);
            viewer.showModal();
        });
    });

    document.getElementById('viewer-prev').addEventListener('click', () => showShot(current - 1));
    document.getElementById('viewer-next').addEventListener('click', () => showShot(current + 1));
    viewer.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowLeft') showShot(current - 1);
        if (e.key === 'ArrowRight') showShot(current + 1);
    });

    // En móvil, deslizar con el dedo.
    let touchStart = null;
    img.addEventListener('touchstart', (e) => { touchStart = e.changedTouches[0].clientX; }, { passive: true });
    img.addEventListener('touchend', (e) => {
        if (touchStart === null) return;
        const distance = e.changedTouches[0].clientX - touchStart;
        touchStart = null;
        if (Math.abs(distance) > 50) showShot(current + (distance < 0 ? 1 : -1));
    });

    document.getElementById('viewer-close').addEventListener('click', () => viewer.close());
    // Clic fuera de la ventana: cerrar
    viewer.addEventListener('click', (e) => { if (e.target === viewer) viewer.close(); });
});

// ── Radio DowP (varias emisoras, navegables con ◀ ▶) ─────────────────────
document.addEventListener('DOMContentLoaded', () => {
    const audio = document.getElementById('radio-audio');
    const toggleBtn = document.getElementById('radio-toggle');
    const playIcon = document.getElementById('radio-icon');
    const playText = document.getElementById('radio-text');
    const led = document.getElementById('radio-led');
    const viz = document.getElementById('radio-viz');
    const volumeSlider = document.getElementById('radio-volume');
    const stationLabel = document.getElementById('radio-station');

    const prevBtn = document.getElementById('radio-prev');
    const nextBtn = document.getElementById('radio-next');

    if (!audio || !toggleBtn) return;

    // Emisoras (todas en MP3 para que funcionen en cualquier navegador).
    // Si una falla, se salta a la siguiente.
    const stations = [
        { name: 'Nightride FM',          url: 'https://stream.nightride.fm/nightride.mp3',       site: 'https://nightride.fm/' },
        { name: 'Nightwave Plaza',       url: 'https://radio.plaza.one/mp3',                     site: 'https://plaza.one/' },
        { name: 'Radio Paradise: Mellow', url: 'https://stream.radioparadise.com/mellow-192',    site: 'https://radioparadise.com/' },
        { name: 'LISTEN.moe',            url: 'https://listen.moe/fallback',                     site: 'https://listen.moe/' },
    ];

    let currentIndex = 0;
    let state = 'idle';      // 'idle' | 'connecting' | 'playing'
    let attempt = 0;         // cada intento nuevo invalida los anteriores
    let retryCount = 0;
    let stallTimer = null;

    function t(key, fallback) {
        const lang = document.documentElement.lang || 'es';
        return (typeof translations !== 'undefined' && translations[lang] && translations[lang][key]) || fallback;
    }

    function setLabel(key, fallback) {
        if (!playText) return;
        playText.setAttribute('data-i18n', key);
        playText.textContent = t(key, fallback);
    }

    const FALLBACKS = { radio_play: 'Play Radio', radio_pause: 'Pausar', radio_conn: 'Conectando...', radio_err: 'Error de stream' };

    function setUI(newState, labelKey) {
        state = newState;
        const on = newState === 'playing';
        if (playIcon) playIcon.textContent = newState === 'idle' ? '▶' : '⏸';
        const key = labelKey || (on ? 'radio_pause' : newState === 'connecting' ? 'radio_conn' : 'radio_play');
        setLabel(key, FALLBACKS[key]);
        if (led) { led.classList.toggle('on', on); led.title = on ? 'Emisión en vivo' : 'Emisión detenida'; }
        if (viz) viz.classList.toggle('playing', on);
    }

    function showStation() {
        if (!stationLabel) return;
        const st = stations[currentIndex];
        const link = document.createElement('a');
        link.href = st.site;
        link.target = '_blank';
        link.rel = 'noopener';
        link.textContent = st.name;
        link.title = st.name + ' (' + (currentIndex + 1) + '/' + stations.length + ')';
        stationLabel.replaceChildren(link);
    }

    function clearStall() {
        if (stallTimer) { clearTimeout(stallTimer); stallTimer = null; }
    }

    // Corta la conexión del stream (pausar un directo lo dejaría descargando).
    function stopAudio() {
        attempt++;
        clearStall();
        audio.pause();
        audio.removeAttribute('src');
        audio.load();
    }

    async function playStation() {
        const my = ++attempt;
        clearStall();
        setUI('connecting');
        audio.src = stations[currentIndex].url;
        try {
            await audio.play();
            if (my !== attempt) return;
            retryCount = 0;
            setUI('playing');
        } catch (err) {
            failover(my);
        }
    }

    // Pasa a la siguiente emisora; ignora avisos de intentos ya reemplazados
    // (play() rechazado y el evento 'error' llegan por el mismo fallo).
    function failover(my) {
        if (my !== attempt || state === 'idle') return;
        retryCount++;
        if (retryCount >= stations.length) {
            stopAudio();
            setUI('idle', 'radio_err');
            return;
        }
        currentIndex = (currentIndex + 1) % stations.length;
        showStation();
        playStation();
    }

    function changeStation(step) {
        currentIndex = (currentIndex + step + stations.length) % stations.length;
        showStation();
        if (state !== 'idle') {
            retryCount = 0;
            playStation();
        }
    }

    showStation();

    if (volumeSlider) {
        audio.volume = parseFloat(volumeSlider.value) || 0.5;
        volumeSlider.addEventListener('input', (e) => {
            audio.volume = parseFloat(e.target.value);
        });
    }

    toggleBtn.addEventListener('click', () => {
        if (state === 'idle') {
            retryCount = 0;
            playStation();
        } else {
            stopAudio();
            setUI('idle');
        }
    });

    if (prevBtn) prevBtn.addEventListener('click', () => changeStation(-1));
    if (nextBtn) nextBtn.addEventListener('click', () => changeStation(1));

    // Si el stream falla o se corta, intentar la siguiente
    audio.addEventListener('error', () => {
        if (state !== 'idle' && audio.getAttribute('src')) failover(attempt);
    });

    // Si el stream se queda parado mucho rato, intentar la siguiente
    audio.addEventListener('stalled', () => {
        if (state === 'idle') return;
        clearStall();
        const my = attempt;
        stallTimer = setTimeout(() => failover(my), 8000);
    });
    audio.addEventListener('playing', () => {
        clearStall();
        if (state === 'connecting') { retryCount = 0; setUI('playing'); }
    });
});

// ── Botón 88x31: Copiar código HTML al portapapeles ───────────────────────
document.addEventListener('DOMContentLoaded', () => {
    const copyBtn = document.getElementById('btn-copy-badge');
    const copyToast = document.getElementById('badge-copied-toast');
    if (!copyBtn || !copyToast) return;

    let toastTimer = null;
    const embedSnippet = '<a href="https://marckdp.github.io/DowP/"><img src="https://marckdp.github.io/DowP/img/dowp-88x31.gif" width="88" height="31" alt="DowP"></a>';

    copyBtn.addEventListener('click', (e) => {
        e.preventDefault();

        const showToast = () => {
            copyToast.classList.add('show');
            if (toastTimer) clearTimeout(toastTimer);
            toastTimer = setTimeout(() => {
                copyToast.classList.remove('show');
            }, 2000);
        };

        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(embedSnippet).then(showToast).catch(() => {
                fallbackCopy(embedSnippet, showToast);
            });
        } else {
            fallbackCopy(embedSnippet, showToast);
        }
    });

    function fallbackCopy(text, callback) {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        try {
            document.execCommand('copy');
            callback();
        } catch (err) {
            console.error('Error al copiar:', err);
        }
        document.body.removeChild(ta);
    }
});
