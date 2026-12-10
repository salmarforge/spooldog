#!/usr/bin/env python3
"""prints-estimate: grams and print time for the Prints site, from a real Snapmaker Orca slice.
Runs inside the `orca` container as abc (uid 99). Never talks to the printer: slice only, G-code deleted.

Queue (/config/prints-estimate here, mounted as /estimate in the site's container):
  req/<id>.stl + req/<id>.json {"id","profile":"standard"|"minis"|"minis02","name"}   json written last (rename)
  done/<id>.json   {"ok": true, "grams", "minutes", "filament_m", "profile", "sliced_at"}   kept forever
  out/<id>.json    {"ok": false, "error"}   removed after 1 day (so it can be retried)
  Send jobs (the site's "Send to printer"): req json {"id","kind":"send","profile","name","head","preset","colour",
    "set":["key=value",...],"gcode","project_dir","project_name"}: slice with u1prep, save the project in
    /config/3D Printing/<project_dir>/, upload the G-code to the U1 with print=false (never starts a print).
    done/<id>.json {"ok", "grams", "minutes", "gcode", "project", "head", ...}
  profiles/<profile>.json   full Orca project settings, made once with --build-profiles
  alive            touched every 5 s while the watcher runs

  python3 prints-estimate.py                 run the watcher (exits at once if one is already running)
  python3 prints-estimate.py --build-profiles BASE.3mf [profile ...]   rebuild profiles/ (all, or the named ones)
      from a clean saved U1 0.4 project (filament 1 SnapSpeed) + presets
"""
import fcntl, glob, json, os, re, shutil, signal, struct, subprocess, sys, threading, time, zipfile
from datetime import datetime, timezone

ROOT = os.environ.get('PRINTS_ESTIMATE_ROOT', '/config/prints-estimate')
REQ, OUT, DONE, PROF = (os.path.join(ROOT, d) for d in ('req', 'out', 'done', 'profiles'))
TMP = '/tmp/prints-estimate'
ORCA_BIN = os.environ.get('ORCA_BIN') or ('/opt/orcaslicer/AppRun' if os.path.exists('/opt/orcaslicer/AppRun') else (shutil.which('orca-slicer') or '/opt/orcaslicer/AppRun'))
TIMEOUT = 600
MAX_STL = 300 * 1024 * 1024
BED = 270.0
PRESETS = {'standard': '0.20mm Standard @Snapmaker U1 (0.4 nozzle)',
           'minis': '0.12mm Minis - Organic Tree @Snapmaker U1 (0.4 nozzle)',
           'minis02': '0.08mm Minis - Organic Tree @Snapmaker U1 (0.2 nozzle)'}
# profiles for another nozzle size also swap the printer preset and every head's filament preset
NOZZLE = {'minis02': ('Snapmaker U1 (0.2 nozzle)', 'Snapmaker PLA SnapSpeed @U1 0.2 nozzle')}
ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
GCODE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.gcode$')
LIB = os.environ.get('PRINTS_ROOT', '/config/3D Printing')
U1PREP = os.environ.get('PRINTS_U1PREP', '/config/bin/u1prep.py')
SEND_TIMEOUT = 1200


def log(*a):
    print(datetime.now().strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


def write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f: json.dump(obj, f)
    os.chmod(tmp, 0o666); os.replace(tmp, path)


# ---------- profiles (one-time) ----------
def build_profiles(base, only=()):
    SYS = '/opt/orcaslicer/resources/profiles/Snapmaker'
    PROC = SYS + '/process'
    USER = '/config/.config/Snapmaker_Orca/user/default/process'
    META = {'name', 'inherits', 'from', 'setting_id', 'instantiation', 'type', 'version', 'compatible_printers',
            'compatible_printers_condition', 'is_custom_defined', 'description', 'renamed_from', 'print_settings_id'}
    files = {}
    for f in glob.glob(PROC + '/*.json') + glob.glob(USER + '/*.json'):
        try: d = json.load(open(f, encoding='utf-8-sig')); files[d['name']] = d
        except Exception: pass
    def system(kind, name):
        """A system preset with everything it inherits, merged."""
        fs = {}
        for f in glob.glob(f'{SYS}/{kind}/**/*.json', recursive=True):
            try: d = json.load(open(f, encoding='utf-8-sig')); fs[d['name']] = d
            except Exception: pass
        if name not in fs: sys.exit(f'{kind} preset not found: {name}')
        chain, n = [], name
        while n in fs: chain.append(fs[n]); n = fs[n].get('inherits')
        merged = {}
        for d in reversed(chain): merged.update(d)
        return merged
    cfg0 = json.loads(zipfile.ZipFile(base).read('Metadata/project_settings.config'))
    FILKEYS = set()                                     # every key any filament preset can hold
    for f in glob.glob(SYS + '/filament/**/*.json', recursive=True):
        try: FILKEYS |= set(json.load(open(f, encoding='utf-8-sig')))
        except Exception: pass
    if 'SnapSpeed' not in cfg0['filament_settings_id'][0]: sys.exit('base project: filament 1 must be Snapmaker PLA SnapSpeed')
    os.makedirs(PROF, exist_ok=True)
    for prof, name in PRESETS.items():
        if only and prof not in only: continue
        chain, n = [], name
        while n in files: chain.append(files[n]); n = files[n].get('inherits')
        merged = {}
        for d in reversed(chain): merged.update(d)
        cfg = json.loads(json.dumps(cfg0))
        if prof in NOZZLE:
            mname, fname = NOZZLE[prof]
            nfil = len(cfg['filament_settings_id']); nvar = len(cfg['filament_flow_support'])
            fil = system('filament', fname)
            if len(fil.get('filament_flow_support', ['standard'])) != 1: sys.exit(fname + ': more than one flow variant, not handled')
            for k, cur in list(cfg.items()):            # per-filament lists (one per head, or one per flow variant)
                if k in META or k in ('filament_colour', 'filament_multi_colors') or not isinstance(cur, list): continue
                v = fil.get(k)
                if v is None:
                    if len(cur) == nvar != nfil and k in FILKEYS: cfg[k] = [cur[0]] * nfil
                    continue
                cfg[k] = [v[0] if isinstance(v, list) else v] * nfil
            cfg['filament_settings_id'] = [fname] * nfil
            for k, v in system('machine', mname).items():
                if k in META or k not in cfg: continue
                cur = cfg[k]
                if isinstance(cur, list) and not isinstance(v, list): v = [v] * len(cur)
                elif isinstance(cur, list) and len(v) == 1 and len(cur) > 1: v = v * len(cur)
                if k.endswith('gcode') and isinstance(v, str):      # system files keep \n and \" as text; Orca unescapes on load
                    v = re.sub(r'\\(.)', lambda m: {'n': '\n', 'r': '\r'}.get(m.group(1), m.group(1)), v, flags=re.S)
                cfg[k] = v
            cfg['printer_settings_id'] = mname
        for k, v in merged.items():
            if k in META or k not in cfg: continue          # keys this Orca version doesn't keep in projects
            cur = cfg[k]
            if isinstance(cur, list) and not isinstance(v, list): v = [v] * len(cur)
            elif isinstance(cur, list) and len(v) == 1 and len(cur) > 1: v = v * len(cur)
            cfg[k] = v
        cfg['print_settings_id'] = name
        d = cfg.get('different_settings_to_system') or [''] * 6; d[0] = ''; cfg['different_settings_to_system'] = d
        cfg['enable_prime_tower'] = '0'
        write_json(os.path.join(PROF, prof + '.json'), cfg)
        print(prof, '<-', ' <- '.join(c['name'] for c in chain), '| layer', cfg['layer_height'], 'support', cfg['enable_support'])


# ---------- slicing ----------
def stl_to_3mf(stl, cfg, out):
    b = open(stl, 'rb').read()
    n = struct.unpack_from('<I', b, 80)[0] if len(b) >= 84 else 0
    if n == 0 or 84 + n * 50 != len(b): raise ValueError('not a binary STL')
    vid, V, T = {}, [], []
    it = struct.iter_unpack('<12fH', b[84:84 + n * 50])
    for r in it:
        idx = []
        for k in (3, 6, 9):
            key = (r[k], r[k + 1], r[k + 2])
            i = vid.get(key)
            if i is None: i = vid[key] = len(V); V.append(key)
            idx.append(i)
        if idx[0] != idx[1] and idx[1] != idx[2] and idx[0] != idx[2]: T.append(idx)
    del b
    xs = [v[0] for v in V]; ys = [v[1] for v in V]; zs = [v[2] for v in V]
    w, d = max(xs) - min(xs), max(ys) - min(ys)
    if w > BED - 2 or d > BED - 2 or max(zs) - min(zs) > 270:
        raise ValueError(f'too big for the U1 bed ({w:.0f} x {d:.0f} x {max(zs) - min(zs):.0f} mm)')
    ox, oy, oz = BED / 2 - (max(xs) + min(xs)) / 2, BED / 2 - (max(ys) + min(ys)) / 2, -min(zs)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/><Default Extension="png" ContentType="image/png"/><Default Extension="config" ContentType="text/xml"/></Types>')
        z.writestr('_rels/.rels', '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        with z.open('3D/3dmodel.model', 'w', force_zip64=True) as f:
            f.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n<resources>\n <object id="1" type="model"><mesh><vertices>')
            for i in range(0, len(V), 20000):
                f.write(''.join(f'<vertex x="{a + ox:.4f}" y="{c + oy:.4f}" z="{e + oz:.4f}"/>' for a, c, e in V[i:i + 20000]).encode())
            f.write(b'</vertices><triangles>')
            for i in range(0, len(T), 20000):
                f.write(''.join(f'<triangle v1="{p}" v2="{q}" v3="{r}"/>' for p, q, r in T[i:i + 20000]).encode())
            f.write(b'</triangles></mesh></object>\n</resources>\n<build><item objectid="1"/></build>\n</model>\n')
        z.writestr('Metadata/model_settings.config', '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <object id="1">\n    <metadata key="name" value="part.stl"/>\n    <metadata key="extruder" value="1"/>\n    <part id="1" subtype="normal_part">\n      <metadata key="name" value="part.stl"/>\n    </part>\n  </object>\n  <plate>\n    <metadata key="plater_id" value="1"/>\n    <model_instance>\n      <metadata key="object_id" value="1"/>\n      <metadata key="instance_id" value="0"/>\n    </model_instance>\n  </plate>\n</config>\n')
        z.writestr('Metadata/project_settings.config', json.dumps(cfg, indent=1))
    return len(T)


def hms_to_min(s):
    t = 0.0
    for v, u in re.findall(r'(\d+)\s*([dhms])', s):
        t += int(v) * {'d': 1440, 'h': 60, 'm': 1, 's': 1 / 60}[u]
    return t


def slice_job(jid, profile, src=None, overrides=None, profile_name=None):
    """src: a saved Orca project to slice as it is (multicolour estimate); else the request's STL with the profile."""
    cfg = None if src else json.load(open(os.path.join(PROF, profile + '.json')))
    if cfg is not None and isinstance(overrides, dict):
        for k, v in overrides.items():
            if not re.match(r'^[a-z0-9_]{1,64}$', str(k)) or k not in cfg:
                continue
            cur = cfg[k]
            sval = str(v)
            cfg[k] = [sval] * len(cur) if isinstance(cur, list) else sval
    wd = os.path.join(TMP, jid); shutil.rmtree(wd, ignore_errors=True); os.makedirs(wd)
    try:
        if src: ntri = 0; shutil.copyfile(src, os.path.join(wd, 'job.3mf'))
        else: ntri = stl_to_3mf(os.path.join(REQ, jid + '.stl'), cfg, os.path.join(wd, 'job.3mf'))
        od = os.path.join(wd, 'out'); os.makedirs(od)

        def child():
            os.setsid()
            try: open('/proc/self/oom_score_adj', 'w').write('1000')   # if memory runs out, kill this, not the GUI
            except Exception: pass
            os.nice(10)
        t0 = time.time()
        with open(os.path.join(wd, 'err.txt'), 'w') as ef:
            p = subprocess.Popen([ORCA_BIN, '--allow-newer-file', '--slice', '0', '--outputdir', od, os.path.join(wd, 'job.3mf')],
                                 stdout=ef, stderr=ef, preexec_fn=child, cwd=wd)
            try: p.wait(TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL); p.wait()
                return {'ok': False, 'error': f'slicer timed out after {TIMEOUT // 60} min'}
        gcs = glob.glob(od + '/*.gcode')
        if not gcs:
            err = ''
            try: err = open(os.path.join(od, 'result.json')).read()
            except Exception: pass
            m = re.search(r'"error_string"\s*:\s*"([^"]+)"', err)
            if m:
                msg = m.group(1)
            else:
                tail = ''
                try:
                    lines = [l.strip() for l in open(os.path.join(wd, 'err.txt'), errors='replace') if l.strip()]
                    tail = lines[-1] if lines else ''
                except Exception:
                    pass
                sig = f'signal {-p.returncode}' if p.returncode < 0 else f'exit {p.returncode}'
                msg = f'slicer failed ({sig}): {tail}' if tail else f'slicer failed ({sig})'
            # If an override caused Orca to crash with a signal, retry once with the clean base profile
            if overrides and not src and p.returncode < 0:
                log(jid, 'crashed with overrides, retrying base profile', profile)
                return slice_job(jid, profile, src=None, overrides=None, profile_name=profile_name)
            return {'ok': False, 'error': msg[:200]}
        head = {}
        with open(gcs[0], errors='replace') as f:
            for i, line in enumerate(f):
                if i > 400 and 'filament used [g]' in head and 'estimated printing time (normal mode)' in head: break
                m = re.match(r'^; (filament used \[(?:g|mm)\]|total filament used \[g\]|estimated printing time \(normal mode\)|model printing time) = (.*)$', line)
                if m: head.setdefault(m.group(1), m.group(2).strip())
            if 'filament used [g]' not in head:   # Orca may write the summary at the end
                f.seek(max(0, os.path.getsize(gcs[0]) - 200000))
                for line in f:
                    m = re.match(r'^; (filament used \[(?:g|mm)\]|total filament used \[g\]|estimated printing time \(normal mode\)) = (.*)$', line)
                    if m: head.setdefault(m.group(1), m.group(2).strip())
        total = lambda s: sum(float(x) for x in re.findall(r'[\d.]+', s or ''))
        grams = total(head.get('total filament used [g]')) or total(head.get('filament used [g]'))
        res = {'ok': True, 'grams': round(grams, 1), 'minutes': round(hms_to_min(head.get('estimated printing time (normal mode)', '')), 1),
               'filament_m': round(total(head.get('filament used [mm]')) / 1000, 2), 'profile': profile_name or profile,
               'sliced_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
        if not res['grams'] or not res['minutes']: return {'ok': False, 'error': 'no grams/time in slicer output'}
        if src:
            per = [float(x) for x in re.findall(r'[\d.]+', head.get('filament used [g]', ''))]
            changes, cur = 0, None
            with open(gcs[0], errors='replace') as gf:
                for line in gf:
                    if line[0] == 'T' and line[1:2].isdigit():
                        t = line.split()[0]
                        if cur is not None and t != cur: changes += 1
                        cur = t
            res.update(profile='project', per_g=[round(x, 1) for x in per], colours=sum(1 for x in per if x > 0), changes=changes)
        log(jid, profile, f'{ntri} tris', f'{time.time() - t0:.0f}s', res['grams'], 'g', res['minutes'], 'min')
        return res
    finally:
        shutil.rmtree(wd, ignore_errors=True)


def project_job(jid, req):
    """Estimate a saved project (several colours) by slicing the file itself, with its own settings.
    If slicing a foreign/incompatible 3MF crashes OrcaSlicer and a fallback STL was provided, fall back to
    slicing the clean mesh with the requested profile."""
    src = os.path.realpath(os.path.join(LIB, str(req.get('path', '')).strip('/')))
    if not src.startswith(LIB + '/') or not src.lower().endswith('.3mf') or not os.path.isfile(src):
        return {'ok': False, 'error': 'project file missing'}
    res = slice_job(jid, 'project', src)
    stl = os.path.join(REQ, jid + '.stl')
    if not res.get('ok') and os.path.exists(stl) and os.path.getsize(stl) <= MAX_STL:
        log(jid, 'project slice failed (', res.get('error', ''), '), falling back to clean STL slice')
        fb = slice_job(jid, req.get('profile') or 'standard', overrides=req.get('overrides'), profile_name=req.get('profile_name'))
        if fb.get('ok'):
            fb['fallback'] = True
            return fb
    return res


def send_job(jid, req):
    """Slice with u1prep (settings from the profile, one filament on one head), keep the project, upload (no start)."""
    head = int(req.get('head') or 1)
    if head not in (1, 2, 3, 4): return {'ok': False, 'error': 'bad head'}
    gcode = str(req.get('gcode', ''))
    if not GCODE_RE.match(gcode): return {'ok': False, 'error': 'bad G-code name'}
    pdir = os.path.realpath(os.path.join(LIB, str(req.get('project_dir', '')).strip('/')))
    if not (pdir == LIB or pdir.startswith(LIB + '/')) or not os.path.isdir(pdir): return {'ok': False, 'error': 'project folder missing'}
    pname = str(req.get('project_name', ''))
    if not pname.endswith('.3mf') or '/' in pname or pname.startswith('.'): return {'ok': False, 'error': 'bad project name'}
    colour = str(req.get('colour', ''))
    if not re.match(r'^#[0-9A-Fa-f]{6}$', colour): colour = ''
    preset = str(req.get('preset', ''))
    sets = [str(x) for x in (req.get('set') or []) if re.match(r'^[a-z_]+=[^\n;]{0,200}$', str(x))]
    cfg = json.load(open(os.path.join(PROF, req['profile'] + '.json')))
    cols = list(cfg.get('filament_colour') or ['#FFFFFF'] * 4)
    if colour: cols[head - 1] = colour.upper()
    wd = os.path.join(TMP, jid); shutil.rmtree(wd, ignore_errors=True); os.makedirs(wd)
    try:
        ntri = stl_to_3mf(os.path.join(REQ, jid + '.stl'), cfg, os.path.join(wd, 'job.3mf'))
        cmd = ['python3', U1PREP, '--src', os.path.join(wd, 'job.3mf'), '--out', pname, '--filament', str(head),
               '--set', 'filament_colour=' + ','.join(cols)] + sets
        if preset: cmd += ['--filament-preset', f'{head}={preset}']
        dry = bool(req.get('dry'))          # tests: slice only, no upload, project not kept
        cmd += ['--check'] if dry else ['--upload', gcode]
        t0 = time.time()
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=SEND_TIMEOUT, cwd=wd)
        except subprocess.TimeoutExpired:
            return {'ok': False, 'error': f'slicer timed out after {SEND_TIMEOUT // 60} min'}
        out = p.stdout + p.stderr
        if p.returncode != 0 or ('filament used [g]' not in out if dry else 'print_started = False' not in out):
            last = [l for l in out.strip().splitlines() if l.strip()][-1:] or ['no output']
            if 'HTTP Error 403' in out:
                return {'ok': False, 'error': f'the U1 would not take {gcode}: it is printing a file with that name. Send it again when the print is done'}
            if 'urlopen error' in out or 'timed out' in last[0]:
                return {'ok': False, 'error': 'sliced, but the U1 did not answer (off or not on Wi-Fi). Send it again when it is on'}
            return {'ok': False, 'error': ('slice or upload failed: ' + last[0])[:200]}
        g = re.search(r'filament used \[g\] = (.*)', out); t = re.search(r'estimated printing time \(normal mode\) = (.*)', out)
        grams = sum(float(x) for x in re.findall(r'[\d.]+', g.group(1))) if g else 0
        proj = os.path.join(pdir, pname)
        if dry:
            log(jid, 'dry send', out.replace('\n', ' | ')[-600:])
            return {'ok': True, 'dry': True, 'grams': round(grams, 1), 'minutes': round(hms_to_min(t.group(1)) if t else 0, 1), 'head': head, 'out': out[-1500:]}
        if os.path.exists(proj):
            stem, ext = os.path.splitext(proj); i = 2
            while os.path.exists(f'{stem} ({i}){ext}'): i += 1
            proj = f'{stem} ({i}){ext}'
        shutil.copyfile(os.path.join(wd, pname), proj)
        try: os.chmod(proj, 0o666)
        except OSError: pass
        res = {'ok': True, 'grams': round(grams, 1), 'minutes': round(hms_to_min(t.group(1)) if t else 0, 1),
               'profile': req['profile'], 'gcode': gcode, 'head': head, 'project': os.path.relpath(proj, LIB),
               'sliced_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'uploaded': True}
        log(jid, 'send', req.get('name', ''), f'{ntri} tris', f'{time.time() - t0:.0f}s', res['grams'], 'g', res['minutes'], 'min ->', gcode)
        return res
    finally:
        shutil.rmtree(wd, ignore_errors=True)


def next_job():
    js = []
    for f in glob.glob(REQ + '/*.json'):
        try: js.append((os.path.getmtime(f), f))
        except OSError: pass
    return min(js)[1] if js else None


def drop(jid):
    for ext in ('.json', '.stl'):
        try: os.remove(os.path.join(REQ, jid + ext))
        except OSError: pass


def cleanup():
    now = time.time()
    for f in glob.glob(OUT + '/*') + glob.glob(REQ + '/*.tmp'):
        try:
            if now - os.path.getmtime(f) > 86400: os.remove(f)
        except OSError: pass
    for f in glob.glob(REQ + '/*.stl'):   # STL whose json never came (writer died)
        try:
            if not os.path.exists(f[:-4] + '.json') and now - os.path.getmtime(f) > 3600: os.remove(f)
        except OSError: pass


def heartbeat():
    while True:
        try:
            with open(os.path.join(ROOT, 'alive'), 'a'): pass
            os.utime(os.path.join(ROOT, 'alive'))
        except OSError: pass
        time.sleep(5)


def watch():
    os.umask(0)
    for d in (ROOT, REQ, OUT, DONE): os.makedirs(d, mode=0o777, exist_ok=True)
    lock = open(os.path.join(ROOT, 'watcher.lock'), 'a')
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: return   # already running
    lock.seek(0); lock.truncate(); lock.write(str(os.getpid())); lock.flush()
    threading.Thread(target=heartbeat, daemon=True).start()
    log('watcher started, pid', os.getpid())
    last_clean = 0
    while True:
        if time.time() - last_clean > 3600: cleanup(); last_clean = time.time()
        f = next_job()
        if not f: time.sleep(2); continue
        jid = os.path.basename(f)[:-5]
        try:
            try: req = json.load(open(f))
            except Exception: req = None
            if not ID_RE.match(jid) or not isinstance(req, dict): res = {'ok': False, 'error': 'bad request'}
            elif req.get('profile') not in PRESETS: res = {'ok': False, 'error': 'unknown profile'}
            elif req.get('kind') == 'project': res = project_job(jid, req)
            elif not os.path.exists(os.path.join(REQ, jid + '.stl')): res = {'ok': False, 'error': 'STL missing'}
            elif os.path.getsize(os.path.join(REQ, jid + '.stl')) > MAX_STL: res = {'ok': False, 'error': 'STL too large'}
            elif req.get('kind') == 'send': res = send_job(jid, req)
            else: res = slice_job(jid, req['profile'], overrides=req.get('overrides'), profile_name=req.get('profile_name'))
        except Exception as e:
            res = {'ok': False, 'error': str(e)[:200] or type(e).__name__}
        if ID_RE.match(jid):
            if res.get('ok'): write_json(os.path.join(DONE, jid + '.json'), res)
            else:
                write_json(os.path.join(OUT, jid + '.json'), res); log(jid, 'error:', res['error'])
        drop(jid)
        if os.path.exists(f): os.remove(f)


if __name__ == '__main__':
    if len(sys.argv) >= 3 and sys.argv[1] == '--build-profiles': build_profiles(sys.argv[2], sys.argv[3:])
    else: watch()
