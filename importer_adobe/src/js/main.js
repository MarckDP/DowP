window.onload = function () {
    const csInterface = new CSInterface();
    // extendscript.js publica sus funciones en DowPHost y no sueltas (ver alli el porque).
    const evalHost = csInterface.evalScript.bind(csInterface);
    csInterface.evalScript = (script, callback) => evalHost('$.global.DowPHost.' + script, callback);
    const CURRENT_EXTENSION_VERSION = "1.9.6-beta.2";
    const serverUrl = "http://127.0.0.1:7788";
    let thisAppName = "Desconocido";
    let thisAppIdentifier = "unknown";
    let socket = null;
    let toggleLinked = false;

    // Utility for remote logging to DowP
    function sendLogToDowP(message, level = 'info') {
        if (socket && socket.connected) {
            socket.emit('log_message', { level: level, message: message });
        }
    }

    // ✅ NUEVO: Estado de conexión centralizado
    const connectionState = {
        isConnecting: false,
        isLaunching: false,
        lastAttempt: 0,
        attemptCount: 0,
        connectionTimeout: null,
        maxRetries: 3
    };

    // Ajustes del panel. Son los mismos para Premiere, After Effects, Photoshop y VEGAS, menos las
    // casillas de la linea de tiempo, que cada editor recuerda por su cuenta.
    const config = { pasteFolder: null, pasteTimeline: null, binName: null, autoLink: null };
    let appVersion = "";
    let mayAutoLink = true;
    let pasting = false;

    const TEXT = DowPLanguage.pick(DowPPlatform.language((csInterface.getHostEnvironment() || {}).appUILocale));
    const t = (text, ...values) => TEXT(text).replace(/\{(\d)\}/g, (_, i) => values[i]);

    let isSocketRegistered = false;

    let lastTimelineState = null;
    let checkingTimeline = false;
    let lastTimelineCheck = 0;
    const TIMELINE_CHECK_INTERVAL = 1500;

    let lastSuccessfulTimelineCheck = null;
    let timelineCheckFailureCount = 0;

    // Intencion del usuario sobre las casillas, separada de la disponibilidad real de la
    // linea de tiempo en el host. Sin esa separacion, un falso negativo momentaneo
    // borraba la eleccion del usuario y no se restauraba al recuperarse el estado.
    let panelReleased = false;
    let userWantsTimeline = false;
    let userWantsImages = false;
    let suppressIntentUpdate = false;

    // Importacion en curso: ExtendScript es de un solo hilo, asi que mientras importa no
    // puede responder a getActiveTimelineInfo().
    let importGuardCount = 0;
    let importGuardTimeout = null;

    // Identifica cada comprobacion para poder ignorar respuestas de llamadas viejas.
    let timelineCallSeq = 0;
    let currentTimelineCall = 0;

    let currentState = 'unconfigured';

    let messageQueue = [];
    let currentMessageType = 'info';
    let messageTimeout = null;
    let isShowingPersistentMessage = false;

    let isUpdateNoticeActive = false;
    let updateNoticeTimeout = null;

    const statusIndicator = document.getElementById('status-indicator');
    const logText = document.getElementById('log-text');
    const btnLink = document.getElementById('btn-check');
    const btnPaste = document.getElementById('btn-paste');
    const btnSettings = document.getElementById('btn-settings');
    const btnSendToDowp = document.getElementById('btn-send-to-dowp');
    const addToTimelineCheckbox = document.getElementById('add-to-timeline-checkbox');
    const addToTimelineContainer = document.getElementById('add-to-timeline-container');
    const importImagesCheckbox = document.getElementById('import-images-checkbox');
    const importImagesContainer = document.getElementById('import-images-container');

    // Copia sincrona de la ruta guardada, para los mensajes de estado (que no
    // pueden esperar al evalScript asincrono de storage.getDowpPath).
    let knownDowpPath = null;

    const storage = {
        getDowpPath: () => {
            return new Promise((resolve) => {
                csInterface.evalScript('loadConfig("dowpPath")', (result) => {
                    if (result && result !== "null" && result !== "") {
                        knownDowpPath = result;
                        resolve(result);
                    } else {
                        const legacy = localStorage.getItem('dowpPath');
                        if (legacy) {
                            storage.setDowpPath(legacy);
                            knownDowpPath = legacy;
                            resolve(legacy);
                        } else {
                            resolve(null);
                        }
                    }
                });
            });
        },

        setDowpPath: (path) => {
            return new Promise((resolve) => {
                const escaped = path.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
                csInterface.evalScript(`saveConfig("dowpPath", "${escaped}")`, (result) => {
                    if (result === "success") {
                        localStorage.setItem('dowpPath', path);
                        knownDowpPath = path;
                        resolve(true);
                    } else {
                        resolve(false);
                    }
                });
            });
        }
    };

    // ✅ NUEVO: Escuchar logs desde ExtendScript
    csInterface.addEventListener("com.dowp.log", function(event) {
        if (event.data) {
            try {
                var d = (typeof event.data === 'string') ? JSON.parse(event.data) : event.data;
                var msg = "[ExtendScript] " + d.message;
                console.log(msg);
                sendLogToDowP(msg, d.level || "info");
            } catch(e) {}
        }
    });

    // El boton enseña lo que pasa: 'busy' gira; 'done' y 'fail' se quitan solos.
    const pulses = new Map();
    function pulse(button, state) {
        clearTimeout(pulses.get(button));
        button.classList.remove('busy', 'done', 'fail');
        if (state) button.classList.add(state);
        if (state === 'done' || state === 'fail') pulses.set(button, setTimeout(() => pulse(button), state === 'done' ? 1200 : 3000));
    }

    // Solo se escribe lo que hay que leer: errores, avisos y 'notice'. Que algo va bien o esta en marcha ya lo dicen
    // los botones y el punto de color.
    function showMessage(text, type = 'info', persistent = false, duration = 0) {
        const DEFAULT_PERSISTENT_TIMEOUT = 8000;
        if (type === 'info' || type === 'success') text = '';

        currentMessageType = type;
        logText.textContent = text;
        logText.className = persistent ? type : '';

        if (messageTimeout) {
            clearTimeout(messageTimeout);
            messageTimeout = null;
        }

        if (persistent) {
            isShowingPersistentMessage = true;
            const wait = (duration && duration > 0) ? duration : DEFAULT_PERSISTENT_TIMEOUT;
            messageTimeout = setTimeout(() => {
                isShowingPersistentMessage = false;
                messageTimeout = null;
                try { updateStatusMessage(); } catch (e) { }
            }, wait);
        } else {
            if (duration && duration > 0) {
                messageTimeout = setTimeout(() => {
                    if (logText.textContent === text) logText.textContent = '';
                    messageTimeout = null;
                    try { updateStatusMessage(); } catch (e) { }
                }, duration);
            }
        }
    }

    const UNCONFIGURED_MESSAGE = t("Abre DowP: el panel lo encuentra solo. También puedes indicar dónde está en Ajustes.");

    function updateStatusMessage() {
        if (isShowingPersistentMessage) return;

        if (isUpdateNoticeActive) {
            return;
        }

        switch (currentState) {
            case 'unconfigured':
                showMessage(UNCONFIGURED_MESSAGE, 'notice');
                break;
            case 'connecting':
            case 'launching':
            case 'connected':
            case 'linked-elsewhere':
            case 'linked-other-app':
                showMessage("", 'info');
                break;
            case 'dowp-closed':
            case 'disconnected':
            default:
                if (knownDowpPath) {
                    showMessage("", 'info');
                } else {
                    showMessage(UNCONFIGURED_MESSAGE, 'notice');
                }
                break;
        }
    }

    function clearUpdateNotice() {
        if (isUpdateNoticeActive) {
            isUpdateNoticeActive = false;
            if (updateNoticeTimeout) {
                clearTimeout(updateNoticeTimeout);
                updateNoticeTimeout = null;
            }
            updateStatusMessage();
        }
    }

    const OTHER_NAMES = { premiere: 'Premiere', aftereffects: 'After Effects', photoshop: 'Photoshop', vegas: 'VEGAS', davinci: 'DaVinci' };

    function updateStatusIndicator() {
        let className = currentState;

        if (connectionState.isLaunching) {
            className = 'launching';
        } else if (currentState === 'linked-other-app') {
            className = 'linked-elsewhere';
        }

        statusIndicator.className = className;
        const other = (socket && socket.lastActiveTarget) || '';
        statusIndicator.title = {
            launching: t("Abriendo DowP…"),
            connecting: t("Conectando…"),
            connected: t("Vinculado con DowP"),
            'linked-other-app': t("Vinculado con {0}", OTHER_NAMES[other] || other),
            'linked-elsewhere': t("Sin vincular")
        }[connectionState.isLaunching ? 'launching' : currentState] || t("DowP está cerrado");
    }

    function setState(newState, data = null) {
        const previousState = currentState;
        currentState = newState;

        if (newState === 'launching') {
            updateStatusIndicator();
            updateStatusMessage();
            return;
        }

        if (data && socket) {
            socket.lastActiveTarget = data.activeTarget;
        }

        if (previousState !== newState || newState === 'linked-elsewhere') {
            updateStatusIndicator();
            updateStatusMessage();
        }
    }

    function setLinkButtonState(state) {
        const btn = document.getElementById('btn-check');
        if (!btn) return;

        btn.classList.remove('state-disconnected', 'state-connecting', 'state-connected', 'state-linked-other', 'state-linked-me');
        btn.setAttribute('aria-pressed', 'false');

        switch (state) {
            case 'disconnected':
                btn.classList.add('state-disconnected');
                btn.title = t('Abrir DowP');
                setIcon(btn, 'power');
                break;
            case 'connecting':
                btn.classList.add('state-connecting');
                btn.title = connectionState.isLaunching ? t('Abriendo DowP…') : t('Conectando…');
                setIcon(btn, connectionState.isLaunching ? 'power' : 'link');
                break;
            case 'connected':
                btn.classList.add('state-connected');
                btn.title = t('Vincular con DowP') + '\n' + t('Clic derecho: ver DowP');
                setIcon(btn, 'link');
                break;
            case 'linked-other':
                btn.classList.add('state-linked-other');
                btn.title = t('Traer el vínculo a este editor') + '\n' + t('Clic derecho: ver DowP');
                setIcon(btn, 'link');
                break;
            case 'linked-me':
                btn.classList.add('state-linked-me');
                btn.title = t('Vinculado: pulsa para desvincular') + '\n' + t('Clic derecho: ver DowP');
                setIcon(btn, 'check_circle');
                break;
            default:
                btn.classList.add('state-disconnected');
                btn.title = t('Abrir DowP');
                setIcon(btn, 'power');
        }

        const btnSend = document.getElementById('btn-send-to-dowp');
        if (btnSend) {
            const open = state === 'connected' || state === 'linked-me' || state === 'linked-other';
            btnSend.title = open ? t("Enviar selección a DowP") : t("Enviar selección a DowP (lo abre)");
        }
    }


    function _resolveTimelineElement() {
        return addToTimelineContainer || document.getElementById('add-to-timeline-container') || null;
    }

    function setTimelineActiveState(active, options = {}) {
        const el = _resolveTimelineElement();
        if (!el) return;

        el.classList.remove('glow-active', 'glow-strong', 'glow-pulse');

        const isStrong = options.strong || false;
        if (active && isStrong) {
            el.classList.add('glow-active', 'glow-strong', 'glow-pulse');
        }
    }

    // ✅ NUEVO: Función para resetear el estado de conexión
    function resetConnectionState() {
        connectionState.isConnecting = false;
        connectionState.attemptCount = 0;
        if (connectionState.connectionTimeout) {
            clearTimeout(connectionState.connectionTimeout);
            connectionState.connectionTimeout = null;
        }
    }

    // ✅ NUEVO: Verificar si podemos intentar conectar
    function canAttemptConnection() {
        const now = Date.now();
        const timeSinceLastAttempt = now - connectionState.lastAttempt;

        if (connectionState.isConnecting) {
            console.log("⏸️ Conexión ya en progreso");
            return false;
        }

        if (connectionState.isLaunching) {
            console.log("⏸️ DowP está iniciando");
            return false;
        }

        // ✅ CRÍTICO: Si ya alcanzamos el máximo de reintentos, NUNCA reintentar automáticamente
        if (connectionState.attemptCount >= connectionState.maxRetries) {
            console.log("🛑 Máximo de reintentos alcanzado. Se requiere acción manual.");
            return false;
        }

        if (timeSinceLastAttempt < 2000) {
            console.log("⏸️ Debounce: esperando 2s entre intentos");
            return false;
        }

        return true;
    }

    // ✅ REFACTORIZADO: Conexión al servidor con protecciones
    function connectToServer(forceConnection = false) {
        if (socket && socket.connected) {
            console.log("✅ Ya conectado al servidor");
            return;
        }

        if (!forceConnection && !canAttemptConnection()) {
            return;
        }

        console.log("🔌 Iniciando conexión al servidor...");

        connectionState.isConnecting = true;
        connectionState.lastAttempt = Date.now();
        connectionState.attemptCount++;

        if (!connectionState.isLaunching) {
            isShowingPersistentMessage = false;
            setState('connecting');
            updateStatusMessage();
            setLinkButtonState('connecting');
        }

        // ✅ CRÍTICO: Destruir socket anterior si existe
        if (socket) {
            console.log("🧹 Limpiando socket anterior");
            socket.removeAllListeners();
            socket.disconnect();
            socket = null;
        }

        // ✅ NUEVO: Timeout de seguridad (10 segundos)
        connectionState.connectionTimeout = setTimeout(() => {
            console.error("⏱️ Timeout de conexión alcanzado");
            resetConnectionState();

            if (!connectionState.isLaunching) {
                setState('dowp-closed');
                setLinkButtonState('disconnected');
            }
        }, 10000);

        socket = io(serverUrl, {
            transports: ['polling', 'websocket'],
            reconnectionAttempts: 3,
            reconnectionDelay: 2000,
            timeout: 8000
        });

        socket.on('connect', () => {
            console.log("✅ Conectado al servidor");
            resetConnectionState();

            if (connectionState.isLaunching) {
                connectionState.isLaunching = false;
                updateStatusIndicator();
            }

            if (!isSocketRegistered) {
                socket.emit('register', {
                    appIdentifier: thisAppIdentifier, extensionVersion: CURRENT_EXTENSION_VERSION,
                    effects: thisAppIdentifier === 'premiere', history: thisAppIdentifier === 'premiere'
                });
                isSocketRegistered = true;
            }

            setLinkButtonState('connected');
            deliver();

            setTimeout(() => {
                socket.emit('get_active_target');
            }, 500);
        });

        socket.on('connect_error', (err) => {
            console.error("❌ Error de conexión:", err.message);
            resetConnectionState();

            if (!connectionState.isLaunching) {
                setState('dowp-closed');
                setLinkButtonState('disconnected');
            }
        });

        socket.on('disconnect', (reason) => {
            console.log("🔌 Desconectado:", reason);
            isSocketRegistered = false;
            toggleLinked = false;
            resetConnectionState();

            if (!connectionState.isLaunching) {
                setState('disconnected');
                setLinkButtonState('disconnected');
            }
        });

        socket.on('active_target_update', (data) => {
            const activeTarget = data.activeTarget;
            if (config.autoLink && mayAutoLink && !activeTarget && !data.linkedEditor) {
                socket.emit('set_active_target', { targetApp: thisAppIdentifier });
            }
            mayAutoLink = false;  // solo al abrir el panel: desvincular a mano se respeta
            if (!activeTarget) {
                toggleLinked = false;
                setState('linked-elsewhere', data);
                setLinkButtonState('connected');
            } else if (activeTarget === thisAppIdentifier) {
                toggleLinked = true;
                setState('connected', data);
                setLinkButtonState('linked-me');
            } else {
                toggleLinked = false;
                setState('linked-other-app', data);
                setLinkButtonState('linked-other');
            }
        });

        socket.on('dowp_version', (data) => {
            appVersion = (data && data.appVersion) || '';
            showVersions();
            if (!appVersion) return;
            if (appVersion === CURRENT_EXTENSION_VERSION) {
                console.log(`Panel y DowP sincronizados en v${appVersion}`);
                return;
            }
            console.warn(`Desfase de version: panel v${CURRENT_EXTENSION_VERSION}, DowP v${appVersion}`);
            showVersionMismatchNotice(appVersion);
        });

        // DowP informa de su propia ruta al registrarnos: con eso el panel queda
        // configurado sin pasar por el ⚙️, y se corrige solo si DowP se movio.
        socket.on('dowp_path', async (data) => {
            let path = data && data.path;
            if (!path) return;
            path = DowPPlatform.normalizeTarget(path);
            if (path === knownDowpPath) return;
            const saved = await storage.setDowpPath(path);
            if (saved) {
                console.log(`[DowP] Ruta recibida de DowP y guardada: ${path}`);
            }
        });

        // DowP Quick busca y aplica efectos a traves del panel. Es aparte del envio de medios:
        // funciona sin vincular Premiere.
        socket.on('effects', (ask) => {
            const from = socket;
            const answer = (result) => {
                let data;
                try { data = JSON.parse(result); } catch (e) { data = { error: 'panel', detail: String(result) }; }
                from.emit('effects_answer', { ...data, number: ask.number });
            };
            if (ask.do === 'apply') {
                beginImportGuard();  // un aviso de Premiere puede tenerlo esperando
                const args = [ask.kind, ask.name].concat(ask.side ? [ask.side, Boolean(ask.alone)] : []).map((value) => JSON.stringify(value)).join(', ');
                csInterface.evalScript(`${ask.side ? 'applyTransitionForDowP' : 'applyEffectForDowP'}(${args})`, (result) => {
                    endImportGuard();
                    answer(result);
                });
            } else if (ask.do === 'export') {
                csInterface.evalScript(`exportSequenceForDowP(${JSON.stringify(ask.path)}, ${JSON.stringify(ask.seen || null)})`, answer);
            } else {
                csInterface.evalScript(ask.do === 'list' ? 'listEffectsForDowP()' : 'countSelectedForDowP()', answer);
            }
        });

        // Lo pide el otro panel, DowP Presets, a traves de DowP.
        socket.on('history', (ask) => {
            const from = socket;
            const range = ask.do === 'back' ? `${Number(ask.to)}, ${Number(ask.top)}` : '';
            csInterface.evalScript(`historyForDowP(${range})`, (result) => {
                let data;
                try { data = JSON.parse(result); } catch (e) { data = { error: String(result) }; }
                from.emit('history_answer', { ...data, id: ask.id, back: ask.back });
            });
        });

        socket.on('new_file', (data) => {
            if (data.filePackage) {
                importFileToProject(data.filePackage);
            }
        });

        socket.on('import_files', (data) => {
            if (data && data.files && data.files.length > 0) {
                console.log(`Recibido lote de ${data.files.length} elementos`);

                const normalFiles = [];

                data.files.forEach(pkg => {
                    if (pkg && pkg.filePath && pkg.subclips) {
                        // Subclips se procesan individualmente por ahora
                        importSubclipsToProject(pkg.filePath, pkg.subclips);
                    } else {
                        normalFiles.push(pkg);
                    }
                });

                if (normalFiles.length > 0) {
                    importBatchToProject(normalFiles, data.targetBin);
                }
            }
        });

        socket.on('import_subclips', (data) => {
            if (data && data.filePath && data.subclips && data.subclips.length > 0) {
                const msg = `Recibidos ${data.subclips.length} subclips para: ${data.filePath}`;
                console.log(msg);
                sendLogToDowP(msg, 'info');
                importSubclipsToProject(data.filePath, data.subclips);
            }
        });
    }

    function linkToThisApp() {
        clearUpdateNotice();

        // ✅ NUEVO: Al presionar el botón 🔗, resetear los contadores de reintento
        connectionState.attemptCount = 0;

        if (!socket || !socket.connected) {
            setLinkButtonState('connecting');

            if (socket) {
                socket.once('connect', () => {
                    socket.emit('set_active_target', { targetApp: thisAppIdentifier });
                });
            }

            connectToServer(true);
            return;
        }

        if (toggleLinked) {
            socket.emit('clear_active_target');
            return;
        }

        socket.emit('set_active_target', { targetApp: thisAppIdentifier });
        setLinkButtonState('connecting');
    }

    function runImportScript(script, callback) {
        // Unico punto por el que se lanzan los scripts que IMPORTAN. Mientras uno corre,
        // ExtendScript (de un solo hilo) no puede contestar a getActiveTimelineInfo(), asi
        // que se suspenden las comprobaciones de linea de tiempo hasta que vuelva: sin
        // esto, la comprobacion vencia por tiempo y apagaba la casilla justo en el
        // instante de importar (ver checkActiveTimeline).
        beginImportGuard();
        let settled = false;
        const button = pasting ? btnPaste : btnLink;
        pulse(button, 'busy');
        const job = `runJob("${Date.now()}", function () { return $.global.DowPHost.${script}; })`;
        const run = (attempt) => csInterface.evalScript(job, (result) => {
            // En Premiere, el error de otro panel puede cortar el script: se retoma donde iba
            const cut = /^(EvalScript error|Error en importForPremiere|Error creando subclips en Premiere)/.test(result);
            if (cut && thisAppIdentifier === 'premiere' && attempt < 4) { run(attempt + 1); return; }
            pulse(button, result === 'success' ? 'done' : 'fail');
            if (!settled) {
                settled = true;
                endImportGuard();
            }
            callback(result);
        });
        run(1);
    }

    function importFileToProject(filePackage) {
        const targetBinName = filePackage.targetBin || null;

        const AUDIO_EXTENSIONS = /\.(mp3|m4a|wav|flac|aac|ogg|opus|weba)$/i;
        const VIDEO_EXTENSIONS = /\.(mp4|mkv|webm|mov|avi|flv|wmv|m4v)$/i;
        // Incluye lo que exporta el Editor de Imagen de DowP (psd, avif, heic...): antes
        // caian en 'unknown' y no se importaban a ningun host.
        const IMAGE_EXTENSIONS = /\.(jpg|jpeg|png|gif|bmp|tiff|tif|webp|avif|heic|heif|psd|psb|svg|ico|tga)$/i;
        const SUBTITLE_EXTENSIONS = /\.(srt|vtt|ass|ssa|sub)$/i;

        const classifyFile = (path) => {
            if (AUDIO_EXTENSIONS.test(path)) return 'audio';
            if (VIDEO_EXTENSIONS.test(path)) return 'video';
            if (IMAGE_EXTENSIONS.test(path)) return 'image';
            if (SUBTITLE_EXTENSIONS.test(path)) return 'subtitle';
            return 'unknown';
        };

        const filesToImport = [];
        let hasAudio = false;
        let hasVideo = false;
        let hasImage = false;

        if (filePackage.video) {
            const type = classifyFile(filePackage.video);
            console.log("filePackage.video clasificado como:", type, filePackage.video);

            if (type === 'audio') {
                hasAudio = true;
                filesToImport.push(filePackage.video);
            } else if (type === 'video') {
                hasVideo = true;
                filesToImport.push(filePackage.video);
            } else if (type === 'image') {
                hasImage = true;
                filesToImport.push(filePackage.video);
            }
        }

        if (filePackage.thumbnail) {
            const type = classifyFile(filePackage.thumbnail);
            console.log("filePackage.thumbnail clasificado como:", type, filePackage.thumbnail);

            if (type !== 'subtitle') {
                filesToImport.push(filePackage.thumbnail);
                if (type === 'image') hasImage = true;
            }
        }

        if (filePackage.subtitle) {
            const type = classifyFile(filePackage.subtitle);
            console.log("filePackage.subtitle clasificado como:", type, filePackage.subtitle);

            if (type === 'subtitle') {
                filesToImport.push(filePackage.subtitle);
            }
        }

        console.log("Clasificación final - Audio:", hasAudio, "Video:", hasVideo, "Image:", hasImage);

        // Deduplicar array para evitar importar el mismo archivo dos veces si el video y la miniatura son el mismo
        const uniqueFilesToImport = [...new Set(filesToImport)];
        filesToImport.length = 0;
        filesToImport.push(...uniqueFilesToImport);

        console.log("Archivos a importar:", filesToImport);

        if (filesToImport.length === 0) {
            console.error("ERROR: filesToImport está vacío");
            console.error("filePackage.video:", filePackage.video);
            console.error("filePackage.thumbnail:", filePackage.thumbnail);
            console.error("filePackage.subtitle:", filePackage.subtitle);
            console.error("filePackage completo:", JSON.stringify(filePackage));
            showMessage(t("DowP no envió ningún archivo. Comprueba que la descarga terminó bien."), 'error', true, 5000);
            return;
        }


        const escapeForExtendScript = (str) => {
            return str
                .replace(/\\/g, '\\\\')
                .replace(/"/g, '\\"')
                .replace(/'/g, "\\'");
        };

        const fileListJSON = JSON.stringify(filesToImport);
        const escapedJSON = escapeForExtendScript(fileListJSON);

        const shouldAddToTimeline = addToTimelineCheckbox.checked;
        const shouldImportImages = importImagesCheckbox.checked;

        const escapedBinName = targetBinName ? `"${escapeForExtendScript(targetBinName)}"` : "null";

        if (shouldAddToTimeline) {
            csInterface.evalScript('getActiveTimelineInfo()', (result) => {
                try {
                    const timelineInfo = JSON.parse(result);
                    if (timelineInfo.hasActiveTimeline) {
                        console.log("Timeline activa encontrada. Playhead:", timelineInfo.playheadTime);
                        runImportScript(
                            `importFiles("${escapedJSON}", true, ${timelineInfo.playheadTime}, ${shouldImportImages}, ${escapedBinName})`,
                            (importResult) => {
                                console.log("Resultado de importación:", importResult);
                                handleImportResult(importResult);
                            }
                        );
                    } else {
                        showMessage(t("No hay una secuencia o composición activa"), 'error', true, 5000);
                        console.error("No timeline activa");
                    }
                } catch (e) {
                    showMessage(t('No se pudo leer la línea de tiempo: {0}', e.message), 'error', true, 5000);
                    console.error("Error procesando timeline:", e);
                }
            });
        } else {
            console.log("Importando sin timeline, archivo(s):", filesToImport);
            runImportScript(
                `importFiles("${escapedJSON}", false, 0, ${shouldImportImages}, ${escapedBinName})`,
                (importResult) => {
                    console.log("Resultado de importación (sin timeline):", importResult);
                    handleImportResult(importResult);
                }
            );
        }
    }

    function importSubclipsToProject(filePath, subclips) {

        const escapeForExtendScript = (str) => {
            return str
                .replace(/\\/g, '\\\\')
                .replace(/"/g, '\\"')
                .replace(/'/g, "\\'");
        };

        const escapedFilePath = escapeForExtendScript(filePath);
        const subclipsJSON = JSON.stringify(subclips);
        const escapedJSON = escapeForExtendScript(subclipsJSON);

        const shouldAddToTimeline = addToTimelineCheckbox.checked;

        if (shouldAddToTimeline) {
            csInterface.evalScript('getActiveTimelineInfo()', (result) => {
                try {
                    const timelineInfo = JSON.parse(result);
                    const playhead = (timelineInfo && timelineInfo.hasActiveTimeline) ? timelineInfo.playheadTime : 0;
                    const playheadTicks = (timelineInfo && timelineInfo.hasActiveTimeline) ? timelineInfo.playheadTicks : "0";
                    runImportScript(
                        `importSubclips("${escapedFilePath}", "${escapedJSON}", true, ${playhead}, "${playheadTicks}")`,
                        (importResult) => {
                            console.log("Resultado de importación de subclips:", importResult);
                            sendLogToDowP(`Resultado subclips (con timeline): ${importResult}`, importResult === 'success' ? 'info' : 'error');
                            handleImportResult(importResult);
                        }
                    );
                } catch (e) {
                    runImportScript(
                        `importSubclips("${escapedFilePath}", "${escapedJSON}", false, 0, "0")`,
                        (importResult) => handleImportResult(importResult)
                    );
                }
            });
        } else {
            runImportScript(
                `importSubclips("${escapedFilePath}", "${escapedJSON}", false, 0, "0")`,
                (importResult) => {
                    console.log("Resultado de importación de subclips (sin timeline):", importResult);
                    sendLogToDowP(`Resultado subclips (sin timeline): ${importResult}`, importResult === 'success' ? 'info' : 'error');
                    handleImportResult(importResult);
                }
            );
        }
    }

    function handleImportResult(result) {
        if (result === "success") {
            showMessage('', 'success');
        } else {
            showMessage(t('No se pudo importar: {0}', t(String(result).replace(/^Error: /, ''))), 'error', true, 6000);
        }
    }

    function importBatchToProject(fileList, targetBinName) {
        const host = thisAppIdentifier;

        // Flatten fileList (array of filePackage objects) into an array of string paths
        const filesToImport = [];
        if (Array.isArray(fileList)) {
            fileList.forEach(filePackage => {
                if (typeof filePackage === 'string') {
                    // Backwards compatibility if it's already a string
                    filesToImport.push(filePackage);
                } else if (filePackage) {
                    if (filePackage.video) filesToImport.push(filePackage.video);
                    if (filePackage.thumbnail) filesToImport.push(filePackage.thumbnail);
                    if (filePackage.subtitle) filesToImport.push(filePackage.subtitle);
                }
            });
        }

        const uniqueFilesToImport = [...new Set(filesToImport)];
        const totalFiles = uniqueFilesToImport.length;

        const escapeForExtendScript = (str) => {
            return str
                .replace(/\\/g, '\\\\')
                .replace(/"/g, '\\"')
                .replace(/'/g, "\\'");
        };

        const escapedBinName = targetBinName ? `"${escapeForExtendScript(targetBinName)}"` : "null";
        const shouldAddToTimeline = addToTimelineCheckbox.checked;
        const shouldImportImages = importImagesCheckbox.checked;

        const executeBatchImport = (playheadTime) => {
            if (host === 'premiere') {

                const fileListJSON = JSON.stringify(uniqueFilesToImport);
                const escapedJSON = escapeForExtendScript(fileListJSON);

                console.log("Importando lote a Premiere:", uniqueFilesToImport);

                runImportScript(
                    `importFiles("${escapedJSON}", ${shouldAddToTimeline}, ${playheadTime}, ${shouldImportImages}, ${escapedBinName})`,
                    (importResult) => {
                        console.log("Resultado de importación (lote Premiere):", importResult);
                        handleImportResult(importResult);
                    }
                );

            } else if (host === 'aftereffects' || host === 'photoshop') {
                // Photoshop, como AE, no tiene una llamada de lote: se importa de a una,
                // con una pausa entre archivos para no encolar acciones sobre un host que
                // todavia esta abriendo/colocando la anterior.
                console.log(`Importando lote a ${host} (uno por uno)...`);
                let importedCount = 0;
                let errorCount = 0;

                function importNext(index) {
                    if (index >= totalFiles) {
                        showMessage(errorCount > 0 ? t('Importados: {0}. No se pudieron: {1}', importedCount, errorCount) : t('Importados: {0}', importedCount),
                                    errorCount > 0 ? 'warning' : 'success', true, 3000);
                        return;
                    }

                    const fileToImport = uniqueFilesToImport[index];
                    const fileListJSON = JSON.stringify([fileToImport]);
                    const escapedJSON = escapeForExtendScript(fileListJSON);


                    runImportScript(
                        `importFiles("${escapedJSON}", ${shouldAddToTimeline}, ${playheadTime}, ${shouldImportImages}, ${escapedBinName})`,
                        (importResult) => {
                            if (importResult === "success") {
                                importedCount++;
                            } else {
                                errorCount++;
                                console.warn(`Error al importar ${fileToImport}: ${importResult}`);
                            }

                            setTimeout(() => importNext(index + 1), 500);
                        }
                    );
                }

                importNext(0);
            } else {
                console.error(`Host desconocido '${host}', no se puede importar el lote.`);
            }
        }; // Fin de executeBatchImport

        if (shouldAddToTimeline) {
            csInterface.evalScript('getActiveTimelineInfo()', (result) => {
                try {
                    const timelineInfo = JSON.parse(result);
                    if (timelineInfo.hasActiveTimeline) {
                        console.log("Timeline activa encontrada (Batch). Playhead:", timelineInfo.playheadTime);
                        executeBatchImport(timelineInfo.playheadTime);
                    } else {
                        showMessage(t("No hay una secuencia o composición activa"), 'error', true, 5000);
                        console.error("No timeline activa");
                    }
                } catch (e) {
                    showMessage(t('No se pudo leer la línea de tiempo: {0}', e.message), 'error', true, 5000);
                    console.error("Error procesando timeline:", e);
                }
            });
        } else {
            executeBatchImport(0);
        }
    }

    // Dialogo para elegir DowP. En macOS se usa el panel nativo de CEP: el
    // Folder.selectDlg de ExtendScript no deja seleccionar un bundle .app (lo
    // trata como carpeta a la que entrar) y el dialogo acababa en "cancelado".
    // Devuelve la ruta, "cancel" o "error: ...", igual que selectDowPExecutable.
    function pickDowPPath(callback) {
        const fs = window.cep && window.cep.fs;
        if (DowPPlatform.isMac() && fs && typeof fs.showOpenDialogEx === 'function') {
            try {
                const res = fs.showOpenDialogEx(false, false, t("Selecciona {0}", "DowP.app"), "/Applications", ["app"]);
                if (res && res.err === 0 && res.data && res.data.length > 0) {
                    callback(res.data[0]);
                    return;
                }
                if (res && res.err === 0) {
                    callback("cancel");
                    return;
                }
                console.warn(`[DowP] showOpenDialogEx fallo (err ${res && res.err}); usando ExtendScript`);
            } catch (e) {
                console.warn(`[DowP] showOpenDialogEx lanzo ${e}; usando ExtendScript`);
            }
        }
        csInterface.evalScript('selectDowPExecutable()', callback);
    }

    async function setDowPPath() {
        clearUpdateNotice();
        showMessage(t('Selecciona {0}', DowPPlatform.targetLabel()), 'info', true);
        pickDowPPath(async (result) => {
            if (result && result.indexOf("error:") === 0) {
                console.error(`[DowP] Error en el selector de ruta: ${result}`);
                showMessage(t('No se pudo abrir el selector ({0}).', result.substring(6).trim()), 'error', true, 6000);
                return;
            }
            if (result && result !== "cancel") {
                // En macOS el usuario puede acabar senalando el binario interno
                // del bundle; normalizeTarget lo repliega al .app.
                result = DowPPlatform.normalizeTarget(result);

                if (!DowPPlatform.pathExists(result)) {
                    showMessage(t('No se encontró {0} en esa ruta.', DowPPlatform.targetLabel()), 'error', true, 5000);
                    return;
                }

                const saved = await storage.setDowpPath(result);
                if (saved) {
                    showMessage(t('Ruta guardada.'), 'success', true, 3000);
                    showSettings();
                    setState('disconnected');
                    connectToServer();
                } else {
                    showMessage(t('No se pudieron guardar los ajustes.'), 'error', true, 5000);
                }
            } else {
                showMessage("", 'info');
                isShowingPersistentMessage = false;
            }
        });
    }

    async function launchDowP() {
        clearUpdateNotice();
        const path = await storage.getDowpPath();
        if (!path) {
            showMessage(t("Indica en Ajustes dónde está DowP."), 'error', true, 5000);
            dropWaiting();
            return;
        }

        // ✅ NUEVO: Al lanzar DowP, resetear los contadores de reintento
        connectionState.attemptCount = 0;
        connectionState.isLaunching = true;
        setState('launching');
        setLinkButtonState('connecting');

        // El lanzamiento vive en la capa CEP (Node / cep.process), no en
        // ExtendScript: es el unico camino que existe en macOS, y de paso
        // evita el .bat temporal en Windows.
        DowPPlatform.launch(path, thisAppIdentifier, csInterface, (ok, detail) => {
            if (ok) {
                console.log(`[DowP] Lanzado via ${detail}`);
                return;
            }

            console.error(`[DowP] No se pudo lanzar: ${detail}`);
            connectionState.isLaunching = false;
            resetConnectionState();
            setState('disconnected');
            setLinkButtonState('disconnected');
            dropWaiting();
            showMessage(t('No se pudo abrir DowP ({0}). Revisa su ruta en Ajustes.', detail), 'error', true, 8000);
        });

        setTimeout(() => {
            if (connectionState.isLaunching) {
                connectToServer(true);
            }
        }, 2000);

        setTimeout(() => {
            if (connectionState.isLaunching) {
                connectionState.isLaunching = false;
                dropWaiting();
                showMessage(t("DowP tarda demasiado en abrir. Revisa su ruta en Ajustes."), 'error', true, 8000);
                setState('disconnected');
                resetConnectionState();
            }
        }, 30000);
    }

    function beginImportGuard() {
        importGuardCount++;
        clearTimeout(importGuardTimeout);
        // Salvavidas: si algun callback de importacion nunca vuelve, el panel no puede
        // quedarse sin comprobar la linea de tiempo para siempre.
        importGuardTimeout = setTimeout(() => { importGuardCount = 0; }, 180000);
    }

    function endImportGuard() {
        importGuardCount = Math.max(0, importGuardCount - 1);
        if (importGuardCount > 0) return;
        clearTimeout(importGuardTimeout);
        importGuardTimeout = null;
        // Terminada la importacion, resincronizar ya, saltando el acelerador.
        lastTimelineCheck = 0;
        checkActiveTimeline();
    }

    function noteTimelineCheckFailure() {
        // Un fallo transitorio (host ocupado, respuesta lenta o ilegible) se tolera igual
        // que una respuesta negativa suelta. Antes, el vencimiento por tiempo apagaba el
        // estado a la primera, saltandose justo esta tolerancia.
        if (lastSuccessfulTimelineCheck && timelineCheckFailureCount < 5) {
            timelineCheckFailureCount++;
            return;
        }
        timelineCheckFailureCount = 0;
        lastSuccessfulTimelineCheck = null;
        updateTimelineState(false);
    }

    function checkActiveTimeline() {
        // Mientras una importacion corre, el motor de ExtendScript esta ocupado y no puede
        // contestar: la comprobacion venceria por tiempo y apagaria la casilla justo en el
        // instante de importar, que es el sintoma que se veia en Premiere y en AE.
        if (importGuardCount > 0) return;

        const now = Date.now();

        if (now - lastTimelineCheck < TIMELINE_CHECK_INTERVAL) {
            return;
        }
        lastTimelineCheck = now;

        if (checkingTimeline) return;

        checkingTimeline = true;
        const callId = ++timelineCallSeq;
        currentTimelineCall = callId;

        // Vencimiento blando: decide el estado CON tolerancia, pero no da por perdida la
        // llamada -- la respuesta real puede llegar despues y es la que manda.
        const softTimeout = setTimeout(() => {
            if (currentTimelineCall === callId) {
                noteTimelineCheckFailure();
            }
        }, 1000);

        // Vencimiento duro: solo para no quedar bloqueado si el host no responde nunca.
        const hardTimeout = setTimeout(() => {
            if (currentTimelineCall === callId) {
                checkingTimeline = false;
            }
        }, 15000);

        csInterface.evalScript('getActiveTimelineInfo()', (result) => {
            clearTimeout(softTimeout);
            clearTimeout(hardTimeout);

            if (currentTimelineCall !== callId) return; // respuesta de una llamada vieja
            checkingTimeline = false;

            try {
                const info = JSON.parse(result);

                if (info.hasActiveTimeline) {
                    lastSuccessfulTimelineCheck = info;
                    timelineCheckFailureCount = 0;
                    updateTimelineState(true, info);
                } else {
                    noteTimelineCheckFailure();
                }
            } catch (e) {
                noteTimelineCheckFailure();
            }
        });
    }

    // Photoshop no tiene linea de tiempo: la misma casilla pasa a significar "colocar en
    // el documento activo" (y si no hay documento, cada imagen se abre como documento
    // nuevo). La de "importar imagenes a la linea de tiempo" no tiene sentido ahi.
    function isPhotoshopHost() {
        return thisAppIdentifier === 'photoshop';
    }

    function timelineLabels(hasTarget, targetName) {
        if (isPhotoshopHost()) {
            return hasTarget
                ? (targetName ? t('Colocar en: {0}', targetName) : t('Colocar en el documento activo'))
                : t('No hay ningún documento abierto (se abrirá uno nuevo)');
        }
        return hasTarget
            ? (targetName ? t('Añadir a: {0}', targetName) : t('Añadir a la línea de tiempo activa'))
            : t('No hay una secuencia o composición activa');
    }

    // El tono de la interfaz del programa (mas oscuro, oscuro o claro). Se vuelve a mirar cada segundo ademas de con el
    // aviso de Adobe, que no todas las versiones mandan.
    let hostColor = '';
    function followHostTheme() {
        let c;
        try { c = JSON.parse(window.__adobe_cep__.getHostEnvironment()).appSkinInfo.panelBackgroundColor.color; } catch (e) { return; }
        if (!c || !(c.alpha > 0)) return;
        const rgb = [c.red, c.green, c.blue].map(Math.round);
        if (rgb.some((v) => !(v >= 0 && v <= 255)) || rgb.join() === hostColor) return;
        hostColor = rgb.join();
        // El tema mas oscuro se anuncia como 30,30,30 y se pinta en 29,29,29.
        const real = hostColor === '30,30,30' ? '29,29,29' : hostColor;
        document.documentElement.style.setProperty('--back', `rgb(${real})`);
        document.documentElement.classList.toggle('light', rgb[0] * 0.299 + rgb[1] * 0.587 + rgb[2] * 0.114 > 140);
        console.log(`[DowP] Color de la interfaz de ${thisAppIdentifier}: ${hostColor}`);
        sendLogToDowP(`Color de la interfaz de ${thisAppIdentifier}: ${hostColor}`);
    }

    function applyHostUiMode() {
        if (isPhotoshopHost() && importImagesContainer) {
            importImagesContainer.style.display = 'none';
            Array.prototype.forEach.call(document.querySelectorAll('.no-photoshop'), (el) => { el.hidden = true; });
        }
    }

    function unpersistPhotoshop() {
        // Contrario de makePhotoshopPersistent: devuelve la extension a su ciclo de vida
        // normal para que Photoshop pueda descargarla.
        if (!isPhotoshopHost()) return;
        try {
            const event = new CSEvent('com.adobe.PhotoshopUnPersistent', 'APPLICATION');
            event.extensionId = 'com.dowp.importer';
            csInterface.dispatchEvent(event);
            console.log('[DowP] Persistencia retirada en Photoshop.');
        } catch (e) {
            console.error('[DowP] No se pudo retirar la persistencia:', e);
        }
    }

    function releaseOnPanelClose() {
        // CERRAR el panel debe desconectar, como en Premiere y After Effects; MINIMIZARLO
        // no. Al cerrarlo, el host descarga la pagina y esto se dispara: se retira la
        // persistencia y se cierra el socket a proposito, para que DowP se entere en el
        // acto en vez de esperar a que caduque la conexion. Al minimizar no hay descarga,
        // asi que no pasa por aqui y la conexion sigue viva.
        if (panelReleased) return;
        panelReleased = true;
        unpersistPhotoshop();
        try {
            if (socket && socket.connected) {
                socket.emit('clear_active_target');
                socket.disconnect();
            }
        } catch (e) {}
    }

    function makePhotoshopPersistent() {
        // Photoshop DESCARGA la extension en cuanto su panel deja de estar visible
        // (minimizado, contraido o en una pestana de fondo): el contexto JS muere, el
        // socket se cae y DowP deja de ver a Photoshop como cliente, asi que tampoco se
        // puede vincular desde DowP. Premiere y After Effects no hacen esto, por eso solo
        // se notaba en Photoshop.
        //
        // La solucion oficial es declarar la extension como persistente: mientras lo
        // este, Photoshop la mantiene cargada aunque el panel no se vea. Es especifico de
        // Photoshop; en los otros hosts este evento no existe y no pasa nada.
        if (!isPhotoshopHost()) return;
        try {
            const event = new CSEvent('com.adobe.PhotoshopPersistent', 'APPLICATION');
            event.extensionId = 'com.dowp.importer';
            csInterface.dispatchEvent(event);
            console.log('[DowP] Extension declarada persistente en Photoshop.');
        } catch (e) {
            console.error('[DowP] No se pudo hacer persistente la extension:', e);
        }
    }

    function updateTimelineState(hasActiveTimeline, info) {
        const timelineName = (info && info.timelineName) ? info.timelineName : '';

        if (lastTimelineState !== hasActiveTimeline) {
            lastTimelineState = hasActiveTimeline;
            addToTimelineCheckbox.disabled = !hasActiveTimeline;

            // La casilla refleja "hay linea de tiempo Y el usuario la quiere". Al volver
            // la linea de tiempo se restaura sola la eleccion del usuario, en vez de
            // quedar habilitada pero apagada como pasaba antes.
            const shouldBeChecked = hasActiveTimeline && userWantsTimeline;
            if (addToTimelineCheckbox.checked !== shouldBeChecked) {
                suppressIntentUpdate = true;
                addToTimelineCheckbox.checked = shouldBeChecked;
                addToTimelineCheckbox.dispatchEvent(new Event('change'));
                suppressIntentUpdate = false;
            }
        }

        addToTimelineContainer.title = timelineLabels(hasActiveTimeline, timelineName);

        setTimelineActiveState(hasActiveTimeline, { strong: addToTimelineCheckbox.checked });
    }

    function reportPanelVisibility(source, eventData) {
        if (!isPhotoshopHost()) return;
        let windowVisible = 'n/d';
        try { windowVisible = String(csInterface.isWindowVisible()); } catch (e) {}
        sendLogToDowP(
            `Panel: ${source}=${eventData} | isWindowVisible=${windowVisible} | ` +
            `hidden=${document.hidden} | tamaño=${window.innerWidth}x${window.innerHeight}`,
            'info'
        );
    }

    function refreshTimelineNow() {
        lastTimelineCheck = 0;   // el host acaba de avisar: saltar el acelerador
        checkActiveTimeline();
    }

    function setupEventListeners() {
        // Premiere avisa cuando cambia la secuencia activa, asi que el estado se refresca
        // al instante en vez de esperar al siguiente sondeo. Es aditivo: si algun
        // identificador no existe en esta version del host, ese listener nunca se dispara
        // y el sondeo sigue cubriendo el caso.
        const HOST_TIMELINE_EVENTS = [
            'com.dowp.sequenceChanged',
            'com.adobe.PremierePro.event.ActiveSequenceChanged',
            'com.adobe.PremierePro.event.SequenceActivated',
            'com.adobe.PremierePro.event.SequenceSelectionChanged'
        ];
        HOST_TIMELINE_EVENTS.forEach((eventType) => {
            try {
                csInterface.addEventListener(eventType, () => {
                    refreshTimelineNow();
                });
            } catch (e) {}
        });

        if (thisAppIdentifier === 'premiere') {
            // Registra el enlace del lado de ExtendScript que emite 'com.dowp.sequenceChanged'.
            try {
                csInterface.evalScript('bindSequenceEvents()', (res) => {
                    console.log('[DowP] bindSequenceEvents ->', res);
                });
            } catch (e) {}
        }

        window.addEventListener('beforeunload', releaseOnPanelClose);
        window.addEventListener('unload', releaseOnPanelClose);

        // Diagnostico de visibilidad: CEP no ofrece ninguna forma de distinguir "panel
        // cerrado" de "panel minimizado/en pestana de fondo", asi que se dejan anotados en
        // el log de DowP los valores que SI podrian distinguirlos. Si algun dia cerrar no
        // desconectara (porque el host no descargue la pagina), estos numeros dicen que
        // criterio usar sin tener que adivinar.
        csInterface.addEventListener('com.adobe.csxs.events.WindowVisibilityChanged', (ev) => {
            reportPanelVisibility('WindowVisibilityChanged', ev && ev.data);
        });

        window.addEventListener('focus', () => {
            checkActiveTimeline();
        });

        document.addEventListener('visibilitychange', () => {
            if (!document.hidden) {
                checkActiveTimeline();
                // Si el host suspendio el panel mientras estaba oculto, la conexion pudo
                // caerse sin que nadie lo notara: al volver, se reintenta.
                if (!socket || !socket.connected) {
                    connectToServer();
                }
            }
        });

        addToTimelineCheckbox.addEventListener('click', () => {
            checkActiveTimeline();
        });
    }

    addToTimelineCheckbox.addEventListener('change', () => {
        const isChecked = addToTimelineCheckbox.checked;

        // Solo cuenta como intencion del usuario si el cambio NO lo hizo el panel al
        // sincronizar con el estado del host (ver updateTimelineState).
        if (!suppressIntentUpdate) {
            userWantsTimeline = isChecked;
            saveSetting('timeline_' + thisAppIdentifier, isChecked);
        }

        importImagesCheckbox.disabled = !isChecked;

        if (isChecked) {
            addToTimelineContainer.classList.add('is-active');
            importImagesContainer.classList.remove('is-disabled');
            // Devolver tambien la eleccion de "importar imagenes", que se apagaba en
            // cascada al perderse la linea de tiempo.
            if (importImagesCheckbox.checked !== userWantsImages) {
                const previousSuppress = suppressIntentUpdate;
                suppressIntentUpdate = true;
                importImagesCheckbox.checked = userWantsImages;
                importImagesCheckbox.dispatchEvent(new Event('change'));
                suppressIntentUpdate = previousSuppress;
            }
        } else {
            addToTimelineContainer.classList.remove('is-active');
            importImagesContainer.classList.add('is-disabled');
            if (importImagesCheckbox.checked) {
                const previousSuppress = suppressIntentUpdate;  // apagarla en cascada no es elegir
                suppressIntentUpdate = true;
                importImagesCheckbox.checked = false;
                importImagesCheckbox.dispatchEvent(new Event('change'));
                suppressIntentUpdate = previousSuppress;
            }
        }
        setTimelineActiveState(lastTimelineState, { strong: isChecked });
    });

    importImagesCheckbox.addEventListener('change', () => {
        if (!suppressIntentUpdate) {
            userWantsImages = importImagesCheckbox.checked;
            saveSetting('images_' + thisAppIdentifier, userWantsImages);
        }
        if (importImagesCheckbox.checked) {
            importImagesContainer.classList.add('is-active');
        } else {
            importImagesContainer.classList.remove('is-active');
        }
    });

    // ── Aviso de desfase de version ──
    // El panel y DowP comparten numero de version: el panel se instala DESDE la app,
    // viaja dentro de su bundle y no tiene canal de actualizacion propio. Por eso aqui
    // ya no se consulta ningun servidor: la version de la app llega por el socket en el
    // evento 'dowp_version', respuesta al 'register'. Si no coinciden es que quedo una
    // instalacion vieja del panel, y se arregla desde la propia app.
    //
    // Reutiliza isUpdateNoticeActive/updateNoticeTimeout, el mecanismo de aviso fijo que
    // hace que updateStatusMessage() no sobrescriba el mensaje mientras esta visible.
    function showVersionMismatchNotice(appVersion) {
        const logArea = document.getElementById('log-text');
        if (!logArea) return;

        if (updateNoticeTimeout) {
            clearTimeout(updateNoticeTimeout);
        }
        isUpdateNoticeActive = true;

        logArea.textContent = t("El panel es de otra versión ({0}) que DowP ({1}). Reinstálalo en DowP, en Ajustes > Integraciones.", CURRENT_EXTENSION_VERSION, appVersion);
        logArea.className = 'warning';

        updateNoticeTimeout = setTimeout(() => {
            if (isUpdateNoticeActive) {
                clearUpdateNotice();
            }
        }, 20000);
    }

    // La seleccion que espera a que DowP abra.
    let waitingToSend = null;
    function deliver() {
        if (!waitingToSend) return;
        const { items, skipped, unsaved } = waitingToSend;
        waitingToSend = null;
        socket.emit('adobe_push_files', {
            items: items,
            skipped: skipped,
            // Compatibilidad: solo las rutas, para cualquier consumidor viejo.
            files: items.map((it) => it.path)
        });
        pulse(btnSendToDowp, 'done');
        if (skipped.length > 0) {
            showMessage(t('Enviados a DowP: {0}', items.length) + '. ' + t('Sin enviar: {0}', skipped.join(' | ')), 'warning', true, 8000);
            sendLogToDowP(`Elementos no enviados: ${skipped.join(' | ')}`, 'warning');
        } else if (unsaved) {
            showMessage(t('Se envió la última versión guardada. Los cambios sin guardar no van.'), 'notice', true, 6000);
        } else {
            showMessage('');
        }
    }

    function dropWaiting() {
        if (!waitingToSend) return;
        waitingToSend = null;
        pulse(btnSendToDowp, 'fail');
    }

    // Clic derecho en el boton de DowP: lo abre o lo trae delante. Lanzarlo otra vez solo activa su ventana.
    async function showDowP() {
        if (!socket || !socket.connected) {
            if (!connectionState.isLaunching) launchDowP();
            return;
        }
        const path = await storage.getDowpPath();
        if (!path) {
            showMessage(t("Indica en Ajustes dónde está DowP."), 'error', true, 5000);
            return;
        }
        DowPPlatform.launch(path, thisAppIdentifier, csInterface, (ok, detail) => {
            if (!ok) showMessage(t('No se pudo abrir DowP ({0}). Revisa su ruta en Ajustes.', detail), 'error', true, 8000);
        });
    }

    function sendSelectionToDowP() {
        csInterface.evalScript('getSelectionForDowP()', (result) => {
            try {
                const parsed = JSON.parse(result);
                const items = parsed.items || [];
                const skipped = parsed.skipped || [];

                if (items.length === 0) {
                    if (skipped.length > 0) {
                        // No se manda nada, pero el usuario tenia algo seleccionado: hay
                        // que decirle POR QUE, en vez de un "nada seleccionado" enganoso.
                        pulse(btnSendToDowp, 'fail');
                        showMessage(t('No se pudo enviar nada: {0}', skipped.join(' | ')), 'warning', true, 8000);
                        sendLogToDowP(`Seleccion descartada: ${skipped.join(' | ')}`, 'warning');
                    } else {
                        pulse(btnSendToDowp, 'fail');
                        showMessage(t("No hay nada seleccionado en la línea de tiempo ni en el proyecto."), 'warning', true, 3000);
                    }
                    return;
                }

                waitingToSend = { items: items, skipped: skipped, unsaved: parsed.unsaved };
                if (socket && socket.connected) deliver();
                else {
                    pulse(btnSendToDowp, 'busy');
                    if (!connectionState.isLaunching) launchDowP();
                }
            } catch (e) {
                console.error("Error al parsear la seleccion:", e, result);
                showMessage(t("No se pudo leer la selección: {0}", e.message), 'error', true, 4000);
            }
        });
    }

    // ── Pegar ───────────────────────────────────────────────────────────
    // Imagenes copiadas (del navegador, una captura...) y archivos de medios copiados. Los enlaces
    // no: para descargar estan DowP y su lanzador.
    const MEDIA = /\.(mp3|m4a|wav|flac|aac|ogg|opus|weba|aif|aiff|wma|mp4|mkv|webm|mov|avi|flv|wmv|m4v|mpg|mpeg|mts|m2ts|mxf|3gp|ts|jpg|jpeg|png|gif|bmp|tiff|tif|webp|avif|heic|heif|psd|psb|svg|ico|tga|exr|dpx|ai|eps)$/i;

    function hostCall(script) {
        return new Promise((resolve) => csInterface.evalScript(script, resolve));
    }

    // Donde guardar lo pegado: { folder, unsaved }
    async function pasteFolder() {
        if (config.pasteFolder) return { folder: config.pasteFolder, unsaved: false };
        const place = JSON.parse(await hostCall('getProjectPlace()'));
        const base = place.project || DowPPlatform.join(place.documents, 'DowP');
        return { folder: DowPPlatform.join(base, t('Pegados')), unsaved: !place.project };
    }

    async function pasteClipboard() {
        if (pasting) return;
        pasting = true;
        clearUpdateNotice();
        showMessage('', 'info');
        pulse(btnPaste, 'busy');
        const fail = (text, type) => {
            pulse(btnPaste, 'fail');
            showMessage(text, type || 'warning', true, 5000);
        };
        try {
            const { folder, unsaved } = await pasteFolder();
            const two = (n) => ('0' + n).slice(-2), d = new Date();
            const name = `${t('Pegado')} ${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}.${two(d.getMinutes())}.${two(d.getSeconds())}.png`;
            const found = await new Promise((resolve, reject) => DowPPlatform.readClipboard(
                DowPPlatform.freeName(folder, name), (error, result) => error ? reject(new Error(error)) : resolve(result)));

            if (!found.saved && !found.files.length) return fail(t('No hay ninguna imagen ni archivo copiado'));
            const media = found.files.filter((f) => MEDIA.test(f));
            if (!found.saved && !media.length) return fail(t('Lo copiado no es un video, audio o imagen'));

            const files = found.saved ? [found.saved] : media.map((f) => DowPPlatform.keepFile(f, folder));
            const toTimeline = config.pasteTimeline !== false;
            const info = toTimeline ? JSON.parse(await hostCall('getActiveTimelineInfo()')) : {};
            const list = JSON.stringify(JSON.stringify(files));
            const result = await new Promise((resolve) => runImportScript(
                `importFiles(${list}, ${Boolean(info.hasActiveTimeline)}, ${info.playheadTime || 0}, true, null, true)`, resolve));
            sendLogToDowP(`Pegado: ${files.join(' | ')} -> ${result}`, result === 'success' ? 'info' : 'error');
            if (result !== 'success') {
                handleImportResult(result);
            } else if (found.saved && unsaved) {
                showMessage(t('Pegado. El proyecto aún no está guardado: la imagen está en {0}', folder), 'notice', true, 8000);
            }
        } catch (e) {
            console.error('[DowP] Pegar:', e);
            fail(t('No se pudo pegar: {0}', e.message), 'error');
        } finally {
            pasting = false;
        }
    }

    // ── Ajustes ─────────────────────────────────────────────────────────
    const byId = (id) => document.getElementById(id);

    async function loadSettings() {
        const keys = Object.keys(config).concat(['timeline_' + thisAppIdentifier, 'images_' + thisAppIdentifier]);
        try {
            const saved = JSON.parse(await hostCall(`loadAllConfig(${JSON.stringify(keys)})`));
            Object.keys(config).forEach((key) => { config[key] = saved[key]; });
            userWantsTimeline = saved[keys[keys.length - 2]] === true;
            userWantsImages = saved[keys[keys.length - 1]] === true;
        } catch (e) {
            console.error('[DowP] No se pudieron leer los ajustes:', e);
        }
        showSettings();
    }

    function saveSetting(key, value) {
        if (key in config) config[key] = value;
        csInterface.evalScript(`saveConfig(${JSON.stringify(key)}, ${JSON.stringify(value)})`, (result) => {
            if (result !== 'success') showMessage(t('No se pudieron guardar los ajustes.'), 'error', true, 5000);
        });
    }

    function showVersions() {
        const old = appVersion && appVersion !== CURRENT_EXTENSION_VERSION;
        byId('versions').textContent = old
            ? t("El panel es de otra versión ({0}) que DowP ({1}). Reinstálalo en DowP, en Ajustes > Integraciones.", CURRENT_EXTENSION_VERSION, appVersion)
            : t('Versión del panel: {0}', CURRENT_EXTENSION_VERSION);
        byId('versions').className = old ? 'warning' : '';
    }

    function showPath(id, path) {
        byId(id).textContent = path;
        byId(id).title = path;
    }

    function showSettings() {
        byId('paste-project').checked = !config.pasteFolder;
        byId('paste-fixed').checked = Boolean(config.pasteFolder);
        showPath('paste-folder', config.pasteFolder || t('En la carpeta «{0}»', t('Pegados')));
        byId('paste-timeline').checked = config.pasteTimeline !== false;
        byId('bin-name').value = config.binName || 'DowP Imports';
        byId('auto-link').checked = config.autoLink === true;
        showPath('dowp-path', knownDowpPath || t('No se ha encontrado DowP'));
        showVersions();
    }

    function toggleSettings(open) {
        if (open) showSettings();
        byId('settings-view').hidden = !open;
        byId('main-view').hidden = open;
    }

    async function choosePasteFolder() {
        const folder = await hostCall(`chooseFolder(${JSON.stringify(t('Dónde guardar las imágenes pegadas'))})`);
        if (folder && folder.indexOf('EvalScript') !== 0) saveSetting('pasteFolder', folder);
        showSettings();
    }

    function setUpPanel() {
        Array.prototype.forEach.call(document.querySelectorAll('[data-icon]'), (el) => setIcon(el, el.dataset.icon));
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) {
            const text = walker.currentNode.nodeValue.trim();
            if (text && walker.currentNode.parentNode.tagName !== 'SCRIPT') walker.currentNode.nodeValue = t(text);
        }
        Array.prototype.forEach.call(document.querySelectorAll('[title]'), (el) => {
            el.title = DowPPlatform.isMac() ? t(el.title).replace('Ctrl+V', 'Cmd+V') : t(el.title);
        });
        [btnPaste, btnSendToDowp, btnLink].forEach((button) => button.insertAdjacentHTML('beforeend', `<span class="mark">${DowPIcons.check_circle}</span>`));
        updateStatusIndicator();

        byId('btn-back').onclick = () => toggleSettings(false);
        byId('btn-paste').onclick = pasteClipboard;
        byId('paste-project').onchange = () => { saveSetting('pasteFolder', ''); showSettings(); };
        byId('paste-fixed').onchange = choosePasteFolder;
        byId('btn-paste-folder').onclick = choosePasteFolder;
        byId('paste-timeline').onchange = (e) => saveSetting('pasteTimeline', e.target.checked);
        byId('auto-link').onchange = (e) => saveSetting('autoLink', e.target.checked);
        byId('bin-name').onchange = (e) => { saveSetting('binName', e.target.value.trim()); showSettings(); };
        byId('btn-browse').onclick = () => { toggleSettings(false); setDowPPath(); };
        byId('btn-find').onclick = async () => {
            const path = await autoDetectDowP();
            if (path) await storage.setDowpPath(path);
            showSettings();
            if (!path) showPath('dowp-path', t('No está en las carpetas habituales'));
        };

        // El editor se queda con Ctrl+V salvo que el panel lo pida: 86 es la V en Windows y 9 en macOS.
        try {
            csInterface.registerKeyEventsInterest(JSON.stringify(DowPPlatform.isMac()
                ? [{ keyCode: 9, metaKey: true }] : [{ keyCode: 86, ctrlKey: true }]));
        } catch (e) { }
        document.addEventListener('keydown', (e) => {
            const field = e.target.tagName === 'INPUT' && e.target.type === 'text';
            if (e.key === 'Escape' && !byId('settings-view').hidden) toggleSettings(false);
            if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && String(e.key).toLowerCase() === 'v' && !field) {
                e.preventDefault();
                pasteClipboard();
            }
        });
    }

    // Autodeteccion de DowP. Se prueba primero desde la capa CEP porque ahi
    // se puede comprobar la existencia de un bundle .app (un directorio),
    // cosa que File.exists de ExtendScript nunca resuelve en macOS.
    function autoDetectDowP() {
        return new Promise((resolve) => {
            const candidates = DowPPlatform.defaultCandidates();
            for (let i = 0; i < candidates.length; i++) {
                if (DowPPlatform.pathExists(candidates[i])) {
                    resolve(candidates[i]);
                    return;
                }
            }

            // Sin Node no hay variables de entorno, asi que la lista puede
            // venir vacia: ahi ExtendScript si sabe resolver Folder.userData.
            csInterface.evalScript('findDowPExecutable()', (detected) => {
                if (detected && detected !== 'not_found' && detected.indexOf('error') !== 0) {
                    resolve(DowPPlatform.normalizeTarget(detected));
                } else {
                    resolve(null);
                }
            });
        });
    }

    // Con DowP cerrado solo se pregunta si ya contesta; conectar de verdad, cuando conteste.
    let lookingForDowP = false;
    function lookForDowP() {
        if (lookingForDowP || connectionState.isLaunching || connectionState.isConnecting) return;
        lookingForDowP = true;
        fetch(serverUrl + '/api/vegas/status', { mode: 'no-cors', cache: 'no-store' })
            .then(() => { if (!socket || !socket.connected) connectToServer(true); }, () => { })
            .then(() => setTimeout(() => { lookingForDowP = false; }, 2500));
    }

    async function initializeApp() {
        isUpdateNoticeActive = false;
        csInterface.evalScript('getHostAppName()', async (result) => {
            if (result && result !== "unknown") {
                thisAppName = result.replace("Adobe ", "");
                thisAppIdentifier = thisAppName.toLowerCase().replace(" pro", "").replace(" ", "");
            }

            // Diagnostico de arranque: deja constancia de que mecanismo de
            // lanzamiento hay disponible (critico al depurar en macOS).
            applyHostUiMode();
            makePhotoshopPersistent();
            await loadSettings();

            const launcher = DowPPlatform.hasNode()
                ? 'node'
                : ((window.cep && window.cep.process) ? 'cep.process' : 'extendscript');
            console.log(`[DowP] SO: ${navigator.platform} | host: ${thisAppIdentifier} | lanzador: ${launcher}`);

            checkActiveTimeline();
            setupEventListeners();

            let dowpPath = await storage.getDowpPath();

            if (!dowpPath) {
                const detectedPath = await autoDetectDowP();
                if (detectedPath) {
                    dowpPath = detectedPath;
                    const saved = await storage.setDowpPath(dowpPath);
                    if (saved) {
                        showMessage(t("DowP encontrado"), 'success', true, 3000);
                        setState('disconnected');
                        setLinkButtonState('disconnected');
                        connectToServer();
                    }
                } else {
                    // Sin ruta solo falta "Iniciar". Si DowP ya esta abierto, al
                    // conectar nos manda su ruta (evento dowp_path) y se habilita.
                    setState('unconfigured');
                    setLinkButtonState('disconnected');
                    connectToServer();
                }
            } else {
                setState('disconnected');
                setLinkButtonState('disconnected');
                connectToServer();
            }

            setTimelineActiveState(Boolean(lastTimelineState), { strong: Boolean(addToTimelineCheckbox.checked) });

            // ✅ CRÍTICO: Intervalo de mantenimiento MÁS CONSERVADOR
            setInterval(() => {
                if (!socket || !socket.connected) {
                    if (!connectionState.isLaunching) {
                        setState('dowp-closed');
                        setLinkButtonState('disconnected');
                    }
                    lookForDowP();
                } else {
                    socket.emit('get_active_target');

                    if (connectionState.attemptCount > 0) {
                        connectionState.attemptCount = 0;
                    }
                }

                followHostTheme();
                if (!checkingTimeline) {
                    checkActiveTimeline();
                }
            }, 1000);
        });
    }

    btnLink.onclick = () => (socket && socket.connected ? linkToThisApp : launchDowP)();
    btnLink.oncontextmenu = (event) => { event.preventDefault(); showDowP(); };
    btnSettings.onclick = () => toggleSettings(true);
    btnSendToDowp.onclick = sendSelectionToDowP;
    followHostTheme();
    csInterface.addEventListener('com.adobe.csxs.events.ThemeColorChanged', followHostTheme);
    setUpPanel();
    initializeApp();
};

// Agregar después de initializeApp() al final del archivo, TEMPORALMENTE
window.debugSelection = function () {
    csInterface.evalScript('debugProjectSelection()', (result) => {
        console.log("=== DIAGNÓSTICO COMPLETO ===");
        console.log(result);
        alert("Revisa la consola del navegador (F12)");
    });
};