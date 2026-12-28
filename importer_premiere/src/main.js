// Aplica presets y curvas en Premiere desde DowP Quick. Arranca con Premiere y no hace falta abrirlo.
// DowP manda un proyecto temporal con un clip por cada clip elegido, que ya lleva los efectos del preset con sus
// curvas (ver core/quick_launcher/presets.py). Aqui se importa, se pasan los efectos y se borra.
const ppro = require("premierepro");
const { entrypoints } = require("uxp");

const FIXED = ["AE.ADBE Opacity", "AE.ADBE Motion", "AE.ADBE Graphic Group"];  // siempre estan, y van primero
const LEVEL = /^Internal (Channel )?Volume /;  // las dos de cada clip de audio; detras va como suena: "Stereo", "Mono"...
const isFixed = (name) => FIXED.includes(name) || LEVEL.test(name);
let busy = false;
let steps = [], began = 0;  // para el registro: que se hizo y cuando

const step = (text) => steps.push(`${Date.now() - began} ms ${text}`);

class Problem extends Error {}  // su mensaje es el codigo que entiende DowP Quick

async function current() {
    const project = await ppro.Project.getActiveProject();
    const sequence = project && await project.getActiveSequence();
    if (!sequence) throw new Problem("sequence");
    return { project, sequence };
}

// Los de video o, con sound, los de audio.
async function selectedClips(sequence, sound = false) {
    const selection = await sequence.getSelection();
    const found = [];
    for (const item of (selection ? await selection.getTrackItems() : [])) {
        try {
            const chain = await item.getComponentChain();
            const own = (await components(chain)).map(({ name }) => name), level = own.find((name) => LEVEL.test(name));
            if (sound ? !level : !own.some((name) => FIXED.includes(name))) continue;  // es del otro tipo
            const from = (await item.getInPoint()).ticks, to = (await item.getOutPoint()).ticks;
            found.push({ chain, span: [String(from), String(to), ...(sound ? [level.replace(LEVEL, "")] : [])] });
        } catch (e) { /* una transicion o un hueco */ }
    }
    return found;
}

async function components(chain) {
    const list = [];
    for (let i = 0; i < chain.getComponentCount(); i++) {
        const component = chain.getComponentAtIndex(i);
        list.push({ component, name: await component.getMatchName() });
    }
    return list;
}

function change(project, name, fill) {
    let done = false;
    project.lockedAccess(() => { done = project.executeTransaction(fill, name); });
    return done;
}

// Los que este Premiere no tiene. Al importarlos no falla: deja en su sitio un efecto muerto con ese nombre.
async function unknown(names) {
    const missing = [];
    for (const name of new Set(names)) {
        if (FIXED.includes(name)) continue;
        try { if (!await ppro.VideoFilterFactory.createComponent(name)) missing.push(name); } catch (e) { missing.push(name); }
    }
    return missing;
}

// name: cual, si puede traer varias.
const newSequence = async (project, known, name) => (await project.getSequences()).find((s) => name ? String(s.guid) === name : !known.has(String(s.guid)));

async function newItem(folder, known) {
    return (await folder.getItems()).find((item) => !known.has(item.getId()));
}

// Importa el proyecto temporal, mira su secuencia con look() y lo borra. Se borra antes de aplicar nada, asi un solo Ctrl+Z lo quita.
// Con importFiles y no con importSequences: esa abre un Premiere sin ventana por archivo, que no se cierra, y no espera a acabar.
// Lo que se trae para copiarlo se quita deshaciendolo: borrarlo dejaba cinco pasos en el historial, y al deshacer volvian carpetas vacias.
// Deshacer solo sabe el otro panel, DowP Importer; se le pide a traves de DowP. null si no esta.
const asked = {};
let asks = 0;
function history(what) {
    return new Promise((done) => {
        const id = ++asks;
        asked[id] = done;
        socket.emit("history", { ...what, id });
        setTimeout(() => answered({ id }), 800);
    });
}
function answered(data) {
    const done = data && asked[data.id];
    if (!done) return;
    delete asked[data.id];
    done(typeof data.index === "number" ? data : null);
}

async function undone(from) {
    const top = from && await history({ do: "mark" });
    if (!top || top.index <= from.index) return false;
    // Con top, si llega tarde o alguien hizo algo entre medias, no se deshace nada.
    const now = await history({ do: "back", to: from.index, top: top.index });
    return !!now && now.index === from.index;
}

async function visit(project, sequence, ask, look) {
    const root = await project.getRootItem();
    const items = new Set((await root.getItems()).map((item) => item.getId()));
    const known = new Set((await project.getSequences()).map((s) => String(s.guid)));
    const from = await history({ do: "mark" });
    change(project, "DowP", (action) => action.addAction(root.createBinAction("DowP", true)));
    const bin = await newItem(root, items);
    if (!bin) throw new Problem("import");
    let carrier = null;
    try {
        step("importar");
        step("importado: " + await project.importFiles([ask.path], true, bin, false));
        for (let i = 0; i < 20 && !(carrier = await newSequence(project, known, ask.carrier)); i++) await new Promise((next) => setTimeout(next, 50));
        step(carrier ? "secuencia" : "no aparece la secuencia");
        if (!carrier) throw new Problem("import");
        await look(carrier);
    } finally {
        step("deshecho: " + await undone(from));
        // Si se deshizo, ya no queda nada de esto.
        for (const one of await project.getSequences()) if (!known.has(String(one.guid))) await project.deleteSequence(one);  // tambien las anidadas
        const left = await newItem(root, items);
        if (left) change(project, "DowP", (action) => action.addAction(root.createRemoveItemAction(left)));
        const now = await project.getActiveSequence();
        if (!now || String(now.guid) !== String(sequence.guid)) await project.setActiveSequence(sequence);
    }
}

// Los efectos de cada clip del proyecto temporal.
async function bring(project, sequence, ask) {
    const brought = [];
    await visit(project, sequence, ask, async (carrier) => {
        const track = await (ask.sound ? carrier.getAudioTrack(0) : carrier.getVideoTrack(0));
        for (const clip of await track.getTrackItems(1, false)) brought.push(await components(await clip.getComponentChain()));
        step("efectos: " + JSON.stringify(brought.map((list) => list.map(({ name }) => name))));
    });
    return brought;
}

async function apply(ask) {
    steps = [];
    began = Date.now();
    const { project, sequence } = await current();
    const clips = await selectedClips(sequence, !!ask.sound);
    if (!clips.length) throw new Problem("selection");
    if (JSON.stringify(clips.map((clip) => clip.span)) !== JSON.stringify(ask.targets)) throw new Problem("changed");
    const brought = await bring(project, sequence, ask);
    if (brought.length !== clips.length) throw new Problem("import");
    const plans = [], missing = new Set(ask.sound ? [] : await unknown(ask.names));
    for (let i = 0; i < clips.length; i++) {
        const own = await components(clips[i].chain), wanted = ask.names.filter((name) => !missing.has(name));
        const arrived = brought[i].filter(({ name }) => {
            const at = wanted.indexOf(name);
            if (at >= 0) wanted.splice(at, 1);
            return at >= 0;
        });
        wanted.forEach((name) => missing.add(name));
        plans.push({ chain: clips[i].chain, own, arrived });
    }
    if (!plans.some((plan) => plan.arrived.length)) return { error: "missing", missing: [...missing] };
    const done = change(project, ask.title, (action) => {
        for (const { chain, own, arrived } of plans) {
            const free = own.findIndex(({ name }) => !isFixed(name)), first = free < 0 ? own.length : free;
            for (const { name, component } of arrived) {
                if (ask.sound) { action.addAction(chain.createAppendComponentAction(component)); continue; }  // Premiere los pone al final
                const at = isFixed(name) ? own.findIndex((mine) => mine.name === name) : -1;
                if (at >= 0) action.addAction(chain.createRemoveComponentAction(own[at].component));
                // Como Premiere: cada efecto nuevo entra justo detras de los fijos, y empuja a los demas.
                action.addAction(chain.createInsertComponentAction(component, at >= 0 ? at : first));
            }
        }
    });
    step("aplicado: " + done);
    if (!done) throw new Problem("apply");
    return { done: clips.length, of: clips.length, missing: [...missing] };
}

// --- curvas (ver core/quick_launcher/curves.py) ---

// El clip de esa pista en ese momento. Estan en orden: se busca partiendo por la mitad, que puede haber miles.
async function clipAt(track, ticks) {
    const items = await track.getTrackItems(1, false);
    let low = 0, high = items.length - 1;
    while (low <= high) {
        const middle = (low + high) >> 1, item = items[middle];
        if (BigInt((await item.getStartTime()).ticks) > ticks) high = middle - 1;
        else if (BigInt((await item.getEndTime()).ticks) <= ticks) low = middle + 1;
        else return item;
    }
    return null;
}

const plainValue = (found) => {
    const value = found && found.value !== undefined ? found.value : found;
    if (typeof value === "number") return value;
    if (Array.isArray(value) && value.length === 2) return [Number(value[0]), Number(value[1])];
    return value && typeof value.x === "number" && typeof value.y === "number" ? [value.x, value.y] : null;
};

// Las propiedades que estan entre dos fotogramas clave bajo el cabezal: de los clips seleccionados y, si no hay
// ninguno ahi, del clip de mas arriba que tenga alguna, y si no de los de audio.
async function curves() {
    const { sequence } = await current();
    const now = BigInt((await sequence.getPlayerPosition()).ticks);
    const under = [];
    const look = async (track, n, sound) => {
        const item = await clipAt(track, now);
        if (item) under.push({ item, track: n, sound, selected: await item.getIsSelected() });
    };
    for (let n = await sequence.getVideoTrackCount() - 1; n >= 0; n--) await look(await sequence.getVideoTrack(n), n, false);
    for (let n = 0; n < await sequence.getAudioTrackCount(); n++) await look(await sequence.getAudioTrack(n), n, true);
    const chosen = under.filter((one) => one.selected), rows = [], places = [];
    for (const { item, track, sound } of chosen.length ? chosen : under) {
        const time = await clock(item, now);
        if (!time) continue;
        // Las mascaras van dentro de los efectos y aqui no se ven: DowP las lee de la secuencia exportada, y solo le falta saber donde mirar.
        places.push({ track, sound, start: String((await item.getStartTime()).ticks), at: String(time.from), speed: time.speed, back: time.back });
        if (chosen.length || !rows.length) rows.push(...(await animated(item, track, time)).map((row) => ({ ...row, sound })));
    }
    const frame = await sequence.getFrameSize();
    return { rows, places, chosen: chosen.length > 0, clips: under.length, size: [frame.width, frame.height], frame: String(await sequence.getTimebase()), sequence: String(sequence.guid) };
}

// Los valores en dos fotogramas clave. null: no se puede curvar. De un color, Premiere no deja leerlos (lanza un error): [].
async function valuesAt(param, keys) {
    try {
        const values = [];
        for (const key of keys) values.push(plainValue(await param.getValueAtTime(key)));
        return values.includes(null) ? null : values;
    } catch (e) {
        try {
            let start = await param.getStartValue();
            for (let i = 0; i < 3 && start && start.red === undefined; i++) start = start.value;
            return start && typeof start.red === "number" ? [] : null;
        } catch (other) { return null; }
    }
}

async function mediaLength(item) {
    try {
        const media = await ppro.ClipProjectItem.cast(await item.getProjectItem()).getMedia();
        return BigInt((await media.duration).ticks);
    } catch (e) { return null; }
}

// Por donde va el medio del clip cuando el cabezal esta en now, a que velocidad y si va en reversa. null si no se puede saber.
async function clock(item, now) {
    const speed = await item.getSpeed();
    if (!(speed > 0)) return null;
    // Los fotogramas clave van en el tiempo del medio, y la entrada del clip viene ya dividida por su velocidad.
    const inside = BigInt((await item.getInPoint()).ticks) + now - BigInt((await item.getStartTime()).ticks);
    let from = speed === 1 ? inside : BigInt(Math.round(Number(inside) * speed));
    // En reversa se cuenta desde el final del medio, y se ven del ultimo al primero.
    const back = !!await item.isSpeedReversed();
    if (back) {
        const length = await mediaLength(item);
        if (length === null) return null;
        from = length - from;
    }
    return { from, speed, back };
}

async function animated(item, track, { from, speed, back }) {
    const start = (await item.getStartTime()).ticks, rows = [], times = {};
    for (const { component, name } of await components(await item.getComponentChain())) {
        const nth = times[name] = (times[name] === undefined ? -1 : times[name]) + 1;
        for (let i = 0; i < component.getParamCount(); i++) {
            let param, keys;
            try {
                param = component.getParam(i);
                if (!param || !param.isTimeVarying()) continue;
                keys = param.getKeyframeListAsTickTimes();
            } catch (e) { continue; }  // que una propiedad rara no se lleve a las demas
            const at = keys.findIndex((key, n) => n + 1 < keys.length && BigInt(key.ticks) <= from && BigInt(keys[n + 1].ticks) > from);
            if (at < 0) continue;
            const values = await valuesAt(param, [keys[at], keys[at + 1]]);
            if (!values) continue;  // un menu, un texto...
            if (back) values.reverse();
            rows.push({
                track, start: String(start), match: name, nth, param: i, from: String(keys[at].ticks), to: String(keys[at + 1].ticks), keys: keys.map((key) => String(key.ticks)),
                values, speed, back, color: !values.length, label: param.displayName, effect: await component.getDisplayName(),
            });
        }
    }
    return rows;
}

// ask.path: la secuencia exportada, con la curva ya puesta y solo con los clips que cambian.
async function curve(ask) {
    steps = [];
    began = Date.now();
    const { project, sequence } = await current();
    if (String(sequence.guid) !== ask.sequence) throw new Problem("changed");
    const wanted = {};
    for (const row of ask.rows) (wanted[`${row.track}|${row.start}|${row.sound ? 1 : ""}`] = wanted[`${row.track}|${row.start}|${row.sound ? 1 : ""}`] || {})[`${row.match}|${row.nth}`] = row;
    const nthOf = (list, match, nth) => list.filter(({ name }) => name === match)[nth];
    const plans = [];
    await visit(project, sequence, ask, async (carrier) => {
        for (const [place, parts] of Object.entries(wanted)) {
            const [track, start, sound] = place.split("|");
            const clips = [];
            for (const one of [sequence, carrier]) {
                const item = await clipAt(await (sound ? one.getAudioTrack(Number(track)) : one.getVideoTrack(Number(track))), BigInt(start));
                if (!item || String((await item.getStartTime()).ticks) !== start) throw new Problem("changed");
                clips.push(await item.getComponentChain());
            }
            const own = await components(clips[0]), brought = await components(clips[1]);
            for (const { match, nth } of Object.values(parts)) {
                const mine = nthOf(own, match, nth), theirs = nthOf(brought, match, nth);
                if (!mine || !theirs || mine.component.getParamCount() !== theirs.component.getParamCount()) throw new Problem("changed");
                plans.push({ chain: clips[0], at: own.indexOf(mine), old: mine.component, fresh: theirs.component });
            }
        }
    });
    const done = change(project, ask.title, (action) => {
        for (const { chain, at, old, fresh } of plans) {
            action.addAction(chain.createRemoveComponentAction(old));
            action.addAction(chain.createInsertComponentAction(fresh, at));
        }
    });
    step("aplicado: " + done);
    if (!done) throw new Problem("apply");
    return { done: ask.rows.length, of: ask.rows.length };
}

async function answer(ask) {
    if (ask.do === "targets") {
        const { sequence } = await current(), spans = async (sound) => (await selectedClips(sequence, sound)).map((clip) => clip.span);
        const targets = await spans(false), sound = await spans(true);
        if (!targets.length && !sound.length) throw new Problem("selection");
        return { targets, sound };
    }
    if (ask.do === "curves") return await curves();
    if (!["preset", "curve"].includes(ask.do)) throw new Problem("panel");
    if (busy) throw new Problem("busy");
    busy = true;
    try { return await (ask.do === "curve" ? curve(ask) : apply(ask)); } finally { busy = false; }
}

function show(on) {
    const state = document.getElementById("state");
    if (state) state.textContent = on ? "●" : "○";
}

const socket = io("http://localhost:7788", { transports: ["websocket"], reconnection: true, reconnectionDelay: 1000, reconnectionDelayMax: 3000 });
socket.on("connect", () => { socket.emit("register_presets", { host: require("uxp").host.version, panel: "1.2.0" }); show(true); });
socket.on("disconnect", () => show(false));
socket.on("history", answered);
socket.on("presets", async (ask) => {
    let result;
    try {
        result = await answer(ask);
    } catch (e) {
        result = e instanceof Problem ? { error: e.message } : { error: "apply", detail: String((e && e.stack) || e) };
    }
    socket.emit("effects_answer", { ...result, ...(["preset", "curve"].includes(ask.do) ? { steps } : {}), number: ask.number });
});

entrypoints.setup({ panels: { dowpPresets: { show() { show(socket.connected); } } } });
