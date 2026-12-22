// SPDX-License-Identifier: AGPL-3.0-only
// meshStep — public API.
import { buildBrep } from "./brep/build.js";
import { mergeShortEdges } from "./brep/defeature.js";
import { tessellate } from "./mesh/tessellate.js";
import { MeshPool, defaultThreads } from "./mesh/pool.js";
import { remesh } from "./mesh/remesh.js";
import { orientConsistent } from "./mesh/orient.js";
import { makeSurface } from "./geom/surfaces.js";
import { meshDefects } from "./mesh/diag.js";
import { extractColors } from "./step/styles.js";
import { extractStructure } from "./step/structure.js";
import { collectMeasureGeometry } from "./brep/measure-geometry.js";
import { collectFaceInfo } from "./mesh/face-info.js";
import { computeSurfaceAttributes } from "./mesh/attributes.js";
/** Move each part's vertices into its assembly world placement(s). Each vertex belongs to one solid
 * (bodies are welded independently), so the first instance transforms in place; a part used N times
 * in the assembly appends N-1 transformed copies of its vertices and triangles (each copy is its own
 * welded component, so watertightness is preserved per instance). Rigid transforms keep winding.
 * Also emits the per-occurrence identity (`instances` + `instanceOfTri`) so consumers can address a
 * single placed copy — the placement itself is baked into the vertices and is otherwise gone. */
function applyAssemblyPlacement(mesh, faceOfTri, solidOfTri, xf, attrs = {}) {
    // Instance table covers every solid with triangles (identity-placed ones included), in
    // first-appearance order; instance k of a multi-placed solid sits at firstInst(sid) + k.
    const instances = [];
    const firstInst = new Map();
    for (let t = 0; t < solidOfTri.length; t++) {
        const sid = solidOfTri[t];
        if (firstInst.has(sid))
            continue;
        firstInst.set(sid, instances.length);
        const frames = xf.get(sid);
        if (!frames || frames.length === 0)
            instances.push({ solidId: sid, instance: 0, frame: null });
        else
            for (let k = 0; k < frames.length; k++)
                instances.push({ solidId: sid, instance: k, frame: frames[k] });
    }
    const baseInstOfTri = new Uint32Array(solidOfTri.length);
    for (let t = 0; t < solidOfTri.length; t++)
        baseInstOfTri[t] = firstInst.get(solidOfTri[t]);
    const N = attrs.normals, UV = attrs.uv;
    const unchanged = { mesh, faceOfTri, solidOfTri, instances, instanceOfTri: baseInstOfTri, normals: N, uv: UV };
    if (xf.size === 0)
        return unchanged;
    const P = mesh.positions, I = mesh.indices;
    const nV = P.length / 3;
    const vSolid = new Int32Array(nV).fill(-1);
    for (let t = 0; t < solidOfTri.length; t++)
        for (let e = 0; e < 3; e++)
            vSolid[I[t * 3 + e]] = solidOfTri[t];
    const app = (f, out, o, x, y, z) => {
        out[o] = f.o[0] + f.x[0] * x + f.y[0] * y + f.z[0] * z;
        out[o + 1] = f.o[1] + f.x[1] * x + f.y[1] * y + f.z[1] * z;
        out[o + 2] = f.o[2] + f.x[2] * x + f.y[2] * y + f.z[2] * z;
    };
    // Rotation-only transform for direction vectors (frames are rigid, so normals just rotate).
    const rotD = (f, out, o, x, y, z) => {
        out[o] = f.x[0] * x + f.y[0] * y + f.z[0] * z;
        out[o + 1] = f.x[1] * x + f.y[1] * y + f.z[1] * z;
        out[o + 2] = f.x[2] * x + f.y[2] * y + f.z[2] * z;
    };
    // Extra instances first (they read the still-untransformed local coordinates), then instance 0.
    // Each further placement of a solid appends a copy of the solid's vertices (ascending) and of
    // its triangles (ascending), in the order of `xf` and of its frames. The solids' vertex and
    // triangle lists are gathered once, so the cost is the size of the copies, not (number of
    // placements) x (size of the whole mesh).
    const nT = solidOfTri.length;
    const multi = new Map(); // solid id -> index among the solids with further placements
    for (const [sid, frames] of xf)
        if (frames.length > 1 && firstInst.has(sid))
            multi.set(sid, multi.size);
    let extraVerts = 0, extraTris = 0;
    const vStart = new Int32Array(multi.size + 1), tStart = new Int32Array(multi.size + 1);
    const vList = new Int32Array(nV), tList = new Int32Array(nT);
    const rank = new Int32Array(nV); // position of a vertex among its solid's vertices
    if (multi.size > 0) {
        const vIdx = new Int32Array(nV).fill(-1), tIdx = new Int32Array(nT).fill(-1);
        for (let v = 0; v < nV; v++) {
            const m = multi.get(vSolid[v]);
            if (m !== undefined) {
                vIdx[v] = m;
                vStart[m + 1]++;
            }
        }
        for (let t = 0; t < nT; t++) {
            const m = multi.get(solidOfTri[t]);
            if (m !== undefined) {
                tIdx[t] = m;
                tStart[m + 1]++;
            }
        }
        for (let m = 0; m < multi.size; m++) {
            vStart[m + 1] += vStart[m];
            tStart[m + 1] += tStart[m];
        }
        const vFill = vStart.slice(0, multi.size), tFill = tStart.slice(0, multi.size);
        for (let v = 0; v < nV; v++) {
            const m = vIdx[v];
            if (m >= 0) {
                rank[v] = vFill[m] - vStart[m];
                vList[vFill[m]++] = v;
            }
        }
        for (let t = 0; t < nT; t++) {
            const m = tIdx[t];
            if (m >= 0)
                tList[tFill[m]++] = t;
        }
        for (const [sid, m] of multi) {
            const copies = xf.get(sid).length - 1;
            extraVerts += copies * (vStart[m + 1] - vStart[m]);
            extraTris += copies * (tStart[m + 1] - tStart[m]);
        }
    }
    /** Instance 0 of every placed solid: transformed in place. */
    const placeFirst = () => {
        for (let v = 0; v < nV; v++) {
            const f = xf.get(vSolid[v])?.[0];
            if (!f)
                continue;
            app(f, P, v * 3, P[v * 3], P[v * 3 + 1], P[v * 3 + 2]);
            if (N)
                rotD(f, N, v * 3, N[v * 3], N[v * 3 + 1], N[v * 3 + 2]);
        }
    };
    if (extraVerts === 0) {
        placeFirst();
        return unchanged;
    }
    const positions = new Float64Array(P.length + extraVerts * 3);
    const indices = new Uint32Array(I.length + extraTris * 3);
    const fo = new Uint32Array(nT + extraTris);
    const so = new Uint32Array(nT + extraTris);
    const io = new Uint32Array(nT + extraTris);
    const normals = N ? new Float32Array(N.length + extraVerts * 3) : undefined;
    const uv = UV ? new Float32Array(UV.length + extraTris * 6) : undefined;
    let vo = nV, to = nT;
    for (const [sid, frames] of xf) {
        const m = multi.get(sid);
        if (m === undefined)
            continue;
        const base = firstInst.get(sid);
        const v0 = vStart[m], v1 = vStart[m + 1], t0 = tStart[m], t1 = tStart[m + 1];
        for (let k = 1; k < frames.length; k++) {
            const f = frames[k];
            const first = vo; // index of this copy's first vertex
            for (let q = v0; q < v1; q++, vo++) {
                const v = vList[q];
                app(f, positions, vo * 3, P[v * 3], P[v * 3 + 1], P[v * 3 + 2]);
                if (N)
                    rotD(f, normals, vo * 3, N[v * 3], N[v * 3 + 1], N[v * 3 + 2]);
            }
            for (let q = t0; q < t1; q++, to++) {
                const t = tList[q];
                for (let e = 0; e < 3; e++) {
                    const v = I[t * 3 + e];
                    // (a corner on another solid's vertex has no copy here; it read as index 0 before, too)
                    indices[to * 3 + e] = vSolid[v] === sid ? first + rank[v] : 0;
                }
                fo[to] = faceOfTri[t];
                so[to] = sid;
                io[to] = base + k;
                if (UV)
                    for (let e = 0; e < 6; e++)
                        uv[to * 6 + e] = UV[t * 6 + e];
            }
        }
    }
    placeFirst();
    positions.set(P);
    indices.set(I);
    fo.set(faceOfTri);
    so.set(solidOfTri);
    io.set(baseInstOfTri);
    if (N)
        normals.set(N);
    if (UV)
        uv.set(UV);
    return { mesh: { positions, indices }, faceOfTri: fo, solidOfTri: so, instances, instanceOfTri: io, normals, uv };
}
/** Assemble the consolidated conversion verdict from the tessellation warnings and a final
 * edge-defect audit of the mesh actually returned (post remesh/placement). `ok` is strict: any
 * missing geometry, edge defect, or heuristic repair clears it — the consumer's cue to suggest
 * exporting a mesh directly from CAD (severity "error" / edge defects) or checking the preview
 * (only "warning"-severity repairs). */
function buildDiagnostics(result, mesh, solidOfTri) {
    const { openEdges, nonManifoldEdges } = meshDefects(mesh, solidOfTri, result.openSolids);
    const facesDropped = result.warnings.filter((w) => w.code === "face-dropped").length;
    const facesSkipped = Object.values(result.stats.skipped).reduce((s, n) => s + n, 0);
    const ok = openEdges === 0 && nonManifoldEdges === 0 && facesDropped === 0 && facesSkipped === 0
        && result.warnings.length === 0;
    return { ok, openEdges, nonManifoldEdges, facesDropped, facesSkipped, warnings: result.warnings };
}
export { VERSION } from "./version.js";
export { writeBinarySTL, readSTL, isBinarySTL, indexSoup } from "./io/stl.js";
export { read3MF } from "./io/threemf.js";
export { parseStepHeader } from "./step/header.js";
export { meshDefects } from "./mesh/diag.js";
export { extractColors } from "./step/styles.js";
export { extractStructure } from "./step/structure.js";
export { estimateStepSize, estimateBrepSize, autoTessellation } from "./step/measure.js";
/** `faceOverrides` to internal per-face tolerances (undefined when there are none). */
function resolveFaceOverrides(fo, surfaceDev, maxEdge, normalDevRad) {
    if (!fo)
        return undefined;
    const entries = fo instanceof Map
        ? [...fo.entries()]
        : Object.entries(fo).map(([k, v]) => [Number(k), v]);
    if (entries.length === 0)
        return undefined;
    const pos = (v, d) => (v !== undefined && Number.isFinite(v) && v > 0 ? v : d);
    const out = new Map();
    for (const [fid, o] of entries) {
        if (!Number.isFinite(fid) || !o)
            continue;
        out.set(fid, {
            chordTol: pos(o.surfaceDeviation, surfaceDev),
            targetEdge: pos(o.maxEdge, maxEdge),
            normalDev: o.normalDeviation !== undefined && Number.isFinite(o.normalDeviation) && o.normalDeviation > 0
                ? o.normalDeviation * Math.PI / 180 : normalDevRad,
        });
    }
    return out.size > 0 ? out : undefined;
}
function importBegin(src, opts) {
    const surfaceDev = opts.surfaceDeviation ?? 0.01;
    const maxEdge = opts.maxEdge ?? 1.0;
    const normalDevRad = (opts.normalDeviation ?? 15) * Math.PI / 180;
    const onProgress = opts.onProgress;
    const signal = opts.signal;
    signal?.throwIfAborted();
    onProgress?.({ phase: "parse", done: 0, total: 0 });
    const brep = buildBrep(src);
    const mergeTol = opts.mergeTolerance !== undefined && opts.mergeTolerance > 0 ? opts.mergeTolerance : 0;
    let merged;
    if (mergeTol > 0) {
        const m = mergeShortEdges(brep, mergeTol, { chordTol: surfaceDev, targetEdge: maxEdge, normalDev: normalDevRad });
        merged = { edges: m.edges, faces: m.faces, maxMove: m.maxMove, reverted: false };
    }
    signal?.throwIfAborted();
    const colors = extractColors(brep.table, brep.solids);
    const structure = extractStructure(brep.table, brep.solids);
    // Sample boundaries to the surface-deviation tolerance so feature edges (rims, holes) are fine
    // even without remeshing. The robust CDT handles the resulting dense/collinear boundaries.
    // maxEdge is a pure upper CAP on segment length — it must never loosen the chord tolerance
    // (a CAD-style export sets a huge max edge to mean "follow curvature", not "coarsen 20×").
    const tess = {
        chordTol: surfaceDev, targetEdge: maxEdge, normalDev: normalDevRad, trace: opts.trace,
        // The abort check rides the progress hook: it fires once per work unit at the tessellation
        // loop's top level (never inside a face's rescue try/catch), so the throw always escapes.
        onProgress: (onProgress || signal) && ((done, total) => {
            signal?.throwIfAborted();
            onProgress?.({ phase: "tessellate", done, total });
        }),
        collectEdgePolylines: opts.measureGeometry,
        faceTol: resolveFaceOverrides(opts.faceOverrides, surfaceDev, maxEdge, normalDevRad),
        isotropic: opts.isotropic, growthRate: opts.growthRate, minEdge: opts.minEdge, mappedFillets: opts.mappedFillets,
    };
    return { surfaceDev, maxEdge, normalDevRad, mergeTol, brep, merged, colors, structure, tess };
}
/** How unsound a tessellation is (the merge safety net compares the merged model's with the
 * untouched one's). */
function trouble(r) {
    const d = meshDefects(r.mesh, r.solidOfTri, r.openSolids);
    return d.openEdges + d.nonManifoldEdges + r.warnings.length;
}
/** The merge safety net decided for the untouched model: carry on with that one. */
function revertMerge(c, plainBrep) {
    c.brep = plainBrep;
    c.merged.reverted = true;
    c.colors = extractColors(plainBrep.table, plainBrep.solids);
    c.structure = extractStructure(plainBrep.table, plainBrep.solids);
}
/** Everything of an import after tessellation. */
function importEnd(c, result, opts) {
    const { surfaceDev, maxEdge, normalDevRad, brep, merged, colors, structure } = c;
    const signal = opts.signal;
    opts.onProgress?.({ phase: "finalize", done: 0, total: 0 });
    // Assembly placements per solid (empty for a single part); applied to the final mesh below.
    // A part with N occurrences carries N frames and is replicated after meshing.
    const solidXf = new Map();
    for (const solid of brep.solids) {
        if (solid.instances)
            solidXf.set(solid.id, solid.instances);
        else if (solid.transform)
            solidXf.set(solid.id, [solid.transform]);
    }
    const measure = opts.measureGeometry && result.edgePolylines
        ? collectMeasureGeometry(brep, result.edgePolylines, solidXf) : undefined;
    delete result.edgePolylines; // consumed above — keep the raw polyline map out of the result
    // AP242 tessellated-geometry bodies have no analytic surfaces, so the curvature-adaptive remesh
    // can't project — return the (already watertight) faceted mesh as imported.
    if (opts.remesh !== true || brep.solids.length === 0) {
        orientConsistent(result.mesh, result.solidOfTri);
        const faces = collectFaceInfo(result.mesh, result.faceOfTri, result.solidOfTri, brep);
        const attrs = opts.vertexNormals || opts.parameterUVs
            ? computeSurfaceAttributes(result.mesh, result.faceOfTri, brep, { normals: opts.vertexNormals, uvs: opts.parameterUVs }, Math.max(1e-6, 4 * surfaceDev))
            : {};
        const placed = applyAssemblyPlacement(result.mesh, result.faceOfTri, result.solidOfTri, solidXf, attrs);
        return { ...result, ...placed, diagnostics: buildDiagnostics(result, placed.mesh, placed.solidOfTri), units: brep.units.label, colors, structure, measure, faces, faceUV: attrs.faceUV, merged };
    }
    const surf = new Map();
    const solidOfFace = new Map();
    for (const solid of brep.solids) {
        for (const face of solid.faces) {
            surf.set(face.faceId, makeSurface(brep.table, face.surfaceId, solid.scale ?? brep.scale, brep.units.radPerAngle));
            solidOfFace.set(face.faceId, solid.id);
        }
    }
    signal?.throwIfAborted();
    const r = remesh(result.mesh, result.faceOfTri, surf, {
        surfaceDev, normalDev: normalDevRad, maxEdge, iterations: opts.remeshIterations,
    });
    const solidOfTri = Uint32Array.from(r.faceOfTri, (f) => solidOfFace.get(f) ?? 0);
    orientConsistent(r.mesh, solidOfTri); // fix any triangles flipped by smoothing
    const faces = collectFaceInfo(r.mesh, r.faceOfTri, solidOfTri, brep);
    const attrs = opts.vertexNormals || opts.parameterUVs
        ? computeSurfaceAttributes(r.mesh, r.faceOfTri, brep, { normals: opts.vertexNormals, uvs: opts.parameterUVs }, Math.max(1e-6, 4 * surfaceDev))
        : {};
    const placed = applyAssemblyPlacement(r.mesh, r.faceOfTri, solidOfTri, solidXf, attrs);
    return { ...result, ...placed, diagnostics: buildDiagnostics(result, placed.mesh, placed.solidOfTri), units: brep.units.label, colors, structure, measure, faces, faceUV: attrs.faceUV, merged };
}
/** Parse a STEP file (ISO-10303-21 text) and tessellate it into a uniform, watertight mesh. */
export function importStep(src, opts = {}) {
    const c = importBegin(src, opts);
    let result = tessellate(c.brep, c.tess);
    opts.signal?.throwIfAborted();
    // SAFETY NET for the merge: a merged model may never come out less sound than the model as
    // it is. If the merged mesh has an open or non-manifold edge or any mesher warning, mesh the
    // untouched model as well and keep that one unless it is no better. Costs a second
    // tessellation only when something is wrong.
    if (c.merged && c.merged.edges > 0) {
        const tm = trouble(result);
        if (tm > 0) {
            const plainBrep = buildBrep(src);
            const plain = tessellate(plainBrep, c.tess);
            opts.signal?.throwIfAborted();
            if (trouble(plain) < tm) {
                result = plain;
                revertMerge(c, plainBrep);
            }
        }
    }
    return importEnd(c, result, opts);
}
/**
 * `importStep` with the faces meshed on worker threads: the same result (vertices, triangles,
 * ids, warnings), sooner on a machine with several cores. A large model takes about half the
 * time in the default mode; less is gained in the isotropic mode, where half the work is
 * preparation that one thread does. A small model is meshed on the calling thread, without a
 * worker being started.
 * Every worker reads the model itself, so memory use grows with the thread count: about one
 * more copy of the parsed model per thread.
 * `signal` aborts as in `importStep`, and here also while a worker is in the middle of a face.
 */
export async function importStepAsync(src, opts = {}) {
    const threads = Math.floor(opts.threads ?? defaultThreads(src.length));
    if (!(threads > 1))
        return importStep(src, opts);
    opts.signal?.throwIfAborted();
    const surfaceDev = opts.surfaceDeviation ?? 0.01;
    const maxEdge = opts.maxEdge ?? 1.0;
    const normalDevRad = (opts.normalDeviation ?? 15) * Math.PI / 180;
    const faceTol = resolveFaceOverrides(opts.faceOverrides, surfaceDev, maxEdge, normalDevRad);
    const cfg = {
        chordTol: surfaceDev, targetEdge: maxEdge, normalDev: normalDevRad,
        faceTol: faceTol ? [...faceTol] : null,
        isotropic: !!opts.isotropic, growthRate: opts.growthRate, minEdge: opts.minEdge, mappedFillets: opts.mappedFillets,
        mergeTol: opts.mergeTolerance !== undefined && opts.mergeTolerance > 0 ? opts.mergeTolerance : 0,
        trace: !!opts.trace,
    };
    // The workers start reading the model now, while this thread reads it too.
    const pool = await MeshPool.open(src, cfg, threads, opts.createWorker);
    if (!pool)
        return importStep(src, opts);
    try {
        const c = importBegin(src, opts);
        let result = await pool.run(c.brep, c.tess, opts.signal);
        opts.signal?.throwIfAborted();
        if (c.merged && c.merged.edges > 0) { // the merge safety net, as in importStep
            const tm = trouble(result);
            if (tm > 0) {
                const plainBrep = buildBrep(src);
                pool.reinit({ ...cfg, mergeTol: 0 });
                const plain = await pool.run(plainBrep, c.tess, opts.signal);
                opts.signal?.throwIfAborted();
                if (trouble(plain) < tm) {
                    result = plain;
                    revertMerge(c, plainBrep);
                }
            }
        }
        return importEnd(c, result, opts);
    }
    finally {
        pool.close();
    }
}
//# sourceMappingURL=index.js.map