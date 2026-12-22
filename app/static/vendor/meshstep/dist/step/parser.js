// SPDX-License-Identifier: AGPL-3.0-only
// meshStep — STEP Part 21 parser: token stream -> entity instance table.
import { tokenize, extractDataSection } from "./tokenizer.js";
export function parseStep(src) {
    const toks = tokenize(extractDataSection(src));
    let p = 0;
    let lenient = false; // empty parameter slots read as `$` (per-entity recovery retry only)
    const peek = () => toks[p];
    const expect = (k) => {
        const t = toks[p++];
        if (t.kind !== k) {
            throw new Error(`STEP parse: expected ${k}, got ${t.kind} '${t.text}' @${t.pos}`);
        }
        return t;
    };
    const parseValue = () => {
        const t = peek();
        switch (t.kind) {
            case "str":
                p++;
                return { k: "str", v: t.text };
            case "ref":
                p++;
                return { k: "ref", v: Number(t.text) };
            case "num":
                p++;
                return { k: "num", v: Number(t.text) };
            case "enum":
                p++;
                return { k: "enum", v: t.text };
            case "dollar":
                p++;
                return { k: "none" };
            case "star":
                p++;
                return { k: "derived" };
            case "lparen": {
                p++;
                const v = parseParamList();
                expect("rparen");
                return { k: "list", v };
            }
            case "kw": {
                const type = t.text;
                p++;
                expect("lparen");
                const params = parseParamList();
                expect("rparen");
                return { k: "typed", type, params };
            }
            default:
                throw new Error(`STEP parse: unexpected ${t.kind} '${t.text}' @${t.pos}`);
        }
    };
    function parseParamList() {
        const params = [];
        if (peek().kind === "rparen")
            return params;
        for (;;) {
            const k = peek().kind;
            params.push(lenient && (k === "comma" || k === "rparen") ? { k: "none" } : parseValue());
            if (peek().kind === "comma") {
                p++;
                continue;
            }
            break;
        }
        return params;
    }
    const parseRecord = () => {
        const type = expect("kw").text;
        expect("lparen");
        const params = parseParamList();
        expect("rparen");
        return { type, params };
    };
    const parseInstance = () => {
        let entity;
        if (peek().kind === "lparen") {
            p++; // complex entity: ( REC REC ... )
            const recs = [];
            while (peek().kind === "kw")
                recs.push(parseRecord());
            expect("rparen");
            entity = { complex: recs };
        }
        else {
            entity = parseRecord();
        }
        expect("semi");
        return entity;
    };
    // Recovery is PER INSTANCE: one malformed record must not abort the whole file (ABC exports
    // carry `EDGE_CURVE('', #a, #b, #0,   );` — an empty slot after a trailing comma). A failed
    // instance is re-read once with empty slots taken as `$`; if that fails too it is skipped up to
    // its terminating `;` and recorded as dropped. Consumers of a dropped or broken instance see a
    // missing entity and degrade locally (the B-rep builder tolerates a missing edge curve).
    const entities = new Map();
    const dropped = [], repaired = [];
    while (peek().kind !== "eof") {
        if (peek().kind !== "ref") {
            p++;
            continue;
        } // tolerate stray tokens
        const id = Number(expect("ref").text);
        if (peek().kind !== "eq")
            continue; // a bare reference outside any instance — stray token
        p++;
        const start = p;
        try {
            entities.set(id, parseInstance());
            continue;
        }
        catch { /* fall through to recovery */ }
        p = start;
        lenient = true;
        try {
            entities.set(id, parseInstance());
            repaired.push(id);
        }
        catch {
            // Skip to this instance's terminator. `;` only ever appears as a token at instance level
            // (inside strings it is part of the str token), so the next semi token ends it.
            p = start;
            while (peek().kind !== "semi" && peek().kind !== "eof")
                p++;
            if (peek().kind === "semi")
                p++;
            dropped.push(id);
        }
        lenient = false;
    }
    const model = { entities };
    if (dropped.length)
        model.dropped = dropped;
    if (repaired.length)
        model.repaired = repaired;
    return model;
}
//# sourceMappingURL=parser.js.map