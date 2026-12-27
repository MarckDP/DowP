// Aplica presets de Premiere desde DowP Quick. Arranca con Premiere y no hace falta abrirlo.
// DowP manda un proyecto temporal con un clip por cada clip elegido, que ya lleva los efectos del preset con sus
// curvas (ver core/quick_launcher/presets.py). Aqui se importa, se pasan los efectos y se borra.
const ppro = require("premierepro");
const { entrypoints } = require("uxp");

const FIXED = ["AE.ADBE Opacity", "AE.ADBE Motion", "AE.ADBE Graphic Group"];  // siempre estan, y van primero
let busy = false;

class Problem extends Error {}  // su mensaje es el codigo que entiende DowP Quick

async function current() {
    const project = await ppro.Project.getActiveProject();
    const sequence = project && await project.getActiveSequence();
    if (!sequence) throw new Problem("sequence");
    return { project, sequence };
}

async function selectedClips(sequence) {
    const selection = await sequence.getSelection();
    const found = [];
    for (const item of (selection ? await selection.getTrackItems() : [])) {
        try {
            const chain = await item.getComponentChain();
            if (!(await components(chain)).some(({ name }) => FIXED.includes(name))) continue;  // es audio
            const from = (await item.getInPoint()).ticks, to = (await item.getOutPoint()).ticks;
            found.push({ chain, span: [String(from), String(to)] });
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

const newSequence = async (project, known) => (await project.getSequences()).find((s) => !known.has(String(s.guid)));

async function newItem(folder, known) {
    return (await folder.getItems()).find((item) => !known.has(item.getId()));
}

// Los efectos de cada clip del proyecto temporal. Se borra antes de aplicar nada, asi un solo Ctrl+Z quita el preset.
// Con importFiles y no con importSequences: esa abre un Premiere sin ventana por archivo, que no se cierra, y no espera a acabar.
async function bring(project, sequence, ask) {
    const root = await project.getRootItem();
    const items = new Set((await root.getItems()).map((item) => item.getId()));
    const known = new Set((await project.getSequences()).map((s) => String(s.guid)));
    change(project, "DowP", (action) => action.addAction(root.createBinAction("DowP", true)));
    const bin = await newItem(root, items);
    if (!bin) throw new Problem("import");
    let carrier = null;
    const brought = [];
    try {
        await project.importFiles([ask.path], true, bin, false);
        for (let i = 0; i < 20 && !(carrier = await newSequence(project, known)); i++) await new Promise((next) => setTimeout(next, 50));
        if (!carrier) return [];
        const track = await carrier.getVideoTrack(0);
        for (const clip of await track.getTrackItems(1, false)) brought.push(await components(await clip.getComponentChain()));
    } finally {
        if (carrier) await project.deleteSequence(carrier);
        change(project, "DowP", (action) => action.addAction(root.createRemoveItemAction(bin)));
        const now = await project.getActiveSequence();
        if (!now || String(now.guid) !== String(sequence.guid)) await project.setActiveSequence(sequence);
    }
    return brought;
}

async function apply(ask) {
    const { project, sequence } = await current();
    const clips = await selectedClips(sequence);
    if (!clips.length) throw new Problem("selection");
    if (JSON.stringify(clips.map((clip) => clip.span)) !== JSON.stringify(ask.targets)) throw new Problem("changed");
    const brought = await bring(project, sequence, ask);
    if (brought.length !== clips.length) throw new Problem("import");
    const plans = [], missing = new Set(await unknown(ask.names));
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
            const free = own.findIndex(({ name }) => !FIXED.includes(name)), first = free < 0 ? own.length : free;
            for (const { name, component } of arrived) {
                const at = FIXED.includes(name) ? own.findIndex((mine) => mine.name === name) : -1;
                if (at >= 0) action.addAction(chain.createRemoveComponentAction(own[at].component));
                // Como Premiere: cada efecto nuevo entra justo detras de los fijos, y empuja a los demas.
                action.addAction(chain.createInsertComponentAction(component, at >= 0 ? at : first));
            }
        }
    });
    if (!done) throw new Problem("apply");
    return { done: clips.length, of: clips.length, missing: [...missing] };
}

async function answer(ask) {
    if (ask.do === "targets") {
        const clips = await selectedClips((await current()).sequence);
        if (!clips.length) throw new Problem("selection");
        return { targets: clips.map((clip) => clip.span) };
    }
    if (ask.do !== "preset") throw new Problem("panel");
    if (busy) throw new Problem("busy");
    busy = true;
    try { return await apply(ask); } finally { busy = false; }
}

function show(on) {
    const state = document.getElementById("state");
    if (state) state.textContent = on ? "●" : "○";
}

const socket = io("http://localhost:7788", { transports: ["websocket"], reconnection: true, reconnectionDelay: 1000, reconnectionDelayMax: 3000 });
socket.on("connect", () => { socket.emit("register_presets", { host: require("uxp").host.version }); show(true); });
socket.on("disconnect", () => show(false));
socket.on("presets", async (ask) => {
    let result;
    try {
        result = await answer(ask);
    } catch (e) {
        result = e instanceof Problem ? { error: e.message } : { error: "apply", detail: String((e && e.stack) || e) };
    }
    socket.emit("effects_answer", { ...result, number: ask.number });
});

entrypoints.setup({ panels: { dowpPresets: { show() { show(socket.connected); } } } });
